"""Simple GUI chat client for a local Ollama model.

Standard library only (tkinter + urllib) — no third-party packages.
Settings are stored in bench_settings.json, which lives next to this file.

The whole app is a single window: SIM memory and settings are pages inside
the main window (with Back/Done buttons), and the post-answer rating prompt
is a compact inline bar at the bottom of the chat — no pop-ups, and the
response stays fully readable.

Multi-file project mode is ALWAYS ON in this client: every chat turn runs
the project-scoped file-tool loop from multi_file_mode.py (list/read/search/
write/replace/batch edit/run_python/run_javascript) against an active project
folder. Conversation transcripts are persisted beside the harness but never
restored automatically.

Run:  py -3 gui.py   (or double-click launch.bat)
"""
import copy
import json
import os
import queue
import shutil
import threading
import tkinter as tk
import urllib.request
from datetime import datetime
from tkinter import filedialog, messagebox, scrolledtext, ttk

EMERGENCY_NOTICE = ("[CONTEXT EMERGENCY] You are the current model approaching its context limit. "
    "Stop the task and decide what survives. Output only a compact continuation handoff: "
    "remaining wishlist, user constraints, completed edits, verified results, failures, "
    "unfinished work and exact next steps. Do not call tools. The next context will receive your output directly.")


def estimate_context(messages, tools):
    return (len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools, ensure_ascii=False))) // 3 + 128


from multi_file_mode import (
    TOOL_DEFINITIONS,
    ToolProgress,
    with_tool_guidance,
    _execute_tool,
    _materialize_tool_calls,
    _prepare_tool_call,
    _merge_streamed_tool_calls,
    _persist_session,
    _project_system_prompt,
    load_project_state,
    start_project_mode,
)
from thinking_log import ThinkingLog
from trophies import Collection, TrophyRoom, AchievementToast, successful_tool
from kitty_arcade import Progress, Arcade, Hopper, KittyRunner
from bookmark_delta import PREFIX as DELTA_PREFIX, snapshot_project, source_delta
from ollama_client import (
    configure_ollama_host,
    is_connection_error,
    iter_ollama_lines,
    ollama_base,
    server_status,
    show_url,
    unload_model,
    replay_context,
)
from sim_memory import (
    load_sim_entries,
    retrieve_sim_lessons,
    run_sim_retrospective,
)
from paths import (BASE_DIR, SETTINGS_FILE, MULTI_FILE_STATE_FILE,
                   MULTI_FILE_DATA_DIR, atomic_write)

RESET_TOOL = {"type": "function", "function": {"name": "reset_context",
    "description": "After completing a distinct task, archive and clear old context. Call alone. Include remaining wishlist, constraints, completed work and next action in handoff.",
    "parameters": {"type": "object", "properties": {"handoff": {"type": "string"}}, "required": ["handoff"]}}}

DEFAULTS = {
    "model": "hf.co/ajgazin/Swift-1.5-Qwen3.8-27B-Uncensored-Dynamic-MTP-GGUF:UD-Q3_K_XL",
    # Base URL of the Ollama server (the `ollama serve` process, usually in an
    # admin CMD window). Leave as-is for the standard local endpoint; set a
    # custom host/port here if your server listens elsewhere. The OLLAMA_HOST
    # environment variable also works and is checked before this value.
    "ollama_host": "http://localhost:11434",
    "num_ctx": 16384,
    "temperature": 0.55,
    "top_p": 0.90,
    "repeat_penalty": 1.08,
    "num_predict": -1,
    "system_prompt": (
        "You are a helpful, sharp assistant skilled in precise technical "
        "logic and engaging writing. For coding tasks, prioritize complete, "
        "working, maintainable solutions. Avoid unnecessary rewrites."
    ),
    "sim_enabled": True,
    "show_thinking": True,
    "sim_retrospective_tokens": 650,
    "sim_max_injected_lessons": 5,
    "sim_max_injected_chars": 3200,
    "night_mode": False,
    "continuous_loop_mode": False,
}


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update(saved)
    except Exception:
        pass
    # Ignore the obsolete two-skin preference in older settings files.
    cfg.pop("studio_skin", None)
    return cfg


def save_cfg(cfg):
    atomic_write(SETTINGS_FILE, json.dumps(cfg, indent=2, ensure_ascii=False))


# ----------------------------------------------------------------- themes --
# Day/night palettes. Every widget is recoloured from these two dicts by
# ChatApp.apply_theme(), so a single toggle restyles the whole window.
from pastel_ui import (DAY_PALETTE, NIGHT_PALETTE, Card, SoftButton, Kitty,
                       configure_fonts, code_family, CHAT_SIZE, PillScrollbar,
                       soften_scrollbar)


_MODEL_INFO_CACHE = {}


def fetch_model_info(model):
    """Fetch model metadata from Ollama's /api/show (cached per host/model).

    Returns a dict with the raw keys we need (layer counts for the
    GPU/CPU split), or None if Ollama is unreachable / model unknown.
    """
    if not model:
        return None
    cache_key = (ollama_base(), model)
    cached = _MODEL_INFO_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        request = urllib.request.Request(
            show_url(),
            data=json.dumps({"name": model}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        info = {
            key: data.get(key)
            for key in ("general.n_gpu_layers", "general.n_gpu",
                        "general.num_layer")
            if key in data
        }
        _MODEL_INFO_CACHE[cache_key] = info
        return info
    except Exception:
        return None


def gpu_cpu_split(model):
    """Return (gpu_pct, cpu_pct) from Ollama's layer offload info, or None."""
    info = fetch_model_info(model)
    if not info:
        return None
    n_gpu = info.get("general.n_gpu_layers")
    total = info.get("general.num_layer")
    if not isinstance(n_gpu, int) or not isinstance(total, int) or total <= 0:
        return None
    gpu_pct = max(0.0, min(100.0, 100.0 * n_gpu / total))
    return (gpu_pct, 100.0 - gpu_pct)


def is_recoverable_stream_failure(exc):
    """Return True for context exhaustion and interrupted/server-failed streams.

    Deliberately excludes an Ollama server that is simply offline/refusing new
    connections: condensation cannot run until that server is available again.
    """
    code = getattr(exc, "code", None)
    if isinstance(code, int) and code >= 500:
        return True
    name = type(exc).__name__.lower()
    message = f"{name}: {exc}".lower()
    if any(term in message for term in (
            "connection refused", "actively refused", "failed to establish",
            "cannot connect", "can't connect", "no connection could be made")):
        return False
    context_terms = (
        "context length", "context window", "context limit", "maximum context",
        "context size", "num_ctx", "prompt is too long", "prompt too long",
        "input length", "token limit", "exceeds the available context",
        "context checkpoint", "maximum number of tokens",
    )
    stream_terms = (
        "internal server error", "server error", "http error 5", "status code 5",
        "remote end closed", "remotedisconnected", "incompleteread",
        "incomplete read", "connection reset", "connection aborted",
        "broken pipe", "timed out", "unexpected eof", "unexpected end of",
        "stream ended before", "stream disconnected", "chunkedencodingerror",
    )
    return (any(term in message for term in context_terms + stream_terms)
            or name in {"remotedisconnected", "incompleteread"})


def format_stats_line(stats):
    """Format a stats dict from Ollama's done message into one display line."""
    parts = []
    tokens = stats.get("eval_count") if stats else None
    speed = None
    if isinstance(tokens, (int, float)) and tokens > 0:
        parts.append(f"{int(tokens):,} tokens")
        duration = stats.get("eval_duration")
        if isinstance(duration, (int, float)) and duration > 0:
            speed = tokens / (duration / 1_000_000_000.0)
    if speed is not None:
        parts.append(f"{speed:.1f} tok/s")
    split = stats.get("split") if stats else None
    if split:
        gpu_pct, cpu_pct = split
        parts.append(f"GPU {gpu_pct:.0f}% / CPU {cpu_pct:.0f}%")
    return " · ".join(parts) if parts else ""


class ContextMeter(tk.Canvas):
    """Compact theme-aware meter; animate only while visible and >= 90%."""

    def __init__(self, parent):
        super().__init__(parent, width=144, height=13, highlightthickness=0,
                         borderwidth=0, background=DAY_PALETTE["bg"])
        self.pct = 0.0
        self.palette = DAY_PALETTE
        self._timer = None
        self._phase = 0
        self._track = self.create_rectangle(2, 2, 142, 11, width=0)
        self._fill = self.create_rectangle(2, 3, 2, 10, width=0)
        self.bind("<Map>", self._sync_animation)
        self.bind("<Unmap>", self._pause)
        self.bind("<Destroy>", self._pause)
        self._draw()

    def set_palette(self, palette):
        self.palette = palette
        self.configure(background=palette["bg"])
        self._draw()

    def set_value(self, pct):
        pct = max(0.0, min(100.0, float(pct)))
        if pct != self.pct:
            self.pct = pct
            self._draw()
        self._sync_animation()

    def _color(self):
        pal = self.palette
        if self.pct < 75:
            return pal["meter_fill"]
        if self.pct < 90:
            return pal["meter_warn"]
        # Enter red at 90%, deepening smoothly toward the full-context color.
        a, b = pal["meter_hot"], pal["meter_red"]
        t = (self.pct - 90) / 10
        return "#" + "".join(f"{round(int(a[i:i+2], 16) * (1-t) + int(b[i:i+2], 16) * t):02x}"
                             for i in (1, 3, 5))

    def _position_fill(self):
        # Move just the fill by one vertical pixel; the track and UI stay still.
        offset = (0, 1, 0, -1)[self._phase]
        self.coords(self._fill, 2, 3 + offset,
                    2 + 140 * self.pct / 100, 10 + offset)

    def _draw(self):
        self.itemconfigure(self._track, fill=self.palette["meter_track"])
        self.itemconfigure(self._fill, fill=self._color(),
                           state="normal" if self.pct else "hidden")
        self._position_fill()

    def _sync_animation(self, event=None):
        if self.pct >= 90 and self.winfo_ismapped():
            if self._timer is None:
                self._timer = self.after(140, self._tick)
        else:
            self._pause()

    def _tick(self):
        self._timer = None
        if self.pct >= 90 and self.winfo_ismapped():
            self._phase = (self._phase + 1) % 4
            self._position_fill()
            self._timer = self.after(140, self._tick)
        else:
            self._pause()

    def _pause(self, event=None):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None
        if self._phase:
            self._phase = 0
            if event is None or event.type != tk.EventType.Destroy:
                self._position_fill()


class GuardedButton(tk.Canvas):
    """Small two-click safety cover. Animation runs only when clicked."""

    def __init__(self, parent, command):
        super().__init__(parent, width=50, height=42, highlightthickness=0,
                         borderwidth=0, cursor="hand2")
        self.command = command
        self.position = 0.0
        self.opened = False
        self.animating = False
        self.locked = False
        self.bind("<Button-1>", self._click)
        self._draw()

    def _draw(self):
        self.delete("all")
        self.create_rectangle(8, 19, 42, 39, fill="#282b30", outline="#727780")
        self.create_oval(13, 21, 37, 37, fill="#710e15", outline="#401015", width=2)
        self.create_oval(15, 20, 35, 33, fill="#ed292e", outline="#ff6868")
        self.create_arc(18, 22, 32, 30, start=25, extent=130,
                        style="arc", outline="#ff9a9a", width=2)
        # Hinge is fixed. The lid swings up, revealing the red switch.
        t = self.position
        y = 38 - 34 * t
        self.create_polygon(7, 18, 43, 18, 43 - 2*t, y, 7 + 2*t, y,
                            fill="#555b63", outline="#969da5", width=2)
        for x in (12, 23, 34):
            self.create_line(x, 19, x + 3, y - (1 if y > 19 else -1),
                             fill="#b2a26b", width=2)
        self.create_rectangle(6, 15, 44, 19, fill="#34383e", outline="#777e86")

    def _animate(self, target):
        self.animating = True
        self.position = max(0.0, min(1.0, self.position + (0.125 if target else -0.125)))
        self._draw()
        if self.position == target:
            self.animating = False
            self.opened = bool(target)
        else:
            self.after(18, lambda: self._animate(target))

    def _click(self, event):
        if self.locked or self.animating:
            return
        if not self.opened:
            self._animate(1.0)
        elif event.y >= 19 and 8 <= event.x <= 42:
            self._animate(0.0)
            self.command()
        else:
            self._animate(0.0)


class LiveIntervention:
    """Single pending correction, scoped to one worker; never cancels a tool."""
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None
        self.stream = None
        self.accepting = False

    def start(self):
        with self.lock:
            self.pending = self.stream = None
            self.accepting = True

    def offer(self, text):
        with self.lock:
            if not self.accepting or self.pending is not None:
                return False
            self.pending = text
            stream = self.stream
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass  # The worker also observes the pending correction.
        return True

    def attach(self, stream):
        with self.lock:
            self.stream = stream
            pending = self.pending is not None
        if pending:
            stream.close()

    def detach(self):
        with self.lock:
            self.stream = None

    def waiting(self):
        with self.lock:
            return self.pending is not None

    def take(self, final=False):
        with self.lock:
            text, self.pending = self.pending, None
            if final and text is None:
                self.accepting = False
            return text

    def finish(self):
        with self.lock:
            self.accepting = False
            self.pending = self.stream = None


class ChatApp:
    def __init__(self, root):
        self.root = root
        self.cfg = load_cfg()
        # Point all Ollama calls at the configured server (the `ollama serve`
        # process, usually running in an elevated/admin CMD window). The
        # OLLAMA_HOST environment variable takes precedence over this setting.
        host = None if os.environ.get("OLLAMA_HOST") else self.cfg.get("ollama_host")
        configure_ollama_host(host)
        self.q = queue.Queue()
        self.busy = False
        self.stop_event = threading.Event()
        self.intervention = LiveIntervention()
        self._response = None
        self._in_thinking = False    # tracks the thinking block for layout
        self.pending_rating = None   # (prompt, response) awaiting a rating
        self._settings_probe_seq = 0  # guards against stale probe results
        self.context_used = 0
        self._bookmark = None
        self._bookmark_reverting = False
        self._bookmark_pending = False
        self._worker_active = False
        self._sim_reviews = 0
        self._last_system_prompt = None

        # Project selection persists, but conversation history is deliberately
        # instance-local. Preserve the previous JSON transcript as an archive
        # for manual Load Memory, then start this instance with empty history.
        self.project_session = load_project_state()
        if self.project_session:
            had_history = bool(self.project_session.get("history"))
            archived = self._archive_previous_transcript(self.project_session)
            self.project_session["history"] = []
            self.project_session["state"]["history"] = []
            if had_history and archived:
                _persist_session(self.project_session)
        if not self.project_session:
            try:
                self.project_session = start_project_mode(BASE_DIR)
            except Exception as exc:
                print(f"[GUI] Could not start project mode: {exc}")

        root.title("Ollama Studio • Cloud Cat")
        self.ui_family = configure_fonts(root)
        self.code_family = code_family(root)
        root.option_add("*Font", "TkDefaultFont")
        # Use the extra room on a 1440p display, but stay within smaller screens.
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(1440, int(screen_w * .94)), min(950, int(screen_h * .88))
        root.geometry(f"{width}x{height}")
        root.minsize(min(1080, width), min(720, height))

        # --- studio header -------------------------------------------------
        header = Card(root, padding=12)
        header.pack(fill="x", padx=12, pady=(12, 5))
        top = header.body
        bar = tk.Frame(top)
        bar.pack(fill="x")
        self.kitty = Kitty(bar)
        self.kitty.pack(side="left", padx=(0, 5))
        self._kitty_game = None
        self._vault = Collection(os.path.join(BASE_DIR, ".kitty_vault", "badges.json"))
        self._arcade_progress = Progress(os.path.join(BASE_DIR, ".kitty_vault", "arcade.json"))
        self._trophy_room = None
        self._achievement_toast = AchievementToast(root, self._arcade_palette(), self._open_badge)
        self.kitty.configure(cursor="hand2", takefocus=True)
        self.kitty.bind("<Button-1>", self._open_runner_before_unlock)
        self.kitty.bind("<Double-Button-1>", self._open_kitty_game)
        self.kitty.bind("<Return>", self._open_kitty_game)
        self.kitty.bind("<space>", self._open_kitty_game)
        self.brand = tk.Label(bar, text="Cloud Cat  ♡", anchor="w",
                              font=(self.ui_family, 23, "bold"))
        self.brand._skin_fg = "user"
        self.brand.pack(side="left", expand=True, fill="x")
        self.brand.bind("<Double-Button-1>", self._open_trophy_room)
        root.bind("<Control-Shift-A>", self._open_trophy_room)
        self.night_btn = SoftButton(bar, text="Night", command=self._toggle_night)
        self.night_btn.pack(side="right", padx=(4, 0))
        for label, action in (("Settings", self.open_settings), ("SIM", self.open_sim),
                              ("Project", self.open_project), ("Clear chat", self.clear_chat)):
            SoftButton(bar, text=label, command=action, role={"SIM": "pink", "Project": "mint"}.get(label, "button")).pack(side="right", padx=3)
        self.model_label = tk.Label(top, text=self.cfg["model"], anchor="w",
                                    justify="left", font=(self.ui_family, 12, "bold"))
        self.model_label._skin_fg = "muted"
        self.model_label.pack(fill="x", pady=(3, 0))
        top.bind("<Configure>", lambda e: self.model_label.configure(wraplength=max(100, e.width-4)))

        # --- page container (all screens live here; no pop-ups) -----------
        self.page_container = tk.Frame(root)
        self.page_container.pack(fill="both", expand=True)
        self.pages = {}
        self.current_page = None

        self._build_chat_page()
        self._build_project_page()
        self._build_sim_page()
        self._build_settings_page()
        root.protocol("WM_DELETE_WINDOW", self._close_studio)

        # --- status bar -----------------------------------------------------
        self.status = tk.Label(root, text="=^._.^=   Ready.", anchor="w", padx=12, pady=4, font=(self.ui_family, 12, "bold"))
        self.status._skin_fg = "status"
        self.status.pack(fill="x", side="bottom", padx=4, pady=(0, 3), before=self.page_container)

        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.focus_set()

        self.log(
            f"Ollama endpoint: {ollama_base()}\n"
            f"Model: {self.cfg['model']}\n"
            "Type a message and press Send.\n\n",
            "sys",
        )
        self.show_page("chat")
        self.apply_theme()
        # Non-blocking startup probe: if the admin-CMD `ollama serve` is not up
        # yet, tell the user exactly what to do without freezing the window.
        root.after(150, self._probe_server_on_start)
        root.after(60, self.poll_queue)

    def _close_studio(self):
        self._achievement_toast.clear()
        if self._kitty_game is not None: self._kitty_game.pause()
        self._arcade_progress.save()
        self.root.destroy()

    def _arcade_palette(self):
        return NIGHT_PALETTE if self.cfg.get("night_mode") else DAY_PALETTE

    def _open_runner_before_unlock(self, event=None):
        if not self._arcade_progress.unlocked:
            return self._open_kitty_game()

    def _open_kitty_game(self, event=None):
        if not self._arcade_progress.unlocked:
            self._launch_arcade_game(0)
            return "break"
        if "arcade" not in self.pages:
            self.pages["arcade"] = Arcade(self.page_container, self._arcade_palette(),
                self._arcade_progress, self._launch_arcade_game, self.back_to_chat)
        self.show_page("arcade")
        self.pages["arcade"].draw()
        self.pages["arcade"].canvas.focus_set()
        return "break"

    def _launch_arcade_game(self, index):
        if index not in (0, 1) or (index == 1 and not self._arcade_progress.unlocked):
            return
        old = self.pages.get("arcade_game")
        if self.current_page == "arcade_game" and self._arcade_game_index == index:
            old.canvas.focus_set()
            return
        if self.current_page == "arcade_game":
            self.back_to_chat()
        if old is not None:
            self.pages.pop("arcade_game")
            old.destroy()
        self._arcade_game_index = index
        progress = self._arcade_progress.data
        if index == 0:
            game = KittyRunner(self.page_container, self._arcade_palette(),
                progress["runner_best"], self._save_kitty_best, self._kitty_played,
                self._kitty_coins, self._leave_arcade_game, on_studio=self.back_to_chat,
                easy=bool(progress["easy_mode"]), on_mode=self._save_runner_mode)
        else:
            game = Hopper(self.page_container, self._arcade_palette(), progress["flight_best"],
                self._save_flight_best, lambda: self._achievement("flight"), self._leave_arcade_game,
                on_studio=self.back_to_chat)
        self._kitty_game = self.pages["arcade_game"] = game
        self.show_page("arcade_game")
        game.canvas.focus_set()

    def _leave_arcade_game(self):
        if self._arcade_progress.unlocked:
            self._open_kitty_game()
        else:
            self.back_to_chat()

    def _save_runner_mode(self, easy):
        self._arcade_progress.data["easy_mode"] = int(easy)
        self._arcade_progress.save()

    def _save_kitty_best(self, score):
        self._arcade_progress.data["runner_best"] = max(self._arcade_progress.data["runner_best"], score)
        if score >= 250: self._achievement("score")
        if score >= 750: self._achievement("master")

    def _save_flight_best(self, score):
        self._arcade_progress.data["flight_best"] = max(self._arcade_progress.data["flight_best"], score)
        if score >= 25: self._achievement("pilot")

    def _kitty_coins(self, count, round_coins):
        was_unlocked = self._arcade_progress.unlocked
        self._arcade_progress.data["coins"] += count
        self._arcade_progress.save()
        if self._arcade_progress.unlocked:
            if not was_unlocked: self._sync_progress_visibility()
            self._achievement("coins")
        if round_coins >= 50: self._achievement("velocity")

    def _kitty_played(self):
        self._achievement("game")
        if self.busy and self._worker_active: self._achievement("multitask")

    def _open_trophy_room(self, event=None):
        if "vault" not in self.pages:
            self._trophy_room = self.pages["vault"] = TrophyRoom(self.page_container,
                self._vault, self._arcade_palette(), self.back_to_chat)
        self.show_page("vault")
        self._trophy_room._layout()
        self._trophy_room.canvas.focus_set()
        return "break"

    def _open_badge(self, key):
        self._open_trophy_room()
        self._trophy_room.show_badge(key)

    def _achievement(self, key):
        vault = getattr(self, "_vault", None)
        if vault is not None:
            self._show_achievement(vault.unlock(key))

    def _show_achievement(self, badge):
        # Inline notification only: never open a separate window or steal focus.
        if badge is None: return
        if self.current_page == "vault" and self._trophy_room is not None:
            self._trophy_room._layout()
        self._achievement_toast.push(badge)
        if self._vault.error:
            print("[VAULT] Unlock could not be saved:", self._vault.error)

    def _reset_arcade_progress(self):
        if not self._arcade_progress.unlocked: return
        if not self._reset_pending:
            self._reset_pending = True
            self.reset_progress_btn.configure(text="Confirm reset")
            self.reset_progress_note.configure(text="Erase all coins, high scores and badges? Click Confirm reset.")
            self.cancel_reset_btn.pack(side="left", padx=5)
            return
        arcade_ok = self._arcade_progress.reset()
        badges_ok = self._vault.reset()
        self._achievement_toast.clear()
        old = self.pages.pop("arcade_game", None)
        if old is not None: old.destroy()
        self._kitty_game = None
        self._cancel_progress_reset()
        self.reset_progress_note.configure(text="Progress cleared. Cloud Hopper is locked again." if arcade_ok and badges_ok else "Reset could not fully save. Check file permissions and retry.")
        if "arcade" in self.pages: self.pages["arcade"].draw()
        if self._trophy_room is not None: self._trophy_room._layout()
        self._sync_progress_visibility()

    def _sync_progress_visibility(self):
        if not hasattr(self, "progress_controls"): return
        if self._arcade_progress.unlocked:
            self.progress_cats.pack_forget()
            self.progress_controls.pack(fill="x")
            self.progress_title.configure(text="05  /  Arcade & achievements")
        else:
            self.progress_controls.pack_forget()
            self.progress_cats.pack(fill="x")
            self.progress_title.configure(text="05  /  Kitten corner")

    def _cancel_progress_reset(self):
        self._reset_pending = False
        self.reset_progress_btn.configure(text="Reset all progress")
        self.cancel_reset_btn.pack_forget()
        self.reset_progress_note.configure(text="Only games and badges. Chat, SIM and project files are unaffected.")

    def _probe_server_on_start(self):
        """Background-check Ollama reachability once at startup."""
        threading.Thread(target=self._startup_probe_worker, daemon=True).start()

    def _startup_probe_worker(self):
        status = server_status(timeout=3)
        if status["reachable"]:
            self.q.put(("server_ok", ollama_base()))
        else:
            self.q.put(("server_down", status.get("detail", "")))

    # ------------------------------------------------------------- pages --
    def _build_chat_page(self):
        page = tk.Frame(self.page_container)
        self.pages["chat"] = page
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)

        chat_card = Card(page, padding=12)
        chat_card.grid(row=0, column=0, sticky="nsew", padx=12, pady=(3, 5))
        chat_header = tk.Frame(chat_card.body)
        chat_header.pack(fill="x", pady=(0, 6))
        title = tk.Label(chat_header, text="Conversation  ♡    =^._.^=", font=(self.ui_family, 15, "bold"), anchor="w")
        title._skin_fg = "user"
        chat_header.columnconfigure(0, weight=1)
        title.grid(row=0, column=0, sticky="ew")
        self.jump_live = SoftButton(chat_header, text="↓ Latest", command=lambda: self.chat.yview_moveto(1.0), role="mint")
        chat_header.rowconfigure(0, minsize=self.jump_live.winfo_reqheight())
        self.jump_live.grid(row=0, column=1)
        self.jump_live.grid_remove()
        self.chat = scrolledtext.ScrolledText(
            chat_card.body, wrap="word", state="disabled", width=40, height=8,
            font=(self.code_family, CHAT_SIZE, "bold"), relief="flat", borderwidth=0, padx=6, pady=6, spacing1=2, spacing3=2,
        )
        self.chat.pack(fill="both", expand=True)
        self.chat_scroll = soften_scrollbar(self.chat)
        self.chat.configure(yscrollcommand=self._chat_scroll_changed)
        self.chat.tag_configure("user", foreground="#0b5394")
        self.chat.tag_configure("ai", foreground="#1a1a1a")
        self.chat.tag_configure(
            "think_header", foreground="#7c6a4d",
            font=(self.code_family, CHAT_SIZE, "bold"), spacing1=8, spacing2=2)
        self.chat.tag_configure(
            "thinking", foreground="#6f8296",
            font=(self.code_family, 12, "bold"), lmargin1=14, lmargin2=14,
            background="#eef2f6")
        self.chat.tag_configure("sep", foreground="#c8ccd0")
        self.chat.tag_configure("tool", foreground="#2e6b34")
        self.chat.tag_configure("sys", foreground="#777777")

        # --- inline rating bar (hidden until a response finishes) --------
        self.rating_bar = Card(page, role="panel", padding=9)
        rrow1 = tk.Frame(self.rating_bar.body)
        rrow1.pack(fill="x")
        rating_title = tk.Label(rrow1, text="SIM  ♡  How did it go, little star?", anchor="w",
                                font=(self.ui_family, 13, "bold"))
        rating_title.pack(fill="x", pady=(0, 4))
        choices = tk.Frame(rrow1)
        choices.pack(fill="x")
        self.rating_var = tk.StringVar()
        for value, label in ((4, "Perfect"), (3, "Almost there"),
                             (2, "Mostly broken"), (1, "Didn't run")):
            SoftButton(choices, text=label, value=str(value),
                       variable=self.rating_var).pack(side="left", padx=(0, 5))
        rrow2 = tk.Frame(self.rating_bar.body)
        rrow2.pack(fill="x", pady=(5, 0))
        note_shell = Card(rrow2, role="text_bg", padding=6)
        note_shell.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.rating_note = tk.Entry(note_shell.body)
        self.rating_note.pack(fill="x", expand=True)
        self.rating_note.insert(0, "Optional note: what worked or failed?")
        self.rating_note.bind("<FocusIn>", self._rating_note_focus_in)
        SoftButton(rrow2, text="Save rating", command=self.save_rating, role="accent").pack(side="right")
        SoftButton(rrow2, text="Skip", command=self.skip_rating).pack(side="right", padx=6)

        # Compact meter: uses existing usage events, with no extra model polling.
        context_row = tk.Frame(page)
        context_row.grid(row=2, column=0, sticky="ew", padx=18, pady=(2, 0))
        self.context_label = tk.Label(context_row, text="Context: waiting for usage data",
                                      anchor="w", font=(self.code_family, 12, "bold"), pady=0)
        self.context_label._skin_fg = "muted"
        self.context_bar = ContextMeter(context_row)
        self.context_bar.pack(side="left")
        self.context_label.pack(side="left", padx=(8, 0))

        memory_row = tk.Frame(page)
        memory_row.grid(row=3, column=0, sticky="ew", padx=18, pady=(3, 0))
        self.load_memory_btn = SoftButton(
            memory_row, text="Load memory  ♡", command=self.load_memory, role="mint")
        self.load_memory_btn.pack(side="left", padx=(6, 0))
        self.continuous_loop_var = tk.BooleanVar(
            value=bool(self.cfg.get("continuous_loop_mode", False)))
        self.continuous_loop_check = SoftButton(
            memory_row, text="Continuous Loop Mode",
            variable=self.continuous_loop_var,
            command=self._toggle_continuous_loop)
        self.continuous_loop_check.pack(side="left", padx=(10, 0))
        self.bookmark_button = GuardedButton(memory_row, self._bookmark_press)
        self.bookmark_button.pack(side="left", padx=(10, 2))
        self.bookmark_label = tk.Label(memory_row, text="Bookmark", anchor="w")
        self.bookmark_label._skin_fg = "user"
        self.bookmark_label.pack(side="left")
        self.bookmark_release = SoftButton(memory_row, text="Release", command=self._release_bookmark, role="pink")

        self.composer_card = Card(page, padding=10)
        self.composer_card.grid(row=4, column=0, sticky="ew", padx=12, pady=(5, 6))
        bottom = self.composer_card.body
        self.interrupt_row = tk.Frame(bottom)
        tk.Label(self.interrupt_row, text="Live intervention", anchor="e",
                 font=(self.ui_family, 11, "bold")).pack(side="left", padx=(0, 8))
        self.interrupt_entry = tk.Entry(self.interrupt_row, font=(self.ui_family, 12))
        self.interrupt_entry.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=3)
        self.interrupt_btn = SoftButton(self.interrupt_row, text="Interrupt & resume", command=self.interrupt, role="pink")
        self.interrupt_btn.pack(side="right")
        self.interrupt_entry.bind("<Return>", self.interrupt)
        self.message_hint = hint = tk.Label(bottom, text="Your message  ♡  (づ｡◕‿‿◕｡)づ", anchor="w", font=(self.ui_family, 13, "bold"))
        hint._skin_fg = "muted"
        hint.pack(fill="x", pady=(0, 5))
        entry_shell = Card(bottom, role="text_bg", padding=7)
        entry_shell.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry = tk.Entry(entry_shell.body, font=(self.ui_family, 14, "bold"))
        self.entry.pack(fill="x", expand=True, ipady=2)
        self.send_btn = SoftButton(bottom, text="Send  ♡", command=self.send, role="accent")
        self.send_btn.pack(side="right")
        self.stop_btn = SoftButton(bottom, text="Stop", command=self.stop,
                                  state="disabled", role="danger")
        self.stop_btn.pack(side="right", padx=6)

    # ---------------------------------------------------------- project --
    def _build_project_page(self):
        page = tk.Frame(self.page_container)
        self.pages["project"] = page

        body = tk.Frame(page)
        body.pack(fill="both", expand=True, padx=10, pady=10)

        project_head = tk.Frame(body)
        project_head.pack(fill="x")
        SoftButton(project_head, text="Choose project folder...", command=self.choose_project_folder, role="mint").pack(side="right", anchor="n", padx=4)
        project_title = tk.Frame(project_head)
        project_title.pack(side="left", fill="x", expand=True)
        self._page_heading(project_title, "Project  ✿", "A tiny home for your files.  =^._.^=")
        card = Card(body)
        card.pack(fill="x", pady=(0, 12))
        info = card.body
        self.project_info = tk.Label(info, text="", anchor="w", justify="left",
                                     background="#eef2f6", padx=8, pady=6)
        self.project_info.pack(fill="both", expand=True)

        hint = tk.Label(
            body, anchor="w", justify="left",
            text=("Multi-file project mode is ALWAYS ON in this client. Every "
                  "chat turn runs the file-tool loop (list / read / search / "
                  "write / replace / batch edit / run_python / run_javascript) "
                  "against the active project folder shown above. Choosing a folder "
                  "automatically loads its complete readable text into Ollama and stands by "
                  "for your bookmark or next prompt.\n\n"
                  "The conversation JSON is still saved beside the harness, "
                  "but it is NOT restored automatically on startup. Use "
                  "Load memory to bring an older transcript into a new chat."))
        hint.pack(fill="x")
        body.bind("<Configure>", lambda e: (hint.configure(wraplength=max(100, e.width-12)), self.project_info.configure(wraplength=max(100, e.width-35))))

        buttons = tk.Frame(page)
        buttons.pack(fill="x", side="bottom", padx=10, pady=(0, 10), before=body)
        SoftButton(buttons, text="Back to chat", command=self.back_to_chat)\
            .pack(side="left")

    def _project_info_text(self):
        session = self.project_session
        if not session:
            return "No active project. Chat is disabled until a folder is chosen."
        root = str(session["root"])
        history = session.get("history", []) or []
        lines = [f"Active project root:\n{root}",
                 f"Active conversation messages: {len(history)}"]
        state_file = "multi_file_state.json (beside the harness)"
        lines.append(f"State file: {state_file}")
        return "\n".join(lines)

    def refresh_project_page(self):
        self.project_info.configure(text=self._project_info_text())

    def open_project(self):
        if self._bookmark is not None:
            self.set_status("Release the bookmark before switching projects.")
            return
        if self.busy:
            self.set_status("Wait for the current response to finish.")
            return
        self.refresh_project_page()
        self.show_page("project")

    def choose_project_folder(self):
        if self._bookmark is not None or self.busy or self._worker_active:
            return
        if self._sim_reviews:
            self.set_status("Wait for the SIM review to finish before loading a project.")
            return
        folder = filedialog.askdirectory(
            title="Choose the project folder for multi-file mode",
            initialdir=str(self.project_session["root"])
            if self.project_session else BASE_DIR)
        if not folder:
            return
        if self.project_session and self.project_session.get("history"):
            if not self._archive_previous_transcript(self.project_session):
                messagebox.showerror(
                    "Could not preserve current memory",
                    "The current transcript could not be archived, so the project was not switched.",
                    parent=self.root)
                return
        try:
            self.project_session = start_project_mode(folder)
            self._last_system_prompt = None
        except Exception as exc:
            self.set_status(f"Could not switch project: {exc}")
            return
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self.refresh_project_page()
        self.log(f"\n[PROJECT] Multi-file mode now active for:\n"
                 f"{self.project_session['root']}\n\n", "sys")
        # Selecting a workspace is not a model request. Start with an empty
        # transcript; initial file metadata is collected before inference.
        self.pending_rating = None
        self.rating_bar.grid_remove()
        self._in_thinking = False
        self.context_used = 0
        self.context_bar.set_value(0)
        self.context_label.configure(text="Context: 0 / " + f"{int(self.cfg['num_ctx']):,}")
        self.bookmark_button.locked = False
        self.show_page("chat")
        self.set_busy(False)
        self.set_status("Project ready — bookmark available; send your prompt.")

    def _rating_note_focus_in(self, event=None):
        # Clear the placeholder hint when the user starts typing a note.
        if self.rating_note.get().startswith("Optional note:"):
            self.rating_note.delete(0, "end")

    def _build_sim_page(self):
        page = tk.Frame(self.page_container)
        self.pages["sim"] = page

        body = tk.Frame(page)
        body.pack(fill="both", expand=True, padx=10, pady=10)

        self._page_heading(body, "SIM diary  ♡", "A little scrapbook of what worked, and what did not.")
        stats_card = Card(body)
        stats_card.pack(fill="x", pady=(0, 8))
        self.sim_status_text = tk.Text(stats_card.body, height=5, wrap="word",
                                       state="disabled")
        self.sim_status_text.pack(fill="x")

        diary_card = Card(body)
        diary_card.pack(fill="both", expand=True)
        self.sim_recent = scrolledtext.ScrolledText(diary_card.body, height=10,
                                                    wrap="word",
                                                    state="disabled")
        self.sim_recent.pack(fill="both", expand=True, pady=(8, 0))
        self.sim_scroll = soften_scrollbar(self.sim_recent)

        buttons = tk.Frame(page)
        buttons.pack(fill="x", side="bottom", padx=10, pady=(0, 10), before=body)
        SoftButton(buttons, text="Back to chat", command=self.back_to_chat)\
            .pack(side="left")
        SoftButton(buttons, text="Refresh", command=self.refresh_sim_page)\
            .pack(side="right", padx=4)
        SoftButton(buttons, text="Enable/Disable SIM",
                  command=self.toggle_sim_enabled).pack(side="right", padx=4)

    def _build_settings_page(self):
        page = tk.Frame(self.page_container)
        self.pages["settings"] = page

        heading = tk.Frame(page)
        heading.pack(fill="x", padx=20, pady=(8, 0))
        self._page_heading(heading, "Settings  ✧", "Make this little cloud feel like home.")

        # Three-column layout: no page-level scrolling. System prompt is editable.
        self.settings_canvas = None
        outer = tk.Frame(page)
        outer.pack(fill="both", expand=True, padx=16, pady=4)
        for col in range(3): outer.columnconfigure(col, weight=1, uniform="settings")
        left = tk.Frame(outer); left.grid(row=0, column=0, sticky="nsew", padx=(0,6))
        center = tk.Frame(outer); center.grid(row=0, column=1, sticky="nsew", padx=3)
        right = tk.Frame(outer); right.grid(row=0, column=2, sticky="nsew", padx=(6,0))
        self.settings_fields = {}

        def section(parent, title):
            card = Card(parent, padding=8)
            card.pack(fill="x", pady=(0,6))
            body = card.body
            self._section_title(body, title)
            return body

        def add_row(parent, label, key):
            row = tk.Frame(parent); row.pack(fill="x", pady=1)
            lbl = tk.Label(row, text=label, anchor="w", font=(self.ui_family,12,"bold"))
            entry = tk.Entry(row, width=6)
            entry._settings_input = True
            if key in ("model", "ollama_host"):
                lbl.pack(fill="x"); entry.pack(fill="x", ipady=1)
            else:
                lbl.pack(side="left", padx=(0,4)); entry.pack(side="right", fill="x", expand=True, ipady=1)
            self.settings_fields[key] = entry

        server = section(left, "01  /  Ollama server")
        add_row(server, "Server (host:port)", "ollama_host")
        self.settings_server_status = tk.Label(server, text="", anchor="w", justify="left", wraplength=350)
        self.settings_server_status.pack(fill="x")
        add_row(server, "Model", "model")
        sampling = section(center, "03  /  Model parameters")
        for label,key in (("Context (num_ctx)","num_ctx"),("Temperature","temperature"),("Top P","top_p"),("Repeat penalty","repeat_penalty"),("Max output (-1 unlimited)","num_predict")):
            add_row(sampling,label,key)
        self.settings_thinking_var = tk.BooleanVar(value=True)
        SoftButton(sampling, text="Show thinking stream", variable=self.settings_thinking_var, anchor="w").pack(anchor="w", pady=2)

        prompt = section(left, "02  /  System prompt")
        self.settings_sp = tk.Text(prompt, height=3, width=20, wrap="word")
        self.settings_sp._settings_input = True
        self.settings_sp.pack(fill="x", expand=True)
        sim = section(right, "04  /  SIM memory")
        self.settings_sim_var = tk.BooleanVar(value=True)
        SoftButton(sim, text="Enable SIM lessons & ratings", variable=self.settings_sim_var, anchor="w").pack(anchor="w")
        add_row(sim, "Retrospective tokens", "sim_retrospective_tokens")
        add_row(sim, "Max injected lessons", "sim_max_injected_lessons")
        add_row(sim, "Max lesson chars", "sim_max_injected_chars")
        progress = section(right, "05  /  Kitten corner")
        self.progress_title = progress.winfo_children()[0]
        self.progress_cats = tk.Frame(progress)
        cats = tk.Frame(self.progress_cats); cats.pack(anchor="w")
        for i in range(6):
            kitten = Kitty(cats); kitten.set_busy(i % 3 == 1); kitten.pack(side="left",padx=1)
        tk.Label(self.progress_cats,text="=^._.^=   ♡   ฅ^•ﻌ•^ฅ",anchor="w",font=(self.ui_family,12,"bold")).pack(fill="x")
        self.progress_controls = tk.Frame(progress)
        self._reset_pending = False
        self.reset_progress_note = tk.Label(self.progress_controls, anchor="w", justify="left", wraplength=340,
            text="Only games and badges. Chat, SIM and project files are unaffected.", font=(self.ui_family,11,"bold"))
        self.reset_progress_note.pack(fill="x", pady=(0,4))
        reset_row = tk.Frame(self.progress_controls); reset_row.pack(fill="x")
        self.reset_progress_btn = SoftButton(reset_row,text="Reset all progress",command=self._reset_arcade_progress,role="danger")
        self.reset_progress_btn.pack(side="left")
        self.cancel_reset_btn = SoftButton(reset_row,text="Cancel",command=self._cancel_progress_reset)
        self._sync_progress_visibility()
        self.settings_error = tk.Label(page, text="", anchor="w")
        self.settings_error._skin_fg = "danger_fg"
        self.settings_error.pack(fill="x", padx=16, side="bottom", before=outer)
        buttons = tk.Frame(page)
        buttons.pack(fill="x", side="bottom", padx=16, pady=(4,10), before=outer)
        SoftButton(buttons,text="Back to chat",command=self.back_to_chat).pack(side="left")
        tk.Label(buttons,text="Multi-file project mode: always on",anchor="center").pack(side="left",padx=12)
        SoftButton(buttons,text="Save & Done",command=self.save_settings,role="accent").pack(side="right")

    def _section_title(self, parent, title):
        label = tk.Label(parent,text=title,anchor="w",font=(self.ui_family,16,"bold"))
        label._skin_fg = "user"
        label.pack(fill="x",pady=(0,2))
        rule = tk.Frame(parent,height=2)
        rule._skin_surface = "border"
        rule.pack(fill="x",pady=(0,4))

    def _page_heading(self, parent, title, subtitle):
        label = tk.Label(parent, text=title, anchor="w", font=(self.ui_family, 24, "bold"))
        label._skin_fg = "user"
        label.pack(fill="x")
        label = tk.Label(parent, text=subtitle, anchor="w", justify="left")
        label._skin_fg = "muted"
        label.pack(fill="x", pady=(3, 5))
        rule = tk.Frame(parent, height=2)
        rule._skin_surface = "border"
        rule.pack(fill="x", pady=(0, 10))

    def show_page(self, name):
        if name not in self.pages or name == self.current_page:
            return
        if self.current_page == "arcade_game":
            self._kitty_game.pause()
            self._arcade_progress.save()
        if self.current_page == "settings" and getattr(self, "_reset_pending", False):
            self._cancel_progress_reset()
        for pname, pframe in self.pages.items():
            if pname == name:
                pframe.pack(fill="both", expand=True)
            else:
                pframe.pack_forget()
        self.current_page = name
        if name == "settings": self._sync_progress_visibility()
        if self._achievement_toast.active is not None: self._achievement_toast.lift()

    def back_to_chat(self):
        self.show_page("chat")
        self.entry.focus_set()

    # ------------------------------------------------------------------ UI --
    def _chat_at_bottom(self, last=None):
        if last is None:
            last = self.chat.yview()[1]
        if float(last) >= 0.999999:
            return True
        # Tk estimates scrollbar fractions for mixed-height, wrapped lines.
        # The last display line can be fully visible even when last < 1.
        line = self.chat.dlineinfo("end-1c")
        return bool(line and line[1] + line[3] <= self.chat.winfo_height())

    def _chat_scroll_changed(self, first, last):
        self.chat_scroll.set(first, last)
        at_bottom = self._chat_at_bottom(last)
        if at_bottom and self.jump_live.winfo_manager():
            self.jump_live.grid_remove()
        elif not at_bottom and not self.jump_live.winfo_manager():
            self.jump_live.grid()

    def log(self, text, tag):
        follow = self._chat_at_bottom()
        self.chat.configure(state="normal")
        self.chat.insert("end", text, tag)
        if follow:
            self.chat.yview_moveto(1.0)
        self.chat.configure(state="disabled")

    def set_status(self, text):
        self._status_text = text
        self.status.configure(text="=^._.^=   " + text)

    # ------------------------------------------------------------- theme --
    def apply_theme(self):
        """Recolor every widget (and the chat tags) for day/night mode."""
        night = bool(self.cfg.get("night_mode", False))
        pal = self._arcade_palette()
        bg = pal["bg"]
        self.set_status(getattr(self, "_status_text", "Ready."))

        self.root.configure(bg=bg)
        # Keep the top-bar toggle label in sync with the active mode.
        btn = getattr(self, "night_btn", None)
        if btn is not None:
            try:
                btn.configure(text="☾ Night" if night else "☀ Day")
            except tk.TclError:
                pass
        self._achievement_toast.set_palette(pal)
        for widget in self.root.winfo_children():
            self._apply_theme_widget(widget, pal)

        # Chat text tags (colors are not inherited from the palette above).
        chat = getattr(self, "chat", None)
        if chat is not None:
            chat.configure(background=pal["chat_bg"], foreground=pal["fg"])
            chat.tag_configure("user", foreground=pal["user"])
            chat.tag_configure("ai", foreground=pal["fg"])
            chat.tag_configure(
                "think_header", foreground=pal["muted"],
                font=(self.code_family, CHAT_SIZE, "bold"), spacing1=8, spacing2=2)
            chat.tag_configure(
                "thinking", foreground=pal["thinking_fg"],
                font=(self.code_family, 12, "bold"), lmargin1=14, lmargin2=14,
                background=pal["thinking_bg"])
            chat.tag_configure("sep", foreground=pal["muted"])
            chat.tag_configure("tool", foreground=pal["tool"])
            chat.tag_configure("sys", foreground=pal["muted"])

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TScrollbar", background=pal["button"], troughcolor=pal["surface"],
                        bordercolor=pal["surface"], darkcolor=pal["button"],
                        lightcolor=pal["button"], arrowcolor=pal["muted"], width=10)
        style.map("TScrollbar", background=[("active", pal["hover"])])
        self.sim_recent.tag_configure("head", foreground=pal["user"], font=(self.ui_family, 13, "bold"))
        self.sim_recent.tag_configure("body", foreground=pal["fg"])

    def _apply_theme_widget(self, widget, pal):
        """Apply the inherited surface color and semantic control roles."""
        if widget is getattr(getattr(self, "_achievement_toast", None), "canvas", None):
            return
        if any(widget is getattr(self, "pages", {}).get(k) for k in ("arcade", "arcade_game", "vault")):
            widget.set_palette(pal)
            return
        role = getattr(widget, "_skin_surface", getattr(widget.master, "_skin_surface", "bg"))
        widget._skin_surface = role
        bg, fg = pal[role], pal["fg"]
        wtype = widget.winfo_class()
        if isinstance(widget, Card):
            widget.set_palette(pal, role)
            # The backdrop is painted by Card, and the body owns its surface.
            self._apply_theme_widget(widget.body, pal)
            return
        if isinstance(widget, (SoftButton, Kitty, PillScrollbar)):
            widget.set_palette(pal, role)
        elif isinstance(widget, ContextMeter):
            widget.set_palette(pal)
        elif wtype in ("Frame", "Label", "Canvas", "Message"):
            widget.configure(background=bg)
            if wtype in ("Label", "Message"):
                widget.configure(foreground=pal[getattr(widget, "_skin_fg", "fg")])
        elif wtype in ("Entry", "Text"):
            widget.configure(background=pal["text_bg"] if wtype == "Entry" else bg, foreground=fg,
                             insertbackground=fg, selectbackground=pal["selection"],
                             selectforeground=pal["selection_fg"], relief="flat", borderwidth=0,
                             highlightthickness=0,
                             highlightbackground=pal["border"], highlightcolor=pal["user"])
            if getattr(widget, "_settings_input", False):
                widget.configure(background=pal["text_bg"], highlightthickness=1)
            if wtype == "Entry":
                widget.configure(disabledbackground=pal["disabled"], disabledforeground=pal["disabled_fg"])
        elif wtype == "Scrollbar":
            widget.configure(background=pal["button"], troughcolor=bg,
                             activebackground=pal["hover"], relief="flat", borderwidth=0,
                             highlightthickness=0, width=11, elementborderwidth=0)
        for child in widget.winfo_children():
            self._apply_theme_widget(child, pal)

    def _bookmark_press(self):
        if self._bookmark_reverting or self._bookmark_pending:
            return
        if self._bookmark is None:
            if self.busy or self._worker_active or self._sim_reviews:
                self.set_status("Bookmark requires an idle chat and completed SIM review.")
                return
            if not self.project_session:
                self.set_status("Choose a project before bookmarking.")
                return
            # A deep snapshot survives even a lossy Continuous Loop handoff.
            try:
                files = snapshot_project(self.project_session["root"])
            except Exception as exc:
                self.set_status(f"Could not capture bookmark: {exc}")
                return
            self._bookmark = {
                "files": files,
                "history": copy.deepcopy(self.project_session.get("history", [])),
                "system": self._last_system_prompt or _project_system_prompt(self.project_session, self.cfg),
                "chat": self.chat.get("1.0", "end-1c"),
                "tags": {tag: tuple(map(str, self.chat.tag_ranges(tag)))
                         for tag in self.chat.tag_names() if tag != "sel"},
            }
            self.pending_rating = None
            self.rating_bar.grid_remove()
            self.bookmark_label.configure(text="Bookmarked")
            self.bookmark_release.pack(side="left", padx=(4, 0))
            self.log(f"\n[BOOKMARKED] {len(files):,} project files fingerprinted.\n", "sys")
            self.set_status("Bookmarked. Open the cover and press red again to revert.")
            self._achievement("bookmark")
            return
        if self._worker_active:
            # Stop and join logically via the worker's final queue event. No
            # writer may persist branch messages after the restore begins.
            self._bookmark_pending = True
            self.bookmark_button.locked = True
            self.stop()
            self.set_status("Stopping branch before reverting...")
        else:
            self._start_bookmark_revert()

    def _release_bookmark(self):
        if self._bookmark is None or self.busy or self._worker_active or self._bookmark_reverting or self._bookmark_pending:
            return
        self._bookmark = None
        self.bookmark_label.configure(text="Bookmark")
        self.bookmark_release.pack_forget()
        self.set_status("Bookmark released. Current conversation and file edits kept.")

    def _start_bookmark_revert(self):
        self._bookmark_pending = False
        self._bookmark_reverting = True
        self.bookmark_button.locked = True
        self.bookmark_label.configure(text="Reverting...")
        self.set_busy(True)
        self.stop_btn.configure(state="disabled")
        self.pending_rating = None
        self.rating_bar.grid_remove()
        self.set_status("Reverting: comparing project files, then unloading Ollama runner...")
        threading.Thread(target=self._bookmark_revert_worker,
                         args=(self._bookmark, self.project_session, dict(self.cfg)),
                         daemon=True).start()

    def _bookmark_revert_worker(self, snapshot, session, cfg):
        # Unload is mandatory, not merely an edit to the displayed token count.
        # Use a fresh event: the branch may have been stopped to reach here.
        cleared = False
        try:
            restored = copy.deepcopy(snapshot["history"])
            system = {"role": "system", "content": snapshot["system"]}
            tools = TOOL_DEFINITIONS + [RESET_TOOL]
            base = estimate_context([system, *restored], tools)
            # Reserve space for another prompt and avoid injecting oversized diffs.
            budget = max(0, (int(cfg["num_ctx"]) - 2000 - base) * 2)
            delta, counts = source_delta(snapshot["files"], snapshot_project(session["root"]),
                                         restored, budget)
            if delta:
                restored.append({"role": "user", "content": delta})
            if not unload_model(cfg["model"], threading.Event()):
                raise RuntimeError("Ollama unload was not confirmed.")
            cleared = True
            self.q.put(("bookmark_unloaded", None))
            previous = session.get("history", [])
            session["history"] = restored
            if not _persist_session(session):
                session["history"] = previous
                raise RuntimeError("Could not persist bookmarked history; retry revert.")
        except Exception as exc:
            self.q.put(("bookmark_error", (str(exc), cleared)))
            return
        # Fresh runner, original transcript plus cumulative disk delta. One disposable token warms
        # the context; it is never displayed, persisted, or executed as a tool.
        stats = None
        warning = None
        if restored:
            if estimate_context([system, *restored], tools) >= int(cfg["num_ctx"]) - 512:
                warning = "Restored history is estimated near the context limit; replay skipped to avoid truncation"
            else:
                try:
                    stats = replay_context([system, *restored], cfg, tools)
                except Exception as exc:
                    warning = str(exc)
        self.q.put(("bookmark_done", (stats, warning, counts)))

    def _finish_bookmark_revert(self, stats, warning, counts):
        snapshot = self._bookmark
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.insert("1.0", snapshot["chat"])
        for tag, ranges in snapshot["tags"].items():
            if ranges:
                self.chat.tag_add(tag, *ranges)
        self.chat.configure(state="disabled")
        self._last_system_prompt = snapshot["system"]
        self._in_thinking = False
        # Retain the original baseline, never the just-restored delta.
        self._bookmark_reverting = False
        self.bookmark_button.locked = False
        self.bookmark_label.configure(text="Reverted")
        if stats:
            self._set_context_usage(stats["prompt_eval_count"], stats.get("eval_count", 0))
        elif warning:
            self.context_label.configure(text="Context: replay unverified; send to rebuild")
        self.log("\n[REVERTED] Original bookmark restored; old runner unloaded.\n", "sys")
        self.log("[SOURCE DELTA] " + ", ".join(f"{n} {key}" for key, n in counts.items()) + "\n", "sys")
        if warning:
            self.log(f"[BOOKMARK] Replay failed: {warning}. Next prompt rebuilds restored history.\n", "sys")
        self.refresh_project_page()
        self.set_busy(False)
        self.set_status("Reverted. Send a prompt to rebuild context." if warning else
                        "Reverted. Cumulative source delta synchronized. Bookmark remains active.")
        self._achievement("revert")
        if any(counts.get(k, 0) for k in ("modified", "added", "deleted", "renamed")):
            self._achievement("delta")

    def _toggle_continuous_loop(self):
        enabled = bool(self.continuous_loop_var.get())
        self.cfg["continuous_loop_mode"] = enabled
        save_cfg(self.cfg)
        self.set_status(
            "Continuous Loop Mode enabled: live context is monitored and "
            "model-selected handoffs are carried forward automatically."
            if enabled else "Continuous Loop Mode disabled.")

    def _toggle_night(self):
        self.cfg["night_mode"] = not bool(self.cfg.get("night_mode", False))
        save_cfg(self.cfg)
        self.apply_theme()
        self.set_status(
            "Night mode on." if self.cfg["night_mode"] else "Day mode.")

    def set_busy(self, busy):
        follow = self._chat_at_bottom()
        if hasattr(self, "kitty"):
            self.kitty.set_busy(busy)
        self.busy = busy
        if busy and self._worker_active:
            self.interrupt_row.pack(fill="x", before=self.message_hint, pady=(0, 6))
            self.interrupt_entry.configure(state="normal")
            self.interrupt_btn.configure(state="normal", text="Interrupt & resume")
        else:
            self.interrupt_row.pack_forget()
        if busy:
            self.send_btn.configure(state="disabled")
            self.stop_btn.configure(state="normal")
            self.entry.configure(state="disabled")
        else:
            self.send_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.entry.configure(state="normal")
            if self.current_page == "chat":
                self.entry.focus_set()
        # Showing/hiding the extra row changes the chat viewport. Only follow
        # the end if the user was already following before that layout change.
        if follow:
            self.root.after_idle(lambda: self.chat.yview_moveto(1.0))

    def clear_chat(self):
        if self.busy:
            return
        # The persisted tool transcript belongs to the project session and is
        # intentionally kept, so an interrupted multi-file task can be resumed
        # on the next turn. Only the visible chat resets here.
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self.set_status("Chat cleared (project transcript kept).")

    def interrupt(self, event=None):
        text = self.interrupt_entry.get().strip()
        if text and self.busy and self._worker_active and self.intervention.offer(text):
            self.interrupt_entry.configure(state="disabled")
            self.interrupt_btn.configure(state="disabled", text="Queued…")
            self.set_status("Intervention queued; finishing any active tool work…")
        elif text and self.busy and self._worker_active:
            self.set_status("Intervention not sent; generation is finishing. Draft retained.")
        return "break"

    def stop(self):
        if not self.busy:
            return
        self.stop_event.set()
        self.intervention.finish()
        stream = self._response
        if stream is not None:
            try:
                # Works for both a urllib response and the streaming
                # line iterator (closing it releases the socket).
                stream.close()
            except Exception:
                pass
        self.set_status("Stopping...")

    # ------------------------------------------------------ session memory --
    def _archive_previous_transcript(self, session):
        """Keep the prior JSON available for manual import without restoring it."""
        history = session.get("history", []) or []
        if not history:
            return True
        # Refresh the active snapshot before copying it; an older state file
        # must never be mistaken for a successful archive of current memory.
        if not _persist_session(session):
            return False
        if not os.path.isfile(MULTI_FILE_STATE_FILE):
            return False
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        archive = os.path.join(
            MULTI_FILE_DATA_DIR, f"multi_file_state_archive_{stamp}.json")
        try:
            shutil.copy2(MULTI_FILE_STATE_FILE, archive)
            print(f"[MEMORY] Previous transcript archived: {archive}")
            return True
        except OSError as exc:
            print(f"[MEMORY] Could not archive previous transcript: {exc}")
            return False

    def _set_context_usage(self, prompt_tokens, output_tokens=0):
        try:
            if prompt_tokens is None or int(prompt_tokens) <= 0:
                self.context_label.configure(text="Context: Ollama did not report prompt usage")
                return
            used = max(0, int(prompt_tokens) + int(output_tokens or 0))
        except (TypeError, ValueError):
            self.context_label.configure(text="Context: usage data unavailable")
            return
        limit = max(1, int(self.cfg.get("num_ctx", 1)))
        self.context_used = used
        pct = min(100.0, 100.0 * used / limit)
        self.context_bar.set_value(pct)
        label = f"Context: {used:,} / {limit:,} ({pct:.0f}%)"
        if self.context_label.cget("text") != label:
            self.context_label.configure(text=label)
        if pct >= 99: self._achievement("danger")

    def load_memory(self):
        if self._bookmark is not None:
            self.set_status("Release the bookmark before importing memory.")
            return
        if self.busy:
            return
        if not self.project_session:
            self.set_status("Choose a project folder before loading memory.")
            return
        path = filedialog.askopenfilename(
            title="Load an older conversation JSON",
            initialdir=(MULTI_FILE_DATA_DIR if os.path.isdir(MULTI_FILE_DATA_DIR)
                       else BASE_DIR),
            filetypes=[("Harness memory JSON", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as stream:
                data = json.load(stream)
            history = data.get("history") if isinstance(data, dict) else None
            archived_root = data.get("project_root") if isinstance(data, dict) else None
            if not isinstance(history, list) or not history:
                raise ValueError("This JSON does not contain a conversation history.")
            if not all(isinstance(item, dict) and item.get("role") in {"user", "assistant", "tool"} for item in history):
                raise ValueError("Imported history must contain user, assistant or tool messages only; system instructions come from Settings.")
        except Exception as exc:
            messagebox.showerror("Could not load memory", str(exc), parent=self.root)
            return

        if archived_root:
            try:
                archived_root = os.path.normcase(os.path.abspath(archived_root))
                active_root = os.path.normcase(os.path.abspath(self.project_session["root"]))
            except Exception:
                active_root = archived_root
            if archived_root != active_root and not messagebox.askyesno(
                    "Different project folder",
                    "This memory was created with a different project folder:\n\n"
                    f"{data.get('project_root')}\n\n"
                    "Load its conversation while keeping the currently selected project folder?",
                    parent=self.root):
                return

        current = self.project_session.get("history", []) or []
        if current and not messagebox.askyesno(
                "Replace current chat memory?",
                "Loading this archive will replace the current active conversation "
                "context. Its JSON transcript remains saved.", parent=self.root):
            return
        if current and not self._archive_previous_transcript(self.project_session):
            messagebox.showerror(
                "Could not preserve current memory",
                "The current transcript could not be archived, so it was not replaced.",
                parent=self.root)
            return
        self.project_session["history"] = history
        if not self._persist_active_history():
            self.project_session["history"] = current
            messagebox.showerror(
                "Could not save loaded memory",
                "The imported transcript could not be persisted. The previous active memory was restored.",
                parent=self.root)
            return
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self._last_system_prompt = None
        self.log(f"[MEMORY LOADED] {os.path.basename(path)}\n"
                 f"Imported {len(history):,} conversation messages. "
                 "The model will receive this archive with your next prompt.\n\n", "sys")
        self.context_used = 0
        self.context_bar.set_value(0)
        self.context_label.configure(text="Context: waiting for imported memory to be evaluated")
        self.refresh_project_page()
        self.set_status(f"Loaded {len(history):,} messages. Send a prompt to scan the memory.")

    def _persist_active_history(self):
        if not self.project_session:
            return False
        self.project_session["history"] = list(self.project_session.get("history", []))
        saved = _persist_session(self.project_session)
        self.refresh_project_page()
        if not saved:
            self.set_status("Warning: conversation memory could not be saved.")
        return saved

    def _reset_context(self, session, messages, handoff):
        original = list(messages[1:])
        session["history"] = original
        # Do not create archives of a disposable experimental branch.
        # The bookmark itself is a separate deep snapshot in RAM.
        if self._bookmark is None and not self._archive_previous_transcript(session):
            raise RuntimeError("Cannot archive context; reset cancelled.")
        # Preserve original user requests and the latest model-selected handoff.
        goals = [m["content"] for m in original if m.get("role") == "user"
                 and not m.get("content", "").startswith(("[CONTEXT EMERGENCY]", DELTA_PREFIX))]
        goals = [g.split("\n\nOriginal requests:\n", 1)[-1] if g.startswith("[CONTEXT HANDOFF]") else g for g in goals]
        replacement = [{"role": "user", "content": "[CONTEXT HANDOFF]\n"
                        + handoff + "\n\nOriginal requests:\n" + "\n".join(goals) + "\n"}]
        session["history"] = replacement
        if not _persist_session(session):
            session["history"] = original
            raise RuntimeError("Cannot save handoff; reset cancelled.")
        messages[:] = [messages[0], *replacement]
        self.q.put(("tool", "[CONTEXT RESET] Handoff saved. Unloading Ollama model..."))
        if self._response is not None:
            self._response.close()
            self._response = None
        try:
            unloaded = unload_model(self.cfg["model"], self.stop_event)
        except Exception as exc:
            raise RuntimeError(f"Physical reset failed; Continuous Loop paused. Handoff saved: {exc}") from exc
        if unloaded:
            self.q.put(("tool", "[CONTEXT RESET] Model unloaded (verified via /api/ps). Reloading with handoff."))
            self.q.put(("achievement", "loop"))
        self.q.put(("context", (estimate_context(messages, TOOL_DEFINITIONS), 0)))

    # -------------------------------------------------------------- actions --
    def send(self):
        if self.busy or self._worker_active:
            return
        prompt = self.entry.get().strip()
        if not prompt:
            return
        if not self.project_session:
            self.set_status("No active project folder — open Project... first.")
            return
        self.entry.delete(0, "end")
        self.log(f"You: {prompt}\n\n", "user")

        # Multi-file mode is always on: every turn runs the file-tool loop
        # against the active project session. The system prompt and persisted
        # tool transcript come from multi_file_mode.py; SIM lessons are merged
        # into the same single system message (when sim_enabled).
        messages = self._build_project_messages(prompt)

        # Hide any leftover rating bar from the previous answer.
        self.rating_bar.grid_remove()
        self.pending_rating = None
        self._in_thinking = False

        self.stop_event.clear()
        self.intervention.start()
        self._worker_active = True
        self.set_busy(True)
        self.set_status("Generating...")
        threading.Thread(target=self._chat_worker, args=(prompt, messages),
                         daemon=True).start()

    def _chat_worker(self, prompt, messages):
        try:
            self.worker(prompt, messages)
        finally:
            self.intervention.finish()
            self.q.put(("worker_exit", None))

    def _build_project_messages(self, prompt):
        session = self.project_session
        system_prompt = _project_system_prompt(session, self.cfg)
        if self.cfg.get("sim_enabled", True):
            try:
                sim_memory = retrieve_sim_lessons(prompt, self.cfg)
            except Exception:
                sim_memory = ""
            if sim_memory:
                system_prompt += "\n\n" + sim_memory
        self._last_system_prompt = system_prompt
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(session.get("history", []) or [])
        messages.append({"role": "user", "content": prompt})
        return messages

    def worker(self, prompt, messages):
        # One full multi-file turn: stream the model, execute any file tool
        # calls locally (root-confined), and loop until a final answer. The
        # transcript is persisted after every tool round so an interrupted
        # task can resume without repeating work.
        session = self.project_session
        root = session["root"]

        emergency = False
        resets = 0
        disconnect_retries = 0
        loop_enabled = bool(self.cfg.get("continuous_loop_mode"))
        limit = int(self.cfg["num_ctx"])
        reset_tool = RESET_TOOL
        full_answer = ""
        stats = {}
        failed = False
        progress = ToolProgress()
        # Existing headless worker callers need not enable the live composer.
        live = getattr(self, "intervention", None) or LiveIntervention()

        thinking_log = ThinkingLog(prompt, self.cfg, root)
        thinking_log.mark("SYSTEM PROMPT", messages[0].get("content", ""))

        def apply_intervention(text, partial=None):
            nonlocal prompt
            thinking_log.mark("USER INTERRUPTION", text)
            if partial is not None:
                draft = "".join(part for _, part in partial)
                messages.append({"role": "assistant", "content":
                    "[Interrupted assistant draft; unfinished tool calls were not executed.]\n" + draft})
            messages.append({"role": "user", "content": text})
            session["history"] = list(messages[1:])
            if not _persist_session(session):
                raise RuntimeError("Could not save live intervention; generation stopped.")
            prompt += "\n" + text
            self.q.put(("intervention", text))

        try:
            while True:
                if self.stop_event.is_set():
                    break
                if not emergency:
                    correction = live.take()
                    if correction is not None:
                        apply_intervention(correction)
                if resets >= 50:
                    raise RuntimeError("Repeated context resets; stopped to protect history.")
                base = estimate_context(messages, TOOL_DEFINITIONS + [reset_tool])
                if loop_enabled and not emergency and base >= limit - 1000:
                    emergency = True
                    messages.append({"role": "user", "content": EMERGENCY_NOTICE})
                    self.q.put(("tool", "[CONTEXT WARNING] Emergency handoff requested."))
                if emergency:
                    base = estimate_context(messages, [])
                if emergency and base >= limit - 512:
                    raise RuntimeError("Insufficient estimated room for safe handoff; history retained.")
                payload = {
                    "model": self.cfg["model"],
                    "messages": messages,
                    "stream": True,
                    "think": True,
                    "tools": [] if emergency else TOOL_DEFINITIONS + [reset_tool],
                    "options": {key: self.cfg[key] for key in
                                ("num_ctx", "temperature", "top_p",
                                 "repeat_penalty", "num_predict")},
                }
                if emergency:
                    payload["options"]["num_predict"] = min(4096, max(256, limit - base - 256))
                    payload["think"] = False
                chars = 0
                last_live = 0
                interrupted = False
                full_content = []
                done_stats = {}
                streamed_tool_calls = []
                stream_completed = False
                thinking_log.begin_round(emergency, resets)
                stream = None
                try:
                    stream = iter_ollama_lines(payload, timeout=3600)
                    self._response = stream  # close() interrupts a blocked socket read
                    if not emergency:
                        live.attach(stream)
                    if self.stop_event.is_set():
                        stream.close()
                        break
                    for raw in stream:
                        if self.stop_event.is_set() or (not emergency and live.waiting()):
                            break
                        line = raw.decode("utf-8", "replace").strip()
                        if not line:
                            continue
                        data = json.loads(line)
                        if "error" in data:
                            raise RuntimeError(f"Ollama server error: {data['error']}")
                        msg = data.get("message") or {}
                        chunk_calls = msg.get("tool_calls")
                        if chunk_calls:
                            _merge_streamed_tool_calls(streamed_tool_calls, chunk_calls)
                            chars += len(json.dumps(chunk_calls, ensure_ascii=False)) - 2
                        thinking = msg.get("thinking") or ""
                        content = msg.get("content", "")
                        if thinking:
                            thinking_log.write(thinking)
                            full_content.append(("thinking", thinking))
                            if self.cfg.get("show_thinking", True):
                                self.q.put(("chunk", (thinking, "thinking")))
                        if content:
                            full_content.append(("content", content))
                            self.q.put(("chunk", (content, "ai")))
                        chars += len(thinking) + len(content)
                        used = base + max(0, chars) // 3
                        if used - last_live >= 100:
                            self.q.put(("context", (base, max(0, chars) // 3)))
                            last_live = used
                        if loop_enabled and not emergency and not data.get("done") and used >= limit - 1000:
                            interrupted = True
                            stream.close()
                            break
                        if data.get("done"):
                            stream_completed = True
                            done_stats = {key: data[key] for key in
                                          ("prompt_eval_count", "eval_count",
                                           "eval_duration", "prompt_eval_duration")
                                          if key in data}
                            self.q.put(("context", (done_stats.get("prompt_eval_count"),
                                                     done_stats.get("eval_count", 0))))
                            break
                    if (not interrupted and not self.stop_event.is_set() and not stream_completed
                            and (emergency or not live.waiting())):
                        raise RuntimeError(
                            "Ollama stream disconnected before its completion marker.")
                except Exception as exc:
                    thinking_log.mark("STREAM ERROR", f"{type(exc).__name__}: {exc}")
                    if emergency or not live.waiting():
                        if not self.stop_event.is_set():
                            content_text = "".join(
                                part for kind, part in full_content)
                            interrupted_note = (
                                "\n\n[The assistant response was interrupted before "
                                "the turn completed. Continue the existing task; do not "
                                "assume unfinished actions succeeded.]"
                            )
                            if streamed_tool_calls:
                                interrupted_note += (
                                    "\n[PARTIAL TOOL CALLS WERE RECEIVED BUT NOT EXECUTED "
                                    "BECAUSE THE STREAM DID NOT COMPLETE]\n" +
                                    json.dumps(streamed_tool_calls, ensure_ascii=False,
                                               separators=(",", ":"))
                                )
                            messages.append({
                                "role": "assistant",
                                "content": (content_text + interrupted_note).strip(),
                            })
                            # Persist the user's request and any partial assistant
                            # output before recovery. Never execute incomplete tool calls.
                            session["history"] = list(messages[1:])
                            if not _persist_session(session):
                                self.q.put(("error", {
                                    "message": (
                                        f"The stream failed ({type(exc).__name__}: {exc}), "
                                        "and the interrupted conversation could not be saved. "
                                        "Automatic recovery was not started to avoid losing state."),
                                    "recoverable": False,
                                }))
                                failed = True
                                return
                            message = f"{type(exc).__name__}: {exc}"
                            if is_connection_error(exc) and not is_recoverable_stream_failure(exc):
                                message += (f"\n[Ollama server unreachable at "
                                            f"{ollama_base()} -- make sure "
                                            f"`ollama serve` is running in your "
                                            f"admin CMD window.]")
                            if loop_enabled and not emergency and is_recoverable_stream_failure(exc) and disconnect_retries < 1:
                                # Reuse existing output; no separate summary request.
                                thinking_log.mark("CONTEXT RESET", "stream recovery")
                                self._reset_context(session, messages, content_text + interrupted_note)
                                resets += 1
                                disconnect_retries += 1
                                continue
                            self.q.put(("error", {
                                "message": message,
                                "recoverable": is_recoverable_stream_failure(exc),
                            }))
                            failed = True
                        return
                finally:
                    thinking_log.mark("ROUND END", json.dumps({"completed": stream_completed, "context_interrupted": interrupted, "stopped": self.stop_event.is_set(), "stats": done_stats}))
                    live.detach()
                    if stream is not None:
                        stream.close()
                    self._response = None

                if self.stop_event.is_set():
                    self.q.put(("stopped", None))
                    return

                if not emergency:
                    correction = live.take()
                    if correction is not None:
                        apply_intervention(correction, full_content)
                        continue

                if interrupted:
                    partial = "".join(part for _, part in full_content)
                    messages.append({"role": "assistant", "content": partial + "\n[Interrupted; incomplete tool calls were not executed.]"})
                    session["history"] = list(messages[1:])
                    if not _persist_session(session):
                        raise RuntimeError("Could not save interrupted context.")
                    emergency = True
                    messages.append({"role": "user", "content": EMERGENCY_NOTICE})
                    self.q.put(("tool", "[CONTEXT WARNING] Generation interrupted at estimated 1K remaining."))
                    continue
                tool_calls = _materialize_tool_calls(streamed_tool_calls)
                content_text = "".join(
                    part for kind, part in full_content if kind == "content")

                if emergency:
                    if not content_text.strip() or tool_calls:
                        raise RuntimeError("Emergency handoff missing or invalid; old history retained.")
                    messages.append({"role": "assistant", "content": content_text})
                    thinking_log.mark("CONTEXT RESET", "emergency handoff")
                    self._reset_context(session, messages, content_text)
                    emergency = False
                    resets += 1
                    continue
                call_errors = [_prepare_tool_call(call) for call in tool_calls]
                if any(c.get("function", {}).get("name") == "reset_context" for c in tool_calls):
                    if len(tool_calls) == 1 and not call_errors[0]:
                        args = tool_calls[0]["function"].get("arguments", {})
                        handoff = args.get("handoff", "") if isinstance(args, dict) else ""
                        if isinstance(handoff, str) and handoff.strip():
                            messages.append({"role": "assistant", "content": content_text + "\n[Requested context reset]\n" + handoff})
                            thinking_log.mark("CONTEXT RESET", "model requested")
                            self._reset_context(session, messages, handoff)
                            resets += 1
                            continue
                if not tool_calls:
                    correction = live.take(final=True)
                    if correction is not None:
                        apply_intervention(correction, full_content)
                        continue
                    # Final answer for this turn.
                    full_answer = content_text.strip()
                    messages.append({"role": "assistant",
                                     "content": content_text})
                    session["history"] = list(messages[1:])
                    if not _persist_session(session):
                        self.q.put(("error", {
                            "message": "The answer was generated, but its conversation transcript could not be saved. Check disk permissions/free space before continuing.",
                            "recoverable": False,
                        }))
                        failed = True
                        return
                    stats = done_stats
                    break

                # Preserve the complete assistant tool-call turn even when the
                # model also emitted visible prose/thinking in the same response.
                # Tool results without their originating assistant call corrupt
                # the transcript and can make subsequent reasoning inconsistent.
                messages.append({"role": "assistant",
                                 "content": content_text,
                                 "tool_calls": tool_calls})
                for call, argument_error in zip(tool_calls, call_errors):
                    function = call["function"]
                    name = function["name"]
                    arguments = function["arguments"]
                    if self.stop_event.is_set():
                        result = "CANCELLED: Tool was not executed."
                    elif argument_error:
                        result = argument_error
                    elif name == "reset_context":
                        result = "Call reset_context alone with a nonempty handoff."
                    else:
                        result = _execute_tool(name, arguments, root, cancel_event=self.stop_event)
                        if successful_tool(name, result):
                            self.q.put(("achievement_tool", None))
                        notice = progress.observe(name, arguments, result)
                        if notice:
                            self.q.put(("tool", "[TOOL GUIDANCE] " + notice))
                            result = with_tool_guidance(name, result, notice)

                    first_line = result[:220].partition("\n")[0]
                    thinking_log.mark("TOOL", f"{name}: {first_line}")
                    self.q.put(("tool", f"[FILE TOOL] {name}: "
                                        f"{first_line[:220]}"))
                    messages.append({"role": "tool", "tool_name": name,
                                     "content": result})
                # Persist after each tool round so interrupted work resumes.
                session["history"] = list(messages[1:])
                if not _persist_session(session):
                    self.q.put(("error", {
                        "message": "Tool results were produced, but the conversation transcript could not be saved. Stop here to avoid losing recovery state.",
                        "recoverable": False,
                    }))
                    failed = True
                    return

        except Exception as exc:
            self.q.put(("error", {
                "message": f"Unexpected worker failure: {type(exc).__name__}: {exc}",
                "recoverable": is_recoverable_stream_failure(exc),
            }))
            failed = True
        finally:
            self._response = None
            thinking_log.close()

        split = gpu_cpu_split(self.cfg["model"])
        stats["split"] = split

        if failed:
            return
        if self.stop_event.is_set():
            # Keep whatever was already persisted; the turn is resumable.
            self.q.put(("stopped", None))
            return
        self.q.put(("done", (prompt, full_answer, stats)))

    def poll_queue(self):
        pending = None
        try:
            while True:
                kind, value = pending if pending is not None else self.q.get_nowait()
                pending = None
                if kind == "chunk":
                    text, tag = value
                    # Coalesce contiguous stream fragments into one Text insertion.
                    # Stop at any different tag/event, preserving exact order.
                    pieces = [text]
                    while True:
                        try:
                            event = self.q.get_nowait()
                        except queue.Empty:
                            break
                        if event[0] != "chunk" or event[1][1] != tag:
                            pending = event
                            break
                        pieces.append(event[1][0])
                    text = "".join(pieces)
                    if tag == "thinking":
                        if not self._in_thinking:
                            self.log("» Thinking\n", "think_header")
                            self._in_thinking = True
                        self.log(text, "thinking")
                    else:
                        if self._in_thinking:
                            self.log("\n" + "─" * 42 + "\n", "sep")
                            self._in_thinking = False
                        self.log(text, tag)
                elif kind == "tool":
                    # One line per executed file tool, so the user can watch
                    # the model work inside the project folder.
                    if self._in_thinking:
                        self.log("\n" + "─" * 42 + "\n", "sep")
                        self._in_thinking = False
                    self.log(value + "\n", "tool")
                elif kind == "intervention":
                    if self._in_thinking:
                        self.log("\n" + "─" * 42 + "\n", "sep")
                        self._in_thinking = False
                    self.log(f"\n[Live intervention] You: {value}\n\n", "user")
                    self.interrupt_entry.configure(state="normal")
                    self.interrupt_entry.delete(0, "end")
                    self.interrupt_btn.configure(state="normal", text="Interrupt & resume")
                    if not self.stop_event.is_set():
                        self.set_status("Resuming with intervention...")
                elif kind == "achievement":
                    self._achievement(value)
                elif kind == "achievement_tool":
                    self._show_achievement(self._vault.tool())
                elif kind == "context":
                    self._set_context_usage(value[0], value[1])
                elif kind == "done":
                    prompt, response, stats = value
                    stats_line = format_stats_line(stats)
                    if stats_line:
                        self.log(f"\n[{stats_line}]\n", "sys")
                    else:
                        self.log("\n\n", "ai")
                    self.set_busy(False)
                    self.set_status("Ready.")
                    self.maybe_ask_rating(prompt, response)
                    self._achievement("answer")
                elif kind == "stopped":
                    self.log("\n[stopped]\n\n", "sys")
                    self.set_busy(False)
                    self.set_status(
                        "Stopped by user; partial answer not saved to history."
                    )
                elif kind == "error":
                    if isinstance(value, dict):
                        error_text = value.get("message", "Unknown stream error")
                        recoverable = bool(value.get("recoverable"))
                    else:
                        error_text = str(value)
                        recoverable = False
                    self.log(f"\n[ERROR] {error_text}\n\n", "sys")
                    self.set_busy(False)
                    self.set_status("Error - see chat window; saved history remains available.")
                elif kind == "worker_exit":
                    self._worker_active = False
                    if self._bookmark_pending:
                        self._start_bookmark_revert()
                    elif self.busy and self.stop_event.is_set():
                        self.set_busy(False)
                        self.set_status("Stopped.")
                elif kind == "bookmark_unloaded":
                    self.context_used = 0
                    self.context_bar.set_value(0)
                    self.context_label.configure(text="Context: runner unloaded (verified)")
                    self.set_status("Runner unloaded. Restoring bookmarked context...")
                elif kind == "bookmark_done":
                    self._finish_bookmark_revert(*value)
                elif kind == "bookmark_error":
                    error, cleared = value
                    self._bookmark_reverting = False
                    self.bookmark_button.locked = False
                    self.bookmark_label.configure(text="Bookmarked")
                    self.log(f"\n[BOOKMARK ERROR] {error}\n", "sys")
                    self.set_busy(False)
                    self.set_status("Revert failed; bookmark retained. Open cover to retry.")
                elif kind == "server_ok":
                    # Startup probe: server is up. Only surface it if we are
                    # idle so it does not clobber a live status message.
                    if not self.busy:
                        self.set_status(f"Ollama connected: {value}")
                elif kind == "server_down":
                    self.log(
                        f"\n[OLLAMA] {value}\n\n", "sys")
                    if not self.busy:
                        self.set_status("Ollama offline - see chat window.")
                elif kind == "sim_done":
                    if value.startswith("SIM review saved"): self._achievement("sim")
                    self._sim_reviews = max(0, self._sim_reviews - 1)
                    if not self.busy:
                        self.set_status(value)
                elif kind == "settings_probe":
                    seq, text, color = value
                    if seq == self._settings_probe_seq:
                        self.settings_server_status._skin_fg = "tool" if color == "#2e6b34" else "danger_fg"
                        self.settings_server_status.configure(
                            text="Status: connected" if color == "#2e6b34" else "Status: offline — run ollama serve", foreground=self._arcade_palette()["tool" if color == "#2e6b34" else "danger_fg"])
                        if color != "#2e6b34":
                            print("[SETTINGS]", text)
        except queue.Empty:
            pass
        active = (getattr(self, "busy", False) or getattr(self, "_worker_active", False)
                  or getattr(self, "_sim_reviews", 0))
        self.root.after(60 if active else 200, self.poll_queue)

    # ----------------------------------------------------------------- SIM --
    def _sim_status_text(self):
        entries = load_sim_entries()
        if not entries:
            return "No SIM learning entries yet."
        ratings = []
        for entry in entries:
            try:
                rating = int(entry.get("rating", 0))
            except (TypeError, ValueError):
                continue
            if 1 <= rating <= 4:
                ratings.append(rating)
        if not ratings:
            return "No valid SIM ratings yet."
        avg = sum(ratings) / len(ratings)
        counts = ", ".join(
            f"{s}: {ratings.count(s)}" for s in range(1, 5))
        return (f"Rated generations: {len(entries)}\n"
                f"Average rating: {avg:.2f}/4\n{counts}")

    def maybe_ask_rating(self, prompt, response):
        if self._bookmark is not None or not self.cfg.get("sim_enabled", True):
            return
        self.pending_rating = (prompt, response)
        self.rating_var.set("")
        self._rating_note_reset()
        self.rating_bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 4))

    def _rating_note_reset(self):
        self.rating_note.delete(0, "end")
        self.rating_note.insert(0, "Optional note: what worked or failed?")

    def save_rating(self):
        if self._bookmark is not None:
            return
        value = self.rating_var.get()
        prompt, response = self.pending_rating or ("", "")
        self.pending_rating = None
        raw_note = self.rating_note.get().strip()
        note = "" if raw_note.startswith("Optional note:") else raw_note
        self.rating_bar.grid_remove()
        if not value:
            return
        self._sim_reviews += 1
        threading.Thread(
            target=self._run_retro_thread,
            args=(prompt, response, int(value), note),
            daemon=True).start()

    def skip_rating(self):
        self.pending_rating = None
        self.rating_bar.grid_remove()
        self.entry.focus_set()

    def _run_retro_thread(self, prompt, response, rating, user_note):
        try:
            run_sim_retrospective(prompt, response, rating, user_note, self.cfg)
            self.q.put(("sim_done", f"SIM review saved (rating {rating}/4)."))
        except Exception as exc:
            self.q.put(("sim_done",
                        f"SIM review failed: {exc} (rating kept in diary)."))

    def refresh_sim_page(self):
        entries = load_sim_entries()
        self.sim_status_text.configure(state="normal")
        self.sim_status_text.delete("1.0", "end")
        self.sim_status_text.insert("1.0", self._sim_status_text())
        self.sim_status_text.insert(
            "end", f"\nEnabled: {bool(self.cfg.get('sim_enabled', True))}")
        self.sim_status_text.configure(state="disabled")

        self.sim_recent.configure(state="normal")
        self.sim_recent.delete("1.0", "end")
        if not entries:
            self.sim_recent.insert("end", "No diary entries yet.")
        for entry in entries[-10:][::-1]:
            self.sim_recent.insert(
                "end",
                f"[{entry.get('created_at', 'unknown')}] "
                f"RATING {entry.get('rating', '?')}/4\n",
                "head")
            self.sim_recent.insert("end", entry.get("outcome", "") + "\n",
                                   "body")
            for lesson in entry.get("lessons", [])[:3]:
                self.sim_recent.insert("end", f"  - {lesson}\n", "body")
            self.sim_recent.insert("end", "\n", "body")
        self.sim_recent.configure(state="disabled")

    def toggle_sim_enabled(self):
        self.cfg["sim_enabled"] = not bool(
            self.cfg.get("sim_enabled", True))
        save_cfg(self.cfg)
        self.refresh_sim_page()

    def open_sim(self):
        if self.busy:
            self.set_status("Wait for the current response to finish.")
            return
        self.refresh_sim_page()
        self.show_page("sim")

    # ------------------------------------------------------------ settings --
    def open_settings(self):
        if self._bookmark is not None:
            self.set_status("Release the bookmark before changing model or server settings.")
            return
        if self.busy:
            self.set_status("Wait for the current response to finish.")
            return
        # Re-populate fields so the page always reflects the saved config.
        for key, entry in self.settings_fields.items():
            entry.delete(0, "end")
            entry.insert(0, str(self.cfg.get(key, "")))
        self.settings_sp.delete("1.0", "end")
        self.settings_sp.insert("1.0", str(self.cfg.get("system_prompt", "")))
        self.settings_sim_var.set(bool(self.cfg.get("sim_enabled", True)))
        self.settings_thinking_var.set(bool(
            self.cfg.get("show_thinking", True)))
        self.settings_error.configure(text="")
        # Show a live reachability hint for the configured server. The probe
        # runs in a background thread so opening the page never blocks, even
        # when the server is down and the connection attempt times out.
        self._settings_probe_seq += 1
        seq = self._settings_probe_seq
        self.settings_server_status._skin_fg = "muted"
        self.settings_server_status.configure(
            text="Status: checking…", foreground=self._arcade_palette()["muted"])
        threading.Thread(
            target=self._settings_probe_worker, args=(seq,), daemon=True).start()
        self.show_page("settings")

    def _settings_probe_worker(self, seq):
        status = server_status(timeout=2)
        if status["reachable"]:
            text, color = (f"Status: connected to {status['detail']}",
                           "#2e6b34")
        else:
            text, color = f"Status: {status['detail']}", "#a00000"
        # UI updates are applied by the main-thread queue and stale probes are
        # discarded there, avoiding Tk calls from this worker thread.
        self.q.put(("settings_probe", (seq, text, color)))

    def save_settings(self):
        try:
            new_cfg = dict(self.cfg)
            new_cfg["model"] = \
                self.settings_fields["model"].get().strip() \
                or DEFAULTS["model"]
            host_value = self.settings_fields["ollama_host"].get().strip()
            new_cfg["ollama_host"] = host_value or DEFAULTS["ollama_host"]
            new_cfg["num_ctx"] = int(self.settings_fields["num_ctx"].get())
            new_cfg["temperature"] = \
                float(self.settings_fields["temperature"].get())
            new_cfg["top_p"] = float(self.settings_fields["top_p"].get())
            new_cfg["repeat_penalty"] = \
                float(self.settings_fields["repeat_penalty"].get())
            new_cfg["num_predict"] = int(
                self.settings_fields["num_predict"].get())
            new_cfg["system_prompt"] = \
                self.settings_sp.get("1.0", "end").strip()
            new_cfg["sim_enabled"] = bool(self.settings_sim_var.get())
            new_cfg["show_thinking"] = bool(self.settings_thinking_var.get())
            new_cfg["sim_retrospective_tokens"] = max(
                1, int(
                    self.settings_fields["sim_retrospective_tokens"].get()))
            new_cfg["sim_max_injected_lessons"] = max(
                1, int(
                    self.settings_fields["sim_max_injected_lessons"].get()))
            new_cfg["sim_max_injected_chars"] = max(
                200, int(
                    self.settings_fields["sim_max_injected_chars"].get()))
        except ValueError:
            self.settings_error.configure(
                text="Invalid value: numeric fields must contain valid "
                     "numbers (e.g. 0.55, 16384).")
            return
        self.cfg = new_cfg
        save_cfg(self.cfg)
        # Apply the (possibly new) server address to the live client so it
        # takes effect immediately without a restart.
        host = None if os.environ.get("OLLAMA_HOST") else new_cfg.get("ollama_host")
        configure_ollama_host(host)
        self.model_label.configure(text=self.cfg["model"])
        self.back_to_chat()


def main():
    root = tk.Tk()
    ChatApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
