"""Shared base of the four AI water reports (province_flood, national_forecast, north_route, bkk_districts).

Each subclass refreshes its data on a timer, then, when the data's signature (sig) changed or the last report is
older than ai_max_age, asks the local model about it and keeps the last good answer. The subclass writes refresh,
analyse, status, _state and its own __init__; this class runs the loop, saves the state and does the model bookkeeping.
"""
import json
import threading
import time
from datetime import datetime

from backend.core import local_llm
from backend.core.atomic_file import write_json_atomic


class AiReporter:
    first_wait: int        # seconds before the first refresh
    interval: int          # seconds between refreshes (the module's REFRESH_SECONDS)
    ai_max_age: int        # seconds a report may stay without a new model call (the module's AI_MAX_AGE)
    facts_label = "ข้อมูล"
    log = None

    def _ask(self, system, facts, schema, max_tokens):
        prompt = (f"{self.facts_label} (JSON):\n{json.dumps(facts, ensure_ascii=False, separators=(',', ':'))}\n\n"
                  f"เวลาปัจจุบัน {datetime.now().strftime('%Y-%m-%d %H:%M')} (เวลาไทย)\nส่งเป็น JSON ตาม schema เท่านั้น")
        # caller: token usage is counted per module, else it lands on this base module
        return local_llm.json_object(local_llm.default.chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                                           max_tokens=max_tokens, temperature=0.2, json_schema=schema,
                                                           caller=type(self).__module__))

    def _write_ai(self, sig, build):
        """Runs build() -> the report without model, generated_at and took_s, unless the sig is unchanged and the
        report is young enough. A failure keeps the last report and its sig."""
        age = time.time() - ((self.ai or {}).get("generated_at") or 0)
        if sig == self.ai_sig and age < self.ai_max_age:
            return
        if not local_llm.default.enabled():
            with self.lock:
                self.ai_error = "ยังไม่ได้ตั้งค่าโมเดล AI (LOCAL_LLM_MODEL)"
            return
        with self.lock:
            self.ai_running = True
        started = time.time()
        try:
            report = build()
        except Exception as e:  # noqa: BLE001 - model down or bad JSON: keep the last report
            with self.lock:
                self.ai_error, self.ai_running = f"{local_llm.default.model}: {str(e)[:160]}", False
            self.log.warning(f"model failed: {e}")
            return
        report.update(model=local_llm.default.model, generated_at=int(time.time()), took_s=round(time.time() - started, 1))
        with self.lock:
            self.ai, self.ai_sig, self.ai_error, self.ai_running = report, sig, None, False
        self._save()

    def _state(self):
        raise NotImplementedError   # subclass: what _save writes, called with the lock held

    def _save(self):
        with self.lock:
            data = self._state()
        try:
            write_json_atomic(self.path, data, ensure_ascii=False)
        except OSError as e:
            self.log.warning(f"save failed: {e}")

    def _loop(self):
        time.sleep(self.first_wait)
        while True:
            try:
                self.refresh()
            except Exception as e:  # noqa: BLE001 - keep the last good answer
                with self.lock:
                    self.error = str(e)[:200]
                self.log.warning(f"refresh failed: {e}")
            try:
                self.analyse()
            except Exception as e:  # noqa: BLE001 - keep the timer alive
                self.log.warning(f"analysis failed: {e}")
            time.sleep(self.interval)

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name=type(self).__name__).start()
