"""Code the helmet and wrong-way patrols share: SQLite log, evidence archive, cloud vision call, cache cleanup."""
import base64
import csv
import json
import os
import sqlite3
import threading
import time
from datetime import datetime

import cv2
import numpy as np

from backend.bma.bma_db import WRITE_TIMEOUT   # the same database file, so the same wait for its write lock
from backend.core import local_llm
from backend.vision.frame_utils import safe_name, write_jpeg
from backend.core.log import get_logger

AGENT_BACKOFF_S = 600             # after a 402/401 (credits / key) from the agent: no calls for this long
RATE_BACKOFF_S = 60               # after a 429 (per-minute rate limit): short pause
DOWN_BACKOFF_S = 120              # after a 5xx, a timeout or a refused connection: the endpoint is down
PENDING_RETRY_S = 300             # how often pending checks are offered to the agent again
CACHE_KEEP_H = 48


class PatrolStore:
    """One table of checks. The patrol's lock serialises writes. Reads do not take it: a write may hold it for
    WRITE_TIMEOUT seconds, and in WAL mode a read never waits for a writer (/api/health reads status())."""

    def __init__(self, db_path, table, schema_sql, index_sql, lock):
        self.db_path = db_path
        self.table = table
        self.schema_sql = schema_sql
        self.index_sql = index_sql
        self.lock = lock

    def init(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=WRITE_TIMEOUT)
        conn.execute(self.schema_sql)
        conn.execute(self.index_sql)
        conn.commit()
        conn.close()

    def connect(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=WRITE_TIMEOUT)
        conn.row_factory = sqlite3.Row
        return conn

    def insert(self, row):
        with self.lock:
            conn = self.connect()
            conn.execute(f"INSERT OR REPLACE INTO {self.table} VALUES ({','.join('?' * len(row))})", row)
            conn.commit()
            conn.close()

    def update(self, item_id, **fields):
        keys = list(fields)
        with self.lock:
            conn = self.connect()
            conn.execute(f"UPDATE {self.table} SET {', '.join(k + ' = ?' for k in keys)} WHERE id = ?",
                         [fields[k] for k in keys] + [item_id])
            conn.commit()
            conn.close()

    def delete_older(self, cutoff_ts, keep_verdict):
        """Drop routine checks older than cutoff; the verdict worth keeping stays forever (evidence is on the data drive)."""
        with self.lock:
            conn = self.connect()
            try:
                conn.execute(f"DELETE FROM {self.table} WHERE ts < ? AND verdict != ?", (int(cutoff_ts), keep_verdict))
                conn.commit()
            finally:
                conn.close()


def clean_cache_dir(cache_dir, cutoff_ts):
    for name in os.listdir(cache_dir):
        p = os.path.join(cache_dir, name)
        try:
            if os.path.getmtime(p) < cutoff_ts:
                os.remove(p)
        except OSError:
            pass   # gone or locked: the next round tries again


def archive_evidence(archive_dir, csv_name, item_id, camid, cam, crop, marked, label, banner_h, text_y, font_scale,
                     header, values, log_tag):
    """Evidence on the data drive: frame with a banner, the crop, one CSV row. Best effort.
    File names carry the capture time (from the id), not the time the verdict came in.
    label holds a {datetime} placeholder; values are the CSV columns between district and frame."""
    try:
        try:
            ts = int(item_id.rsplit("-", 2)[1])
        except (IndexError, ValueError):
            ts = time.time()
        dt = datetime.fromtimestamp(ts)
        stamp = dt.strftime("%Y-%m-%d %H:%M:%S")
        day_dir = os.path.join(archive_dir, dt.strftime("%Y-%m-%d"))
        os.makedirs(day_dir, exist_ok=True)
        stem = os.path.join(day_dir, f"{safe_name(camid)}_{dt.strftime('%H%M%S')}_{item_id[-1]}")
        frame_out, crop_out = stem + ".jpg", stem + "_crop.jpg"
        banner = marked.copy()
        cv2.rectangle(banner, (0, 0), (banner.shape[1], banner_h), (0, 0, 0), -1)
        cv2.putText(banner, label.format(datetime=stamp), (4, text_y), cv2.FONT_HERSHEY_SIMPLEX, font_scale,
                    (255, 255, 255), 1, cv2.LINE_AA)
        write_jpeg(frame_out, banner, 92)
        write_jpeg(crop_out, crop, 92)
        index = os.path.join(archive_dir, csv_name)
        new_file = not os.path.exists(index)
        with open(index, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(header)
            w.writerow([item_id, stamp, camid, cam.get("title") or "", cam.get("district") or "", *values, frame_out, crop_out])
        return frame_out
    except OSError as e:
        get_logger(log_tag).warning(f"archive to {archive_dir} failed: {e}")
        return None


def ask_cloud_vision(vision, system_prompt, jpeg, context, models, timeout_ms, log_tag=None, caller=None):
    """Gemini (models tried in order on 503/504) or Claude; qwen is the patrol's own business.
    caller: module name the token usage is counted under (defaults to this module)."""
    if vision.provider == "gemini":
        from google.genai import types as genai_types
        for model in dict.fromkeys(models):
            try:
                resp = vision.client.models.generate_content(
                    model=model,
                    contents=[genai_types.Part.from_bytes(data=jpeg, mime_type="image/jpeg"), genai_types.Part(text=context)],
                    config=genai_types.GenerateContentConfig(system_instruction=system_prompt, temperature=0.1,
                                                             max_output_tokens=300, response_mime_type="application/json",
                                                             http_options=genai_types.HttpOptions(timeout=timeout_ms)),
                )
                local_llm.note_cloud(model, resp, caller or __name__)
                return (resp.text or "").strip()
            except Exception as e:  # noqa: BLE001
                # 503 = model overloaded right now: try the next model before giving up
                if any(k in str(e) for k in ("503", "UNAVAILABLE", "504", "DEADLINE")):
                    if log_tag:
                        get_logger(log_tag).info(f"{model} overloaded (503), trying {models[-1]}")
                    continue
                raise
        raise RuntimeError("503 Gemini overloaded on every model")
    response = vision.client.messages.create(
        model=os.environ.get("CLAUDE_VISION_MODEL", "claude-opus-5-5"),
        output_config={"effort": "low"},
        max_tokens=200,
        system=system_prompt,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.standard_b64encode(jpeg).decode("ascii")}},
            {"type": "text", "text": context},
        ]}],
    )
    local_llm.note_cloud(response.model, response, caller or __name__)
    return "".join(b.text for b in response.content if b.type == "text").strip()


class Patrol:
    """What HelmetPatrol and WrongWayPatrol share: the checks table, pause after agent errors, the pending
    retry, the worker, the API lists and cache cleanup. A subclass sets table, api, bad_verdict, verdict_th,
    today_verdicts, log, and the properties cache_dir, archive_dir, gemini_model, cooldown, per_camera; it
    defines evidence_path(id), _analyse, _ask, _archive, _open_store and its own __init__ and check_now."""
    _switched_off = False   # class default: patrols built with __new__ (tests) read it too

    def _init_db(self):
        self._store.init()

    def _db(self):
        return self._store.connect()

    def _insert(self, row):
        self._store.insert(row)

    def _update(self, rid, **fields):
        self._store.update(rid, **fields)

    def _paused(self, now):
        return bool(self.agent_error) and now - self.agent_error["ts"] < self.agent_error.get("for", AGENT_BACKOFF_S)

    def _budget_ok(self, now):
        return not self._paused(now) and self._budget.allows(now)

    def _agent_reason(self, now):
        if self._paused(now):
            return "AI ตรวจซ้ำพักชั่วคราว: " + self.agent_error["message"]
        return "ใช้ AI ตรวจซ้ำครบโควตาชั่วโมงนี้แล้ว"

    def _agent_down(self, now):
        """The agent's trouble for the system alert: while paused, and between pauses when it failed twice or more in
        a row. status()'s agent_error clears after each pause, which would restart the alert's debounce every time."""
        err = self.agent_error
        return err["message"] if err and (self._paused(now) or err.get("n", 1) >= 2) else None

    def _note_agent_error(self, msg, now):
        """Pause the agent after its failure. Returns 'rate' (429), 'quota' (402 / 401 / 400 / credits / key), 'down'
        (anything else: 5xx, timeout, no connection) or None for an empty reply, which is about one picture only;
        the caller writes the log line, which differs per patrol."""
        if "empty reply" in msg:
            return None
        # failed rounds in a row (a reply sets agent_error to None): the workers' calls that fail together are one round
        n = (self.agent_error or {}).get("n", 0) + (0 if self._paused(now) else 1)
        if "429" in msg or "RATE_LIMIT" in msg:
            self.agent_error = {"ts": now, "message": "เรียกใช้ถี่เกินไป", "for": RATE_BACKOFF_S, "n": n}
            return "rate"
        if any(k in msg for k in ("402", "401", "400", "RESOURCE_EXHAUSTED", "credits", "API key")):
            short = "โควตา AI หมด" if ("402" in msg or "credits" in msg or "RESOURCE_EXHAUSTED" in msg) else "ตั้งค่า AI ไม่ถูกต้อง"
            self.agent_error = {"ts": now, "message": short, "for": AGENT_BACKOFF_S, "n": n}
            return "quota"
        self.agent_error = {"ts": now, "message": "AI ไม่ตอบ", "for": DOWN_BACKOFF_S, "n": n}
        return "down"

    def _worker(self):
        while True:
            item = self._queue.get()
            try:
                self._analyse(*item)
            except Exception as e:  # noqa: BLE001 - one bad crop must not kill the worker
                self.log.warning(f"check failed {item[0]}: {e}")
                try:
                    self._update(item[0], verdict="error", note=str(e)[:200])
                except Exception as e2:  # noqa: BLE001 - a failed write must not kill the worker either
                    self.log.warning(f"could not mark check {item[0]}: {e2}")
            finally:
                self._queue.task_done()

    def _row(self, rid):
        conn = self._db()
        row = conn.execute(f"SELECT * FROM {self.table} WHERE id = ?", (rid,)).fetchone()
        conn.close()
        return self._decorate(dict(row)) if row else None

    def _decorate(self, r):
        r["verdict_th"] = self.verdict_th.get(r["verdict"], r["verdict"])
        r["box"] = json.loads(r["box"]) if r.get("box") else None
        r["crop"], r["frame"] = f"{self.api}/{r['id']}/crop", f"{self.api}/{r['id']}/frame"
        return r

    def _reply_json(self, text):
        """The JSON object in a model reply; {} when there is none. ValueError when the braces hold broken JSON."""
        start, end = text.find("{"), text.rfind("}")
        return local_llm.json_object(text) if start >= 0 and end > start else {}

    def _camera(self, camid, row=None):
        """The BMA camera with this id; without one, the camera as the row remembers it (for a reanalysis)."""
        cam = next((c for c in (self.scanner.cameras if self.scanner else []) if str(c.get("camid")) == str(camid)), None)
        if cam is None and row is not None:
            cam = {"camid": camid, "title": row["title"], "district": row["district"]}
        return cam

    def _fresh_snapshot(self, camid):
        """(image, None), or (None, reason) when the camera gives no usable picture."""
        raw = self.scanner.session.fetch_snapshot(str(camid), timeout=7.0)
        if not raw:
            return None, "camera offline"
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None, "bad image"
        return img, None

    def _resume_once(self):
        """One pass: ask the agent about pending checks (left by a restart, or deferred), newest first, within budget.
        Nothing at all while YOLO is off."""
        if self._switched_off or not self.provider() or not self._budget_ok(time.time()):
            return
        conn = self._db()
        ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM {self.table} WHERE verdict = 'pending' AND ts >= ? ORDER BY ts DESC LIMIT 60",
            (int(time.time() - CACHE_KEEP_H * 3600),))]
        conn.close()
        errors = []
        for rid in ids:
            if not self._budget_ok(time.time()):
                break
            if os.path.exists(self.evidence_path(rid)):
                try:
                    self.reanalyse(rid, "auto")
                except Exception as e:  # noqa: BLE001 - one bad row must not hold up the older ones
                    errors.append(e)
        if errors:
            self.log.warning(f"{len(errors)} pending checks failed, first: {errors[0]}")

    def _resume_pending(self):
        time.sleep(20)   # let the cloud client / local model come up first
        last_error = None
        while True:
            try:
                self._resume_once()
                last_error = None
            except Exception as e:  # noqa: BLE001 - the resume loop must go on; a repeated error is logged once
                if str(e) != last_error:
                    self.log.warning(f"resume pending checks failed: {e}")
                last_error = str(e)
            time.sleep(PENDING_RETRY_S)

    def _reanalyse_verdicts(self):
        """The verdicts reanalyse_pending re-runs: no firm answer yet."""
        return ("unclear", "unchecked", "error", "pending")

    def reanalyse_pending(self, agent="cloud", limit=40, hours=24):
        """Re-run checks without a firm verdict (unclear / unchecked / error / pending) through the agent or the local detector, one after another."""
        verdicts = self._reanalyse_verdicts()
        conn = self._db()
        ids = [r["id"] for r in conn.execute(
            f"SELECT id FROM {self.table} WHERE ts >= ? AND verdict IN ({','.join('?' * len(verdicts))}) ORDER BY ts DESC LIMIT ?",
            (int(time.time() - hours * 3600), *verdicts, limit))]
        conn.close()
        ids = [i for i in ids if os.path.exists(self.evidence_path(i))]

        def run():
            for rid in ids:
                self.reanalyse(rid, agent)
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "queued": len(ids), "agent": agent}

    def recent(self, hours=24, verdict=None, camid=None, limit=200):
        q, args = f"SELECT * FROM {self.table} WHERE ts >= ?", [int(time.time() - hours * 3600)]
        if verdict:
            q += " AND verdict = ?"
            args.append(verdict)
        if camid:
            q += " AND camid = ?"
            args.append(str(camid))
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(limit)
        conn = self._db()
        rows = [self._decorate(dict(r)) for r in conn.execute(q, args)]
        conn.close()
        return {"updated": int(time.time()), "hours": hours, "items": rows}

    def _agent_model(self):
        p = self.provider()
        if p == "qwen":
            return local_llm.vision.model
        if p == "gemini":
            return self.gemini_model
        return os.environ.get("CLAUDE_VISION_MODEL", "claude-opus-5-5") if p else None

    def status(self):
        """The fields both patrols share; each subclass adds its own."""
        now = time.time()
        day0 = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        conn = self._db()
        today = {r["verdict"]: r["n"] for r in conn.execute(
            f"SELECT verdict, COUNT(*) n FROM {self.table} WHERE ts >= ? GROUP BY verdict", (day0,))}
        total = conn.execute(f"SELECT COUNT(*) FROM {self.table} WHERE verdict = ?", (self.bad_verdict,)).fetchone()[0]
        conn.close()
        return {
            "updated": int(now), "enabled": self.enabled(), "agent": self.provider() or "off",
            "agent_model": self._agent_model(),
            "archive_dir": self.archive_dir, "archive_ok": os.path.isdir(os.path.dirname(self.archive_dir.rstrip("/\\"))),
            "calls_last_hour": self._budget.used(now), "calls_per_hour_max": self._budget.limit, "queue": self._queue.qsize(),
            "agent_error": (self.agent_error["message"] if self._paused(now) else None),
            "agent_down": self._agent_down(now),
            "last_check": self.last_check, "cooldown_s": self.cooldown, "per_camera": self.per_camera,
            "today": {"captures": sum(today.values()), "pending": today.get("pending", 0),
                      **{v: today.get(v, 0) for v in self.today_verdicts},
                      "unclear": today.get("unclear", 0) + today.get("error", 0)},
            f"total_{self.bad_verdict}": total,
        }

    def _camera_fields(self, cid, live):
        """The subclass's own per-camera fields, from the live scan entry."""
        return {}

    def cameras(self):
        """Every BMA camera with its live status and today's patrol result; each subclass sorts and adds its fields."""
        day0 = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        conn = self._db()
        stats = {}
        for r in conn.execute(f"SELECT camid, verdict, COUNT(*) n, MAX(ts) last FROM {self.table} WHERE ts >= ? GROUP BY camid, verdict", (day0,)):
            s = stats.setdefault(r["camid"], {"captures": 0, "bad": 0, "last": 0})
            s["captures"] += r["n"]
            if r["verdict"] == self.bad_verdict:
                s["bad"] += r["n"]
            s["last"] = max(s["last"], r["last"] or 0)
        conn.close()
        latest = {str(c.get("camid")): c for c in (self.scanner.db.get_all_latest() if self.scanner else [])}
        items = []
        for cam in (self.scanner.cameras if self.scanner else []):
            cid = str(cam.get("camid"))
            live = latest.get(cid, {})
            s = stats.get(cid, {"captures": 0, "bad": 0, "last": 0})
            items.append({"camid": cid, "title": cam.get("title") or cam.get("short_title") or cid, "district": cam.get("district"),
                          "status": live.get("status") or "unknown", "total": live.get("total") or 0,
                          "captures": s["captures"], self.bad_verdict: s["bad"], "last": s["last"],
                          **self._camera_fields(cid, live)})
        return {"updated": int(time.time()), "total": len(items), "items": items}

    def _cleanup_extra(self):
        """Hook for a subclass's own housekeeping, run after the cache and log cleanup."""

    def _cleanup_loop(self):
        while True:
            time.sleep(1800)
            cutoff = time.time() - CACHE_KEEP_H * 3600
            try:
                clean_cache_dir(self.cache_dir, cutoff)
                self._store.delete_older(cutoff, self.bad_verdict)   # the bad-verdict log stays forever
                self._cleanup_extra()
            except (OSError, sqlite3.Error) as e:
                self.log.warning(f"cleanup failed: {e}")   # keep the thread alive for the next round
