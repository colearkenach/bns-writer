"""Talks to KoboldCpp's OpenAI-compatible chat endpoint, so the chat template of
whichever model is loaded is applied by KoboldCpp. Waits and retries while the
server is down, restarting, loading a model or busy with another request."""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class KoboldError(Exception):
    pass


class Cancelled(Exception):
    pass


def nothing_listening(url: str, wait: float = 0.25) -> bool:
    """True when no program is listening at the url's port on this PC (Dec 2026). Windows takes about 2 s to report a
    refused connection, and the pages check KoboldCpp / ComfyUI every few seconds, so each check of a program that was
    off cost 2 s. A local server that is running accepts at once, even while busy, so a short wait is enough. Other
    machines aren't checked (False)."""
    u = urllib.parse.urlparse(url)
    host = u.hostname or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    try:
        socket.create_connection((host, u.port or 80), timeout=wait).close()
        return False
    except OSError:
        return True


# Low effort: Qwen-based models otherwise think for minutes. Models without the setting ignore it.
THINKING = {"enable_thinking": True, "reasoning_effort": "low"}
THINK_ASK = ("Think first, in under 200 words: who is in the room now and who is not, what each of them wants and hides here, what was "
             "already said (don't say it again), and what happens next. Then write.")


class KoboldClient:
    def __init__(self, base_url: str = "http://127.0.0.1:5001", retry_seconds: float = 180, log=print):
        self.base = base_url.rstrip("/")
        self.retry_seconds = retry_seconds
        self.think_ask = THINK_ASK
        self.log = log

    # ---- small requests ------------------------------------------------
    def _get(self, path: str, timeout: float = 5):
        with urllib.request.urlopen(self.base + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, path: str, body: dict, timeout: float = 30):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def status(self) -> dict:
        """{'up': bool, 'model': str, 'ctx': int, 'version': str, 'error': str, 'thinks': bool}. thinks: started with --jinjathink false (or --jinja), so
        a model that can think does it when asked."""
        if nothing_listening(self.base):
            return {"up": False, "model": "", "ctx": 0, "version": "", "error": f"KoboldCpp isn't running ({self.base})"}
        try:
            models = self._get("/v1/models")
            model = (models.get("data") or [{}])[0].get("id", "?")
            try:
                ctx = int(self._get("/api/extra/true_max_context_length").get("value", 0))
            except Exception:
                ctx = 0
            try:
                about = self._get("/api/extra/version")
            except Exception:
                about = {}
            return {"up": True, "model": model, "ctx": ctx, "version": about.get("version", ""), "error": "",
                    "thinks": bool(about.get("jinja"))}
        except Exception as e:  # noqa: BLE001 - any failure means "not reachable"
            return {"up": False, "model": "", "ctx": 0, "version": "", "error": str(e)}

    def wait_until_up(self, cancel: threading.Event | None = None) -> dict:
        deadline = time.time() + self.retry_seconds
        delay, warned = 3, False
        while True:
            st = self.status()
            if st["up"]:
                if warned:
                    self.log(f"KoboldCpp is back ({st['model']}).")
                return st
            if time.time() >= deadline:
                raise KoboldError(
                    f"KoboldCpp is not reachable at {self.base} ({st['error']}). Start it with "
                    f"'Start Roleplay AI.bat' (or wait for a model switch to finish) and try again.")
            self.log(f"KoboldCpp is not reachable at {self.base} (it may be restarting or loading a model). "
                     f"Retrying in {delay}s...")
            warned = True
            self._sleep(delay, cancel)
            delay = min(delay * 2, 20)

    @staticmethod
    def _sleep(seconds: float, cancel: threading.Event | None) -> None:
        if cancel is None:
            time.sleep(seconds)
            return
        if cancel.wait(seconds):
            raise Cancelled()

    def count_tokens(self, text: str) -> int:
        try:
            return int(self._post("/api/extra/tokencount", {"prompt": text}, timeout=30)["value"])
        except Exception:
            return int(len(text) / 3.2)

    def abort(self) -> None:
        try:
            self._post("/api/extra/abort", {}, timeout=5)
        except Exception:
            pass

    # ---- streaming chat -------------------------------------------------------
    def stream_chat(self, messages: list[dict], max_tokens: int, temperature: float,
                    on_token=None, cancel: threading.Event | None = None, stop: list[str] | None = None,
                    extra: dict | None = None, think: int = 0):
        """Streams one completion. Returns (text, finish_reason). Retries while the server is
        unreachable or busy, but only before any text has arrived. extra: more sampler settings
        (KoboldCpp reads e.g. repetition_penalty on this endpoint). think: let the model think first, in at most this many
        tokens. That is a request of its own, so the reply still goes on from the opening the writer gives it; a model that
        doesn't think is asked without it."""
        body = {
            "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            "min_p": 0.05, "top_p": 0.95, "stream": True,
            "chat_template_kwargs": {"enable_thinking": False},       # read only by a KoboldCpp started with --jinja or --jinjathink
        }
        if extra:
            body.update(extra)
        if stop:
            body["stop"] = stop
        deadline = time.time() + self.retry_seconds
        delay = 3
        while True:
            if cancel and cancel.is_set():
                raise Cancelled()
            try:
                if think and messages[-1]["role"] == "assistant" and len(messages) > 1:
                    asked = messages[:-2] + [{**messages[-2], "content": messages[-2]["content"] + "\n\n" + self.think_ask}]
                    thoughts = self._thoughts(asked, think, temperature, cancel)
                    if thoughts:
                        body["messages"] = asked + [{"role": "assistant", "content": f"<think>\n{thoughts}\n</think>\n\n" + messages[-1]["content"]}]
                        body["chat_template_kwargs"] = THINKING
                    think = 0           # a retry doesn't think all over again
                return self._stream_once(body, on_token, cancel)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                if e.code in (503, 429) and time.time() < deadline:
                    self.log(f"KoboldCpp is busy with another request (HTTP {e.code}); retrying in {delay}s...")
                elif e.code >= 500 and time.time() < deadline:
                    self.log(f"KoboldCpp returned HTTP {e.code} ({detail}); retrying in {delay}s...")
                else:
                    raise KoboldError(f"KoboldCpp returned HTTP {e.code}: {detail}") from e
            except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
                if time.time() >= deadline:
                    raise KoboldError(
                        f"KoboldCpp is not reachable at {self.base} ({e}). Start it with 'Start Roleplay AI.bat' "
                        "(or wait for a model switch to finish) and try again.") from e
                self.log(f"KoboldCpp is not reachable (it may be restarting or loading a model); retrying in {delay}s...")
            self._sleep(delay, cancel)
            delay = min(delay * 2, 20)

    def go_on(self, text: str, max_tokens: int, temperature: float, cancel: threading.Event | None = None, stop: list[str] | None = None,
              extra: dict | None = None) -> str:
        """Goes on writing a document, with no chat around it (scene_event.py): the model carries on in the manner of what stands
        there instead of answering as an assistant."""
        body = {"prompt": text, "max_tokens": max_tokens, "temperature": temperature, "min_p": 0.05, "top_p": 1, "top_k": 0, "stream": True, **(extra or {})}
        if stop:
            body["stop"] = stop
        deadline, delay = time.time() + self.retry_seconds, 3
        while True:
            if cancel and cancel.is_set():
                raise Cancelled()
            try:
                return self._stream_once(body, None, cancel, "/v1/completions")[0]
            except urllib.error.HTTPError as e:
                if e.code < 500 and e.code != 429 or time.time() >= deadline:
                    raise KoboldError(f"KoboldCpp returned HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from e
            except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
                if time.time() >= deadline:
                    raise KoboldError(f"KoboldCpp is not reachable at {self.base} ({e}). Start it with 'Start Roleplay AI.bat' and try again.") from e
            self._sleep(delay, cancel)
            delay = min(delay * 2, 20)

    def _thoughts(self, messages: list[dict], max_tokens: int, temperature: float, cancel) -> str:
        """What the model thinks before it answers, "" when it doesn't. KoboldCpp sends thoughts apart (reasoning_content);
        the answer itself isn't wanted here, so the request is stopped where it begins."""
        body = {"messages": messages, "max_tokens": max_tokens, "temperature": temperature, "min_p": 0.05, "top_p": 0.95,
                "stream": True, "chat_template_kwargs": THINKING}
        req = urllib.request.Request(self.base + "/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        got: list[str] = []
        with urllib.request.urlopen(req, timeout=600) as resp:
            for raw in resp:
                if cancel and cancel.is_set():
                    self.abort()
                    raise Cancelled()
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    delta = (json.loads(line[5:]).get("choices") or [{}])[0].get("delta") or {}
                except json.JSONDecodeError:
                    continue            # [DONE]
                if delta.get("reasoning_content"):
                    got.append(delta["reasoning_content"])
                elif (delta.get("content") or "").strip():
                    self.abort()
                    break
        text = "".join(got).strip()
        if not text:
            return ""
        # Cut off by the limit: end on a whole line, or the reply carries the half thought on inside the scene.
        if text[-1] not in ".!?)\"'" and "\n" in text:
            text = text[:text.rfind("\n")].rstrip()
        return text + "\n\nThat's enough. Now the text itself, nothing else."

    def _stream_once(self, body: dict, on_token, cancel, path: str = "/v1/chat/completions"):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        parts: list[str] = []
        finish = None
        try:
            resp = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError:
            raise
        with resp:
            try:
                for raw in resp:
                    if cancel and cancel.is_set():
                        self.abort()
                        raise Cancelled()
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    ch = (obj.get("choices") or [{}])[0]
                    piece = (ch.get("delta") or {}).get("content") or ch.get("text") or ""
                    if piece:
                        parts.append(piece)
                        if on_token:
                            on_token(piece)
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
            except (ConnectionError, TimeoutError, OSError) as e:
                if parts:
                    # Server went away mid-reply: keep what we have, the caller continues from it.
                    self.log(f"Connection to KoboldCpp dropped mid-reply ({e}); will continue from the partial text.")
                    return "".join(parts), "dropped"
                raise urllib.error.URLError(e)
        return "".join(parts), finish or "stop"
