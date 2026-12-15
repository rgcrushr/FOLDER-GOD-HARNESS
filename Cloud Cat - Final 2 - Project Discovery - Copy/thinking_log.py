"""Passive, write-only diagnostics for the local model's thinking stream."""
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from paths import BASE_DIR

THINKING_LOG_DIR = Path(BASE_DIR) / "thinking_logs"


class ThinkingLog:
    def __init__(self, prompt, cfg, root):
        self.stream = None
        self.last_flush = time.monotonic()
        self.round = 0
        try:
            THINKING_LOG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            self.stream = (THINKING_LOG_DIR / f"thinking_{stamp}.txt").open(
                "x", encoding="utf-8", errors="backslashreplace", newline="\n")
            settings = {k: cfg.get(k) for k in (
                "model", "num_ctx", "temperature", "top_p", "repeat_penalty",
                "num_predict", "sim_enabled", "continuous_loop_mode", "system_prompt")}
            self.mark("TURN START", json.dumps({"project": str(root), "prompt": prompt,
                                                "settings": settings}, ensure_ascii=False))
        except Exception as exc:
            self._disable(exc)

    def _disable(self, exc):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
        try:
            print(f"[THINKING LOG] Logging disabled for this turn: {exc}", file=sys.stderr)
        except Exception:
            pass

    def write(self, text):
        if self.stream is None:
            return
        try:
            self.stream.write(text)
            now = time.monotonic()
            if now - self.last_flush >= 0.5:
                self.stream.flush()
                self.last_flush = now
        except Exception as exc:
            self._disable(exc)

    def mark(self, event, detail=""):
        if self.stream is None:
            return
        self.write(f"\n\n--- {event} | {datetime.now().isoformat(timespec='milliseconds')} ---\n"
                   + (str(detail) + "\n" if detail else ""))
        if self.stream is not None:
            try:
                self.stream.flush()
            except Exception as exc:
                self._disable(exc)

    def begin_round(self, emergency, resets):
        self.round += 1
        self.mark(f"ROUND {self.round} START", f"context resets={resets}; emergency={emergency}")

    def close(self):
        self.mark("TURN END")
        if self.stream is not None:
            try:
                self.stream.close()
            except Exception as exc:
                self._disable(exc)
            finally:
                self.stream = None
