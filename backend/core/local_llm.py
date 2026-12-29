"""
The AI model the server talks to: any OpenAI-compatible chat endpoint, local by default.

LM Studio serves one at http://localhost:1234/v1 (Ollama: http://localhost:11434/v1). The default model is
qwen3.5-4b, a small thinking model, so reasoning is switched off by default: the callers paste in every
fact already, and with thinking on the model spends its whole token budget reasoning and returns nothing.

    LOCAL_LLM_URL         server base URL                       http://localhost:1234/v1
    LOCAL_LLM_MODEL       model id as the server lists it       qwen3.5-4b (empty = AI off)
    LOCAL_LLM_API_KEY     bearer token, if the server wants one (empty = none)
    LOCAL_LLM_API_KEY_2   second key for the same endpoint; requests alternate between the two (empty = one key)
    LOCAL_LLM_REASONING   reasoning_effort sent with a request  none (empty = do not send)
    LOCAL_LLM_CONTEXT     context length of the model, in tokens    8192
    LOCAL_LLM_TIMEOUT     seconds per request                   240
    LOCAL_LLM_EXTRA       extra request fields as JSON; vLLM Qwen ignores reasoning_effort and turns
                          thinking off with {"chat_template_kwargs": {"enable_thinking": false}}
    LOCAL_LLM_MAX_PARALLEL  requests in flight at once per endpoint + key   3

The gateway behind LOCAL_LLM_URL allows 3 requests in flight per key (LiteLLM max_parallel_requests) and
answers 429 to a 4th. The flood watch, the helmet patrol, the agents and the chat bot all share that key,
so every Client waits for one of MAX_PARALLEL slots per endpoint + key, and retries a 429 twice. With two keys a
refused request (429, 401, 403) goes to the other key first, and the wait before a retry comes only once both are tried.
A 429 whose retry-after is longer than QUOTA_WAIT_S is a used-up quota, not a busy gateway: that key is not asked for
that model again until then, at most QUOTA_PAUSE_MAX_S. With every key paused, chat() raises the 429 without a request.

The flood and traffic agents use `default`. The chat bot uses `chat`, which reads the same names with a CHAT_LLM_
prefix and falls back to the LOCAL_LLM_ value for any it does not set, so the chat can point at another
endpoint (a hosted API, a LiteLLM proxy) while the flood agent stays on the local model. With the server
off or the model not loaded, both fall back to their Thai rule-based answers. The camera checks (accident
confirmation, helmet, wrong way) use `vision` the same way, with a VISION_LLM_ prefix, through look().

Every request (and every call refused while the quota is out) is counted by the module that made it, with the prompt and reply tokens the server reports
(`usage` in the OpenAI-compatible reply; image tokens are part of the prompt). usage() sums any window of
the last USAGE_KEEP_H hours for /api/ai/usage.
"""
import base64
import itertools
import json
import os
import re
import sys
import threading
import time
from collections import deque

import requests
from backend.core.log import get_logger

log = get_logger("LocalLLM")

# Thai text runs about 2.2 characters per token on the Qwen tokenizer (measured on the chat context)
CHARS_PER_TOKEN = 2.2
_THINK = re.compile(r"<think>.*?</think>", re.S)
_KEY = re.compile(r"(?:sk-|nvapi-|tm_live_)[A-Za-z0-9_-]+|\b[0-9a-f]{32,}\b")   # API keys and key hashes in gateway error text
MAX_PARALLEL = int(os.getenv("LOCAL_LLM_MAX_PARALLEL", "3"))
RETRY_429 = (2, 5)   # seconds to wait before each retry of a 429
QUOTA_WAIT_S = 60    # a retry-after longer than this is a used-up quota: a retry seconds later cannot work
QUOTA_PAUSE_MAX_S = 600   # ask again at least this often: the owner may top up the quota before retry-after
_quota_out = {}      # (url, api_key, model) -> (time to ask again, the 429 reply), shared by every Client
_slots = {}          # (url, api_key) -> BoundedSemaphore shared by every Client on that endpoint + key
_slots_lock = threading.Lock()
_turn = itertools.count()   # which key goes first, shared by every Client


def _slot(url, api_key):
    with _slots_lock:
        return _slots.setdefault((url, api_key), threading.BoundedSemaphore(MAX_PARALLEL))


USAGE_KEEP_H = 24
_usage = deque()     # (time, caller module, model, prompt tokens, reply tokens, seconds, ok)
_usage_lock = threading.Lock()
_started = time.time()


def _record(caller, model, prompt, reply, seconds, ok):
    now = time.time()
    with _usage_lock:
        _usage.append((now, caller, model, prompt, reply, seconds, ok))
        while _usage and _usage[0][0] < now - USAGE_KEEP_H * 3600:
            _usage.popleft()


def note_cloud(model, resp, caller=None):
    """Count a Gemini or Claude reply made outside Client.chat under the calling module, so /api/ai/usage
    shows the cloud tokens too (Gemini: usage_metadata, thinking counted as reply; Claude: usage)."""
    caller = caller or sys._getframe(1).f_globals.get("__name__", "?")   # caller= for helpers that call on behalf of a module
    gem = getattr(resp, "usage_metadata", None)
    if gem is not None:
        prompt = gem.prompt_token_count or 0
        reply = (gem.candidates_token_count or 0) + (getattr(gem, "thoughts_token_count", 0) or 0)
    else:
        used = getattr(resp, "usage", None)
        prompt, reply = getattr(used, "input_tokens", 0) or 0, getattr(used, "output_tokens", 0) or 0
    _record(caller, model, int(prompt), int(reply), 0.0, True)


def usage(minutes=30):
    """Requests and tokens per calling module over the last `minutes` (as far back as the server has run)."""
    now = time.time()
    since = now - minutes * 60
    with _usage_lock:
        rows = [u for u in _usage if u[0] >= since]
    by = {}
    for _, caller, model, prompt, reply, seconds, ok in rows:
        d = by.setdefault(caller, {"caller": caller, "model": model, "calls": 0, "errors": 0, "prompt_tokens": 0,
                                   "reply_tokens": 0, "seconds": 0.0})
        d["calls"] += 1
        d["errors"] += 0 if ok else 1
        d["prompt_tokens"] += prompt
        d["reply_tokens"] += reply
        d["seconds"] += seconds
    callers = sorted(by.values(), key=lambda d: -(d["prompt_tokens"] + d["reply_tokens"]))
    for d in callers:
        d["total_tokens"] = d["prompt_tokens"] + d["reply_tokens"]
        d["avg_tokens"] = round(d["total_tokens"] / max(1, d["calls"] - d["errors"]))
        d["seconds"] = round(d["seconds"], 1)
    covered = min(minutes * 60, now - _started)
    total = sum(d["total_tokens"] for d in callers)
    return {"minutes": minutes, "covered_minutes": round(covered / 60, 1), "calls": sum(d["calls"] for d in callers),
            "prompt_tokens": sum(d["prompt_tokens"] for d in callers), "reply_tokens": sum(d["reply_tokens"] for d in callers),
            "total_tokens": total, "tokens_per_hour": round(total * 3600 / covered) if covered >= 300 else None,
            "callers": callers}


# The gateway's Qwen sometimes writes Thai marks out of order with a long Thai prompt: a tone mark before the
# vowel above it ("น้ี" for "นี้"), the same mark twice ("ขััด"), or nikhahit + sara aa for sara am ("น้ํา").
# These look broken in the browser, so they are put back in Unicode order before any caller sees the text.
_TONE_FIRST = re.compile(r"([่-์])([ัิ-ฺ็])")
_TWICE = re.compile(r"([ัิ-ฺ็-๎])\1+")


def fix_thai(text):
    """Thai combining marks in their proper order, each once."""
    text = text.replace("ํา", "ำ")
    text = _TONE_FIRST.sub(r"\2\1", text)
    return _TWICE.sub(r"\1", text)


# Appended to every prompt whose Thai text people read; image checks and extraction prompts do not use it.
PLAIN_THAI = """

วิธีใช้คำ (ใช้กับทุกข้อความภาษาไทยที่เขียนให้คนอ่าน)
- เขียนเหมือนเล่าให้คนในบ้านฟัง คนที่ไม่รู้เรื่องน้ำ อากาศ หรือจราจร อ่านรอบเดียวต้องเข้าใจ
- หนึ่งประโยคบอกเรื่องเดียว ใช้ประโยคสั้น บอกก่อนว่าเกิดอะไร ที่ไหน แล้วค่อยบอกว่าควรทำอะไร
- ใช้คำที่พูดกันทุกวันแทนคำทางการ เช่น "ฝนตกไปมากแล้ว" แทน "ปริมาณฝนสะสมสูง", "น้ำอาจขึ้นอีก" แทน "ระดับน้ำมีแนวโน้มเพิ่มขึ้น", "รถติด" แทน "การจราจรหนาแน่น", "เลี่ยงถนนนี้" แทน "ควรหลีกเลี่ยงการสัญจร"
- ถ้าจำเป็นต้องใช้คำยาก ให้อธิบายสั้น ๆ ต่อท้ายทันที
- ใส่เฉพาะตัวเลขที่ช่วยให้คนตัดสินใจได้ ประโยคละไม่เกินหนึ่งตัว ตัวเลขอื่นให้บอกเป็นคำ เช่น "คลองล้นแล้ว" "ฝนจะตกหนัก"
- ตัวอย่างการเขียน (ดูแค่วิธีเขียน ห้ามนำเนื้อหาไปใช้)
  ยาก: "ระดับน้ำในคลองสูงเกินความจุและยังคงเพิ่มขึ้นอย่างต่อเนื่อง ประชาชนควรเฝ้าระวังอย่างใกล้ชิด"
  ง่าย: "คลองล้นแล้ว และน้ำยังขึ้นอยู่ ใครอยู่ริมคลองให้ยกของขึ้นที่สูง"
- คำง่ายต้องไม่ทำให้ความหมายเปลี่ยน: ตัวเลข ชื่อสถานที่ และระดับความเสี่ยงต้องตรงกับข้อมูล เรื่องที่เป็นการคาดการณ์หรือยังไม่ยืนยันต้องบอกให้ชัด
- ถ้าต้องตอบเป็น JSON ให้คงชื่อฟิลด์และค่าที่กำหนดให้เลือกไว้ตามเดิม"""


def json_object(text):
    """The JSON object in a model reply, from its first { to its last }. ValueError when there is none."""
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def _schema_in_prompt(messages, schema):
    """The messages with the JSON schema asked for in words, for an endpoint without response_format."""
    rule = ("Reply with one JSON object only, no other text, that matches this JSON schema:\n"
            + json.dumps(schema, ensure_ascii=False))
    # Qwen's chat template takes a system message only at the start
    if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
        return [{**messages[0], "content": messages[0]["content"] + "\n\n" + rule}, *messages[1:]]
    return [{"role": "system", "content": rule}, *messages]


class ContextTooLong(Exception):
    """The prompt does not fit the context the model is loaded with."""


class Client:
    def __init__(self, prefix="LOCAL_LLM"):
        def env(name, default):
            v = os.getenv(f"{prefix}_{name}")
            if v is None:
                v = os.getenv(f"LOCAL_LLM_{name}", default)
            return v.strip()
        self.url = env("URL", "http://localhost:1234/v1").rstrip("/")
        self.model = env("MODEL", "qwen3.5-4b")
        self.api_key = env("API_KEY", "")
        # a client with its own key uses only its own second key; LOCAL_LLM_API_KEY_2 belongs to the default endpoint
        own = os.getenv(f"{prefix}_API_KEY")
        pair = ([own, os.getenv(f"{prefix}_API_KEY_2")] if own is not None
                else [os.getenv("LOCAL_LLM_API_KEY"), os.getenv("LOCAL_LLM_API_KEY_2")])
        self.api_keys = list(dict.fromkeys(k.strip() for k in pair if k and k.strip())) or [""]
        self.reasoning = env("REASONING", "none")
        self.context = int(env("CONTEXT", "8192"))
        self.timeout = int(env("TIMEOUT", "240"))
        # extra request fields as JSON, e.g. {"chat_template_kwargs": {"enable_thinking": false}} for vLLM
        self.extra = json.loads(env("EXTRA", "") or "{}")
        # False once the endpoint refuses response_format (the 9arm gateway: "Metered requests do not support
        # response_format"); the schema then goes into the prompt instead, and the callers cut the JSON out
        self.response_format = True

    def enabled(self):
        return bool(self.model)

    def token_budget(self, *texts, reply_tokens=0):
        """Tokens left in the context after these texts and the reply, by the character estimate."""
        used = sum(len(t or "") for t in texts) / CHARS_PER_TOKEN
        return int(self.context - used - reply_tokens)

    def look(self, system, jpeg, text, max_tokens=300, temperature=0.1, timeout=None):
        """One JPEG and a text question under a system prompt. Returns the reply text, counted under the caller."""
        image = "data:image/jpeg;base64," + base64.standard_b64encode(jpeg).decode("ascii")
        return self.chat([{"role": "system", "content": system},
                          {"role": "user", "content": [{"type": "image_url", "image_url": {"url": image}},
                                                       {"type": "text", "text": text}]}],
                         max_tokens=max_tokens, temperature=temperature, timeout=timeout,
                         caller=sys._getframe(1).f_globals.get("__name__", "?"))

    def _paused(self, key):
        """(time to ask again, the 429 reply) while this key's quota is used up, else None."""
        out = _quota_out.get((self.url, key, self.model))
        return out if out and time.time() < out[0] else None

    def quota_out(self):
        """True while every key's quota is used up: asking again in a few seconds cannot work."""
        return all(self._paused(k) for k in self.api_keys)

    def _note_quota(self, key, resp):
        """Pause the key when a 429 says to come back much later than the retries do. True when it is paused."""
        try:
            wait = float(resp.headers.get("retry-after") or 0)
        except ValueError:   # an HTTP date: treated as a short limit
            return False
        if not wait > QUOTA_WAIT_S:
            return False
        _quota_out[(self.url, key, self.model)] = (time.time() + min(wait, QUOTA_PAUSE_MAX_S), resp)
        return True

    def chat(self, messages, max_tokens=1200, temperature=0.4, json_schema=None, timeout=None, caller=None):
        """messages: [{role: system|user|assistant, content}]. Returns the reply text (thinking stripped)."""
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
                **self.extra}
        if self.reasoning:
            body["reasoning_effort"] = self.reasoning
        if json_schema:
            if self.response_format:
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "reply", "strict": True, "schema": json_schema}}
            else:
                body["messages"] = _schema_in_prompt(messages, json_schema)
        timeout = timeout or self.timeout
        caller = caller or sys._getframe(1).f_globals.get("__name__", "?")
        started = time.time()
        turn = next(_turn) % len(self.api_keys)
        paused = {k: self._paused(k) for k in self.api_keys}
        keys = [k for k in self.api_keys[turn:] + self.api_keys[:turn] if not paused[k]]
        if not keys:
            _record(caller, self.model, 0, 0, 0.0, False)   # still a failed call for /api/ai/usage
            until, resp = min(paused.values(), key=lambda p: p[0])
            raise requests.HTTPError(f"429 AI quota used up, next request in {max(1, round(until - time.time()))}s", response=resp)
        n = len(keys)
        for i, wait in enumerate((*RETRY_429, None)):
            key = keys[i % len(keys)]
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            slot = _slot(self.url, key)
            if not slot.acquire(timeout=timeout):
                raise RuntimeError(f"no free slot on the AI endpoint in {timeout}s ({MAX_PARALLEL} in flight)")
            try:
                resp = requests.post(f"{self.url}/chat/completions", json=body, headers=headers, timeout=timeout)
                if resp.status_code == 400 and "response_format" in body and "response_format" in resp.text:
                    log.info(f"{self.url} refuses response_format: the JSON schema goes into the prompt")
                    self.response_format = False
                    del body["response_format"]
                    body["messages"] = _schema_in_prompt(messages, json_schema)
                    resp = requests.post(f"{self.url}/chat/completions", json=body, headers=headers, timeout=timeout)
                refused = resp.status_code == 429 or (n > 1 and resp.status_code in (401, 403))
                if resp.status_code == 429 and self._note_quota(key, resp):
                    keys.remove(key)
                if not refused or wait is None or not keys:
                    break
            finally:
                slot.release()
            if resp.status_code == 429 and i + 1 >= n:
                time.sleep(wait)   # without the slot: another caller may use it meanwhile
        if not resp.ok:
            _record(caller, self.model, 0, 0, time.time() - started, False)
        if resp.status_code == 400 and "context" in resp.text:
            raise ContextTooLong(resp.text[:200])
        if resp.status_code == 429:
            # the body says which gateway limit was hit (parallel requests, rpm or tpm); keys in it are masked
            limits = {k: v for k, v in resp.headers.items() if "ratelimit" in k.lower() or k.lower() == "retry-after"}
            log.info(f"429 for {caller} after {i} retries: "
                  f"{_KEY.sub('<key>', resp.text[:400])} {limits or ''}".rstrip())
        resp.raise_for_status()
        data = resp.json()
        used = data.get("usage") or {}
        _record(caller, self.model, int(used.get("prompt_tokens") or 0), int(used.get("completion_tokens") or 0),
                time.time() - started, True)
        choice = data["choices"][0]
        text = fix_thai(_THINK.sub("", choice["message"].get("content") or "").strip())
        if not text:
            raise RuntimeError(f"empty reply (finish_reason={choice.get('finish_reason')})")
        return text


default = Client("LOCAL_LLM")
chat_client = Client("CHAT_LLM")
vision = Client("VISION_LLM")
