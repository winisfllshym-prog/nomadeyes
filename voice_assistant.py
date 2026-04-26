from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from typing import Any

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import requests
except ImportError:
    requests = None

try:
    import speech_recognition as sr
except ImportError:
    sr = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None


BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
ASSETS_DIR = BASE_DIR / "assets"
VIDEOS_DIR = ASSETS_DIR / "videos"
LOG_PATH = BASE_DIR / "voice_assistant.log"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS = tuple(
    dict.fromkeys((os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini"), "openai/gpt-4.1-mini"))
)

VIDEO_ALIASES = {
    "burabay": ("бура", "бураба", "бурабай", "торабай"),
    "charyn": ("шарын", "шатқалы", "шары", "шара", "қарын", "шар"),
    "balkhash": ("балқаш", "алқаш", "қаш"),
}

VIDEO_FILES = {
    "burabay": "Burabay.mp4",
    "charyn": "Charyn Canyon.mp4",
    "balkhash": "balkhash.mp4",
}

GUIDE_PREFIXES = ("гид", "guide")
STOP_WORDS = {"stop", "exit", "quit", "тоқта", "шығу"}

LANGUAGE_OPTIONS = {
    "Қазақ": ("kk-KZ", "Қазақ"),
    "Русский": ("ru-RU", "Русский"),
    "English": ("en-US", "English"),
}

PALETTE = {
    "root": "#18120f",
    "left": "#2b1d17",
    "right": "#241914",
    "outer": "#8e5f3b",
    "inner": "#3a2921",
    "muted": "#6b5b4f",
    "text": "#f5ede3",
    "soft": "#d0b9a2",
    "subtle": "#b59c86",
    "accent": "#c28752",
    "accent_soft": "#e0b27a",
    "status": "#71492b",
    "preview": "#15100d",
}


def configure_output() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("utf-8", errors="replace").decode("utf-8", errors="replace"))


def log_message(message: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as log_file:
        log_file.write(f"[{timestamp}] {message}\n")


def install_exception_logging() -> None:
    def handle_exception(exc_type, exc_value, exc_traceback) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        log_message(text.rstrip())
        sys.__excepthook__(exc_type, exc_value, exc_traceback)

    sys.excepthook = handle_exception


def load_env(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def configure_tk_paths() -> None:
    if sys.platform.startswith("win"):
        return

    base = Path(sys.base_prefix)
    tcl_root = base / "tcl"
    tcl_library = tcl_root / "tcl8.6"
    tk_library = tcl_root / "tk8.6"
    dll_dir = base / "DLLs"

    if tcl_library.exists() and "TCL_LIBRARY" not in os.environ:
        os.environ["TCL_LIBRARY"] = str(tcl_library)
    if tk_library.exists() and "TK_LIBRARY" not in os.environ:
        os.environ["TK_LIBRARY"] = str(tk_library)
    path_parts = [str(base), str(dll_dir)]
    os.environ["PATH"] = os.pathsep.join(path_parts + [os.environ.get("PATH", "")])

    add_dll_directory = getattr(os, "add_dll_directory", None)
    if callable(add_dll_directory):
        for folder in (base, dll_dir):
            if folder.exists():
                try:
                    add_dll_directory(str(folder))
                except OSError:
                    pass


def relaunch_with_pythonw() -> None:
    return


def norm(text: str) -> str:
    return " ".join(text.strip().lower().split())


def load_video_map() -> dict[str, Path]:
    return {name: VIDEOS_DIR / filename for name, filename in VIDEO_FILES.items()}


def guide_place(command: str) -> str | None:
    text = norm(command)
    for prefix in GUIDE_PREFIXES:
        token = norm(prefix)
        if text.startswith(token):
            place = text[len(token):].strip(" ,.!?-")
            return place or None
    return None


def resolve_video_request(video_map: dict[str, Path], command: str) -> tuple[str, Path] | None:
    text = norm(command)
    for name, terms in VIDEO_ALIASES.items():
        if any(term in text for term in terms):
            path = video_map.get(name)
            if path:
                return name, path
    return None


def find_vlc() -> Path | None:
    configured = os.getenv("VLC_PATH")
    if configured:
        path = Path(configured)
        if path.exists():
            return path

    if sys.platform.startswith("win"):
        for root in (os.getenv("ProgramFiles"), os.getenv("ProgramFiles(x86)")):
            if root:
                candidate = Path(root) / "VideoLAN" / "VLC" / "vlc.exe"
                if candidate.exists():
                    return candidate

    found = shutil.which("vlc")
    return Path(found) if found else None


def open_video_in_vlc(video_path: Path) -> str | None:
    if not video_path.exists():
        return f"Video file was not found: {video_path.name}"

    vlc = find_vlc()
    if vlc is None:
        return "VLC was not found. Install VLC or set VLC_PATH."

    try:
        subprocess.Popen([str(vlc), "--fullscreen", str(video_path)])
        return None
    except Exception as exc:
        return f"Could not open VLC: {exc}"


def ai_response(command: str, system_prompt: str | None = None, user_prompt: str | None = None) -> str:
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        return "AI is not configured. Set OPENROUTER_API_KEY in .env."
    if requests is None:
        return "requests is not installed."

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://local.voice.assistant",
        "X-OpenRouter-Title": "Nomad Eyes",
    }
    system = system_prompt or (
        "Give a short factual answer in 2 or 3 sentences. "
        "Reply in the same language as the user's message."
    )
    prompt = user_prompt or command
    last_error = "Unknown API error."

    for model in OPENROUTER_MODELS:
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": 180,
        }
        for attempt in range(2):
            try:
                response = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=30)
            except requests.RequestException as exc:
                last_error = f"{model}: {exc}"
                break

            if response.ok:
                try:
                    data = response.json()
                except ValueError:
                    return f"{model}: invalid JSON response."

                choices = data.get("choices", [])
                for choice in choices if isinstance(choices, list) else []:
                    message = choice.get("message", {}) if isinstance(choice, dict) else {}
                    content = message.get("content")
                    if isinstance(content, str) and content.strip():
                        return content.strip()
                return f"{model}: empty response."

            body = response.text.strip()
            last_error = f"{model}: HTTP {response.status_code} {body[:320]}{'...' if len(body) > 320 else ''}"
            if 500 <= response.status_code < 600 and attempt == 0:
                time.sleep(1.0)
                continue
            break

    return f"AI request failed: {last_error}"


def answer_query(video_map: dict[str, Path], command: str) -> tuple[str, str | None, bool, Path | None]:
    video_match = resolve_video_request(video_map, command)
    if video_match:
        name, path = video_match
        responses = {
            "burabay": ("Бурабай видеосын ашып жатырмын.", "Video: Burabay"),
            "charyn": ("Шарын туралы видеоны ашып жатырмын.", "Video: Charyn"),
            "balkhash": ("Балқаш видеосын ашып жатырмын.", "Video: Balkhash"),
        }
        response, topic = responses.get(name, ("Видеоны ашып жатырмын.", f"Video: {name.title()}"))
        return response, topic, False, path

    place = guide_place(command)
    if place:
        system = (
            "Act as a local travel guide. "
            "Recommend the best places to visit within the place the user names. "
            "Reply in the same language as the user's request. "
            "Give 3 to 5 short bullet points and one short closing sentence."
        )
        prompt = f"Recommend the best places to visit within {place}. Include the most notable spots."
        return ai_response(command, system_prompt=system, user_prompt=prompt), f"Guide: {place}", True, None

    return ai_response(command), "AI answer", True, None


def create_speaker():
    if pyttsx3 is None:
        return None
    try:
        engine = pyttsx3.init()
        rate = engine.getProperty("rate")
        if isinstance(rate, int):
            engine.setProperty("rate", max(rate - 20, 120))
        return engine
    except Exception:
        return None


def speak(engine, text: str) -> None:
    safe_print(f"Assistant: {text}")
    if engine is not None:
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception:
            pass


def listen_once(recognizer, microphone, language_code: str) -> str | None:
    with microphone as source:
        audio = recognizer.listen(source, timeout=5, phrase_time_limit=6)
    try:
        text = recognizer.recognize_google(audio, language=language_code)
        safe_print(f"You said ({language_code}): {text}")
        return text
    except sr.UnknownValueError:
        safe_print("I could not understand the speech clearly.")
        return None
    except sr.RequestError as exc:
        safe_print(f"Speech recognition service is unavailable right now: {exc}")
        return None


class VoiceAssistantUI:
    def __init__(self, video_map: dict[str, Path]) -> None:
        log_message("VoiceAssistantUI.__init__ start")
        self.video_map = video_map
        self.stop_event = threading.Event()
        self.push_event = threading.Event()
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.fullscreen = True
        self.record_ready = False

        self.root = tk.Tk()
        log_message("tk.Tk created")
        self.root.title("Nomad Eyes")
        self.root.configure(bg=PALETTE["root"])
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<F11>", self.toggle_fullscreen)
        self.root.bind("<Configure>", self.update_layout)

        self.language_code, self.language_label = self.choose_language()
        log_message(f"language selected: {self.language_label} ({self.language_code})")

        try:
            if sys.platform.startswith("win"):
                self.root.state("zoomed")
            else:
                self.root.attributes("-fullscreen", True)
        except tk.TclError:
            w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{w}x{h}")

        self.status = tk.StringVar(value="Starting...")
        self.recognized = tk.StringVar(value="No command yet.")
        self.topic = tk.StringVar(value="No match yet.")

        self.build_ui()
        log_message("UI built")
        self.set_supported_commands()

        missing = [f"{topic} -> {path.name}" for topic, path in video_map.items() if not path.exists()]
        if missing:
            self.set_answer("Missing video files: " + ", ".join(missing))

        self.root.after(80, self.process_events)
        threading.Thread(target=self.worker, daemon=True).start()
        log_message("worker thread started")

    def choose_language(self) -> tuple[str, str]:
        log_message("choose_language start")
        selected = tk.StringVar(value="")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{sw}x{sh}+0+0")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=PALETTE["root"])

        box = tk.Frame(self.root, bg=PALETTE["root"], padx=40, pady=40)
        box.pack(fill="both", expand=True)

        panel = tk.Frame(box, bg=PALETTE["left"], padx=36, pady=36, highlightbackground=PALETTE["outer"], highlightthickness=2)
        panel.place(relx=0.5, rely=0.5, anchor="center", width=min(max(sw - 140, 600), 980), height=min(max(sh - 140, 420), 760))

        tk.Label(
            panel,
            text="NOMAD EYES",
            bg=PALETTE["status"],
            fg=PALETTE["accent_soft"],
            font=("Segoe UI", 13, "bold"),
            padx=14,
            pady=8,
        ).pack(anchor="w", pady=(0, 18))

        tk.Label(
            panel,
            text="Choose language",
            bg=PALETTE["left"],
            fg=PALETTE["text"],
            font=("Georgia", 28, "bold"),
        ).pack(anchor="w")

        tk.Label(
            panel,
            text="Select the language for speech recognition before starting.",
            bg=PALETTE["left"],
            fg=PALETTE["soft"],
            font=("Segoe UI", 13),
            wraplength=min(max(sw - 240, 500), 860),
            justify="left",
        ).pack(anchor="w", pady=(12, 28))

        def pick(label: str) -> None:
            selected.set(label)

        for label in ("Қазақ", "Русский", "English"):
            tk.Button(
                panel,
                text=label,
                command=lambda value=label: pick(value),
                bg=PALETTE["accent"],
                fg=PALETTE["root"],
                activebackground=PALETTE["accent_soft"],
                activeforeground=PALETTE["root"],
                font=("Segoe UI", 16, "bold"),
                relief="flat",
                bd=0,
                padx=28,
                pady=16,
                cursor="hand2",
            ).pack(fill="x", pady=8)

        self.root.update_idletasks()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

        self.root.wait_variable(selected)
        label = selected.get() or "Қазақ"
        code, shown = LANGUAGE_OPTIONS[label]

        for child in self.root.winfo_children():
            child.destroy()
        self.root.attributes("-topmost", False)
        self.root.resizable(True, True)

        log_message("choose_language window closed")
        return code, shown

    def pattern(self, parent: tk.Widget, width: int, height: int, bg: str, fg: str) -> tk.Canvas:
        canvas = tk.Canvas(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0)

        def redraw(event=None):
            canvas.delete("all")
            w = event.width if event else width
            cy, step, size = height // 2, 42, 10
            canvas.create_line(10, cy, w - 10, cy, fill=fg, width=1)
            for x in range(28, w - 20, step):
                canvas.create_polygon((x, cy - size, x + size, cy, x, cy + size, x - size, cy), outline=fg, fill="", width=1.6)
                canvas.create_line(x + size, cy, x + step - size, cy, fill=fg, width=1)

        canvas.bind("<Configure>", redraw)
        redraw()
        return canvas

    def card(self, parent: tk.Widget, title: str, subtitle: str, bg: str) -> tuple[tk.Frame, tk.Frame]:
        outer = tk.Frame(parent, bg=PALETTE["outer"], padx=1, pady=1)
        inner = tk.Frame(outer, bg=bg, padx=18, pady=16)
        inner.pack(fill="both", expand=True)

        header = tk.Frame(inner, bg=bg)
        header.pack(fill="x", pady=(0, 12))

        left = tk.Frame(header, bg=bg)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text=title, bg=bg, fg=PALETTE["accent_soft"], font=("Georgia", 18, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(left, text=subtitle, bg=bg, fg=PALETTE["subtle"], font=("Segoe UI", 10)).pack(anchor="w", pady=(2, 0))

        chip = tk.Canvas(header, width=66, height=28, bg=bg, highlightthickness=0, bd=0)
        chip.pack(side="right", padx=(10, 0))
        chip.create_rectangle(2, 8, 64, 20, fill=PALETTE["status"], outline="")
        for start in (10, 28, 46):
            chip.create_line(start, 14, start + 12, 14, fill=PALETTE["accent_soft"], width=2)

        self.pattern(inner, 300, 28, bg, PALETTE["muted"]).pack(fill="x", pady=(0, 10))
        body = tk.Frame(inner, bg=bg)
        body.pack(fill="both", expand=True)
        return outer, body

    def build_ui(self) -> None:
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(0, weight=1)

        host = tk.Frame(self.root, bg=PALETTE["root"])
        host.grid(row=0, column=0, sticky="nsew")
        host.grid_columnconfigure(0, weight=1)
        host.grid_rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(host, bg=PALETTE["root"], highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = tk.Scrollbar(host, orient="vertical", command=self.canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.container = tk.Frame(self.canvas, bg=PALETTE["root"])
        self.window = self.canvas.create_window((0, 0), window=self.container, anchor="nw")
        self.container.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self.root.bind_all("<MouseWheel>", self.on_mousewheel, add=True)
        self.root.bind_all("<Button-4>", self.on_mousewheel, add=True)
        self.root.bind_all("<Button-5>", self.on_mousewheel, add=True)

        self.shell = tk.Frame(self.container, bg=PALETTE["root"], padx=16, pady=16)
        self.shell.grid(row=0, column=0, sticky="nsew")
        self.shell.grid_columnconfigure(0, weight=7)
        self.shell.grid_columnconfigure(1, weight=4)
        self.shell.grid_rowconfigure(1, weight=1)

        hero = tk.Frame(self.shell, bg=PALETTE["outer"], padx=1, pady=1)
        hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 18))
        self.hero_inner = tk.Frame(hero, bg=PALETTE["left"], padx=18, pady=16)
        self.hero_inner.pack(fill="both", expand=True)
        self.hero_inner.grid_columnconfigure(0, weight=5)
        self.hero_inner.grid_columnconfigure(1, weight=2)

        self.hero_left = tk.Frame(self.hero_inner, bg=PALETTE["left"])
        self.hero_left.grid(row=0, column=0, sticky="w")
        tk.Label(self.hero_left, text="NOMAD EYES", bg=PALETTE["status"], fg=PALETTE["accent_soft"], font=("Segoe UI", 11, "bold"), padx=12, pady=6).pack(anchor="w", pady=(0, 12))
        tk.Label(self.hero_left, text="Places Video Guide", bg=PALETTE["left"], fg=PALETTE["text"], font=("Georgia", 26, "bold")).pack(anchor="w")
        tk.Label(
            self.hero_left,
            text=f"Language: {self.language_label}. Click Record and say a place name. Matching videos open in VLC. Guide mode is still available.",
            bg=PALETTE["left"],
            fg=PALETTE["soft"],
            font=("Segoe UI", 12),
            wraplength=640,
            justify="left",
            pady=12,
        ).pack(anchor="w")

        self.hero_right = tk.Frame(self.hero_inner, bg=PALETTE["left"])
        self.hero_right.grid(row=0, column=1, sticky="e")
        self.pattern(self.hero_right, 220, 50, PALETTE["left"], PALETTE["accent"]).pack(anchor="e")
        tk.Label(self.hero_right, text="Voice commands, VLC playback, AI guide", bg=PALETTE["left"], fg=PALETTE["subtle"], font=("Segoe UI", 10), wraplength=220, justify="right", pady=12).pack(anchor="e")

        self.left_panel = tk.Frame(self.shell, bg=PALETTE["left"], padx=18, pady=18)
        self.left_panel.grid(row=1, column=0, sticky="nsew", padx=(0, 12))

        self.right_panel = tk.Frame(self.shell, bg=PALETTE["right"], padx=16, pady=18)
        self.right_panel.grid(row=1, column=1, sticky="nsew", padx=(12, 0))
        self.right_panel.grid_columnconfigure(0, weight=1)
        self.right_panel.grid_rowconfigure(1, weight=1)

        self.status_label = tk.Label(
            self.left_panel,
            textvariable=self.status,
            bg=PALETTE["status"],
            fg=PALETTE["text"],
            font=("Segoe UI", 15, "bold"),
            justify="left",
            anchor="w",
            padx=20,
            pady=16,
            wraplength=380,
        )
        self.status_label.pack(fill="x", pady=(0, 20))

        self.record_button = tk.Button(
            self.left_panel,
            text="Record",
            command=self.on_record_click,
            bg=PALETTE["accent"],
            fg=PALETTE["root"],
            activebackground=PALETTE["accent_soft"],
            activeforeground=PALETTE["root"],
            font=("Segoe UI", 14, "bold"),
            relief="flat",
            bd=0,
            padx=20,
            pady=14,
            cursor="hand2",
        )
        self.record_button.pack(fill="x", pady=(0, 20))
        self.pattern(self.left_panel, 380, 40, PALETTE["left"], PALETTE["accent"]).pack(fill="x", pady=(0, 18))

        self.info_card(self.left_panel, "Recognized Text", self.recognized)
        self.info_card(self.left_panel, "Matched Topic", self.topic)
        self.answer_card(self.left_panel)

        tk.Label(
            self.left_panel,
            text="Click Record to listen. F11 switches fullscreen. Place names open videos in VLC. Guide requests use AI.",
            bg=PALETTE["left"],
            fg=PALETTE["subtle"],
            font=("Segoe UI", 11),
            wraplength=390,
            justify="left",
            pady=18,
        ).pack(anchor="w", side="bottom")

        topics_frame, topics_body = self.card(self.right_panel, "Commands", "Voice triggers for VLC playback", PALETTE["inner"])
        topics_frame.grid(row=0, column=0, sticky="ew", pady=(0, 18))
        self.topics_label = tk.Label(topics_body, bg=PALETTE["inner"], fg=PALETTE["soft"], font=("Segoe UI", 13), justify="left", anchor="nw", padx=4, pady=4)
        self.topics_label.pack(fill="x")

        preview_frame, preview_body = self.card(self.right_panel, "Video", "Matched videos open in VLC", PALETTE["preview"])
        preview_frame.grid(row=1, column=0, sticky="nsew")
        preview_body.grid_columnconfigure(0, weight=1)
        preview_body.grid_rowconfigure(1, weight=1)
        self.pattern(preview_body, 300, 42, PALETTE["preview"], PALETTE["accent"]).grid(row=0, column=0, sticky="ew", pady=(4, 10))

        frame = tk.Frame(preview_body, bg=PALETTE["preview"], highlightbackground=PALETTE["accent"], highlightthickness=2, padx=18, pady=18)
        frame.grid(row=1, column=0, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)

        self.preview_label = tk.Label(
            frame,
            text="No video selected.",
            bg=PALETTE["preview"],
            fg=PALETTE["subtle"],
            font=("Georgia", 18, "bold"),
            justify="center",
        )
        self.preview_label.grid(row=0, column=0, sticky="nsew")
        self.pattern(preview_body, 300, 42, PALETTE["preview"], PALETTE["accent"]).grid(row=2, column=0, sticky="ew", pady=(10, 0))

    def info_card(self, parent: tk.Widget, title: str, variable: tk.StringVar) -> None:
        frame, body = self.card(parent, title, "", PALETTE["inner"])
        frame.pack(fill="x", pady=(0, 18))
        tk.Label(body, textvariable=variable, bg=PALETTE["inner"], fg=PALETTE["text"], font=("Segoe UI", 14), justify="left", anchor="nw", wraplength=340, padx=6, pady=6, height=4).pack(fill="x")

    def answer_card(self, parent: tk.Widget) -> None:
        frame, body = self.card(parent, "Answer", "", PALETTE["inner"])
        frame.pack(fill="x", pady=(0, 18))

        box = tk.Frame(body, bg=PALETTE["inner"])
        box.pack(fill="x")
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(0, weight=1)

        self.answer_text = tk.Text(
            box,
            bg=PALETTE["inner"],
            fg=PALETTE["text"],
            font=("Segoe UI", 14),
            wrap="word",
            height=8,
            relief="flat",
            borderwidth=0,
            padx=16,
            pady=14,
            insertbackground=PALETTE["text"],
        )
        self.answer_text.grid(row=0, column=0, sticky="nsew")

        scrollbar = tk.Scrollbar(box, orient="vertical", command=self.answer_text.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.answer_text.configure(yscrollcommand=scrollbar.set, state="disabled")
        self.set_answer("Ready.")

    def set_answer(self, text: str) -> None:
        self.answer_text.configure(state="normal")
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert("1.0", text)
        self.answer_text.configure(state="disabled")

    def set_supported_commands(self) -> None:
        if self.language_code == "en-US":
            self.topics_label.config(text="")
            return

        self.topics_label.config(
            text="\n".join(
                (
                    "1. бурабай -> Burabay.mp4",
                    "2. шарын / шатқалы -> Charyn Canyon.mp4",
                    "3. балқаш -> balkhash.mp4",
                    "4. гид <орын> -> AI guide",
                )
            )
        )

    def on_mousewheel(self, event) -> None:
        if event.widget == self.answer_text:
            return
        step = -int(event.delta / 120) if getattr(event, "delta", 0) else (-1 if getattr(event, "num", None) == 4 else 1)
        self.canvas.yview_scroll(step, "units")

    def set_record_button(self, ready: bool, label: str | None = None) -> None:
        self.record_ready = ready
        self.record_button.config(
            state=("normal" if ready else "disabled"),
            text=(label or ("Record" if ready else "Recording...")),
            bg=(PALETTE["accent"] if ready else PALETTE["muted"]),
            fg=(PALETTE["root"] if ready else PALETTE["soft"]),
            cursor=("hand2" if ready else "arrow"),
        )

    def on_record_click(self) -> None:
        if self.record_ready:
            self.push_event.set()

    def wait_for_push(self) -> bool:
        self.push_event.clear()
        while not self.stop_event.is_set():
            if self.push_event.wait(0.1):
                self.push_event.clear()
                return True
        return False

    def toggle_fullscreen(self, _event=None) -> str:
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            try:
                if sys.platform.startswith("win"):
                    self.root.state("zoomed")
                else:
                    self.root.attributes("-fullscreen", True)
            except tk.TclError:
                self.root.attributes("-fullscreen", True)
            self.status.set("Fullscreen enabled.")
        else:
            try:
                self.root.attributes("-fullscreen", False)
            except tk.TclError:
                pass
            self.root.state("normal")
            w, h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            self.root.geometry(f"{max(int(w * 0.88), 1100)}x{max(int(h * 0.84), 760)}+40+40")
            self.status.set("Windowed mode enabled.")
        return "break"

    def update_layout(self, event=None) -> None:
        if event is not None and event.widget is not self.root:
            return

        compact = self.root.winfo_width() < 1500
        if compact:
            self.shell.grid_columnconfigure(0, weight=1)
            self.shell.grid_columnconfigure(1, weight=0)
            self.left_panel.grid_configure(row=1, column=0, padx=(0, 0), pady=(0, 14))
            self.right_panel.grid_configure(row=2, column=0, padx=(0, 0))
            self.hero_inner.grid_columnconfigure(0, weight=1)
            self.hero_inner.grid_columnconfigure(1, weight=0)
            self.hero_left.grid_configure(row=0, column=0, sticky="w")
            self.hero_right.grid_configure(row=1, column=0, sticky="w", pady=(12, 0))
        else:
            self.shell.grid_columnconfigure(0, weight=7)
            self.shell.grid_columnconfigure(1, weight=4)
            self.left_panel.grid_configure(row=1, column=0, padx=(0, 12), pady=(0, 0))
            self.right_panel.grid_configure(row=1, column=1, padx=(12, 0))
            self.hero_inner.grid_columnconfigure(0, weight=5)
            self.hero_inner.grid_columnconfigure(1, weight=2)
            self.hero_left.grid_configure(row=0, column=0, sticky="w")
            self.hero_right.grid_configure(row=0, column=1, sticky="e", pady=(0, 0))

    def push(self, kind: str, value: Any) -> None:
        self.events.put((kind, value))

    def process_events(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break

            if kind == "status":
                self.status.set(value)
            elif kind == "recognized":
                self.recognized.set(value)
            elif kind == "topic":
                self.topic.set(value)
            elif kind == "answer":
                self.set_answer(value)
            elif kind == "preview":
                self.preview_label.config(text=value)
            elif kind == "record_state":
                ready, label = value
                self.set_record_button(ready, label)

        if not self.stop_event.is_set():
            self.root.after(80, self.process_events)

    def worker(self) -> None:
        speaker = create_speaker()
        if sr is None:
            self.push("status", "SpeechRecognition is not installed.")
            self.push("answer", "Install SpeechRecognition to use the microphone.")
            return

        try:
            recognizer = sr.Recognizer()
            microphone = sr.Microphone()
        except Exception as exc:
            self.push("status", "Microphone is not available.")
            self.push("answer", str(exc))
            return

        self.push("status", "Calibrating microphone. Please keep the room quiet.")
        self.push("record_state", (False, "Preparing..."))
        with microphone as source:
            recognizer.adjust_for_ambient_noise(source, duration=2.0)

        self.push("status", "Ready.")
        self.push("record_state", (True, "Record"))
        speak(speaker, "Ready.")

        while not self.stop_event.is_set():
            self.push("status", "Waiting for a command.")
            self.push("record_state", (True, "Record"))
            if not self.wait_for_push():
                break

            self.push("status", "Listening...")
            self.push("record_state", (False, "Listening..."))
            try:
                command = listen_once(recognizer, microphone, self.language_code)
            except sr.WaitTimeoutError:
                self.push("status", "No speech detected. Try again.")
                self.push("record_state", (True, "Record"))
                continue
            except Exception as exc:
                self.push("status", "Speech recognition failed.")
                self.push("answer", str(exc))
                self.push("record_state", (True, "Record"))
                continue

            if not command:
                self.push("recognized", "Speech was not understood.")
                self.push("topic", "No match")
                self.push("answer", "Try again with a shorter, clearer command.")
                self.push("preview", "No video selected.")
                self.push("status", "Try again.")
                self.push("record_state", (True, "Record"))
                continue

            self.push("recognized", command)
            if norm(command) in STOP_WORDS:
                self.push("status", "Stopping.")
                self.push("answer", "Assistant stopped.")
                self.push("topic", "Stopped")
                self.push("preview", "No video selected.")
                self.push("record_state", (False, "Stopped"))
                speak(speaker, "Stopping.")
                self.stop_event.set()
                break

            video_match = resolve_video_request(self.video_map, command)
            guide_topic = guide_place(command)
            if video_match:
                status = f"Video match: {video_match[0]}"
            elif guide_topic:
                status = f"Guide mode: {guide_topic}"
            else:
                status = "No video match. Asking AI."
            self.push("status", status)

            response, topic, used_ai, video_path = answer_query(self.video_map, command)
            if video_path is not None:
                video_error = open_video_in_vlc(video_path)
                if video_error:
                    response = video_error
                    topic = "Video error"

            self.push("answer", response)
            self.push("topic", topic or ("AI answer" if used_ai else "No match"))

            if video_path is not None and topic != "Video error":
                self.push("preview", f"{video_path.stem}\nOpening in VLC.")
            else:
                self.push("preview", "No video selected.")

            self.push("status", "Speaking.")
            self.push("record_state", (False, "Speaking..."))
            speak(speaker, response)

    def close(self) -> None:
        self.stop_event.set()
        self.push_event.set()
        self.root.unbind_all("<MouseWheel>")
        self.root.unbind_all("<Button-4>")
        self.root.unbind_all("<Button-5>")
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def get_font(size: int, bold: bool = False):
    if ImageFont is None:
        return None
    candidates = []
    if sys.platform.startswith("win"):
        win_fonts = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"
        candidates.extend(
            [
                win_fonts / ("segoeuib.ttf" if bold else "segoeui.ttf"),
                win_fonts / ("arialbd.ttf" if bold else "arial.ttf"),
            ]
        )
    for candidate in candidates:
        if candidate.exists():
            try:
                return ImageFont.truetype(str(candidate), size)
            except Exception:
                pass
    return ImageFont.load_default() if ImageFont is not None else None


def wrap_text(text: str, width: int) -> list[str]:
    words = text.replace("\n", " \n ").split()
    lines: list[str] = []
    current = ""
    for word in words:
        if word == "\n":
            if current:
                lines.append(current)
                current = ""
            lines.append("")
            continue
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


class CvAssistantUI:
    def __init__(self, video_map: dict[str, Path]) -> None:
        if cv2 is None or np is None or Image is None or ImageDraw is None:
            raise RuntimeError("OpenCV/Pillow UI fallback is not available.")

        self.video_map = video_map
        self.stop_event = threading.Event()
        self.push_event = threading.Event()
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.record_ready = False
        self.window_name = "Nomad Eyes"
        self.status = "Starting..."
        self.recognized = "No command yet."
        self.topic = "No match yet."
        self.answer = "Ready."
        self.preview = "No video selected."
        self.record_label = "Record"
        self.button_rect = (40, 160, 360, 220)
        self.language_code, self.language_label = self.choose_language()

        missing = [f"{topic} -> {path.name}" for topic, path in video_map.items() if not path.exists()]
        if missing:
            self.answer = "Missing video files: " + ", ".join(missing)

        threading.Thread(target=self.worker, daemon=True).start()

    def choose_language(self) -> tuple[str, str]:
        window = "Choose language"
        selected = {"code": "kk-KZ", "label": "Қазақ"}
        buttons = {
            "Қазақ": (590, 300, 1330, 390),
            "Русский": (590, 425, 1330, 515),
            "English": (590, 550, 1330, 640),
        }

        def on_click(event, x, y, _flags, _param):
            if event != cv2.EVENT_LBUTTONDOWN:
                return
            for label, (x1, y1, x2, y2) in buttons.items():
                if x1 <= x <= x2 and y1 <= y <= y2:
                    selected["code"], selected["label"] = LANGUAGE_OPTIONS[label]
                    return

        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        cv2.setWindowProperty(window, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
        try:
            cv2.setWindowProperty(window, cv2.WND_PROP_TOPMOST, 1)
        except Exception:
            pass
        cv2.setMouseCallback(window, on_click)

        while cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) >= 1:
            img = np.zeros((900, 1600, 3), dtype=np.uint8)
            img[:] = (15, 18, 24)
            self.draw_panel(img, (220, 120, 1380, 780), (23, 29, 43), (59, 95, 142))
            self.draw_text(img, "NOMAD EYES", (290, 175), 20, (224, 178, 122), True)
            self.draw_text(img, "Choose language", (290, 250), 42, (245, 237, 227), True)
            self.draw_multiline(
                img,
                "Select the language for speech recognition before starting.",
                (290, 315),
                22,
                (208, 185, 162),
                55,
            )
            for label, rect in buttons.items():
                self.draw_button(img, rect, label, True)
            cv2.imshow(window, img)
            if selected["code"]:
                break
            key = cv2.waitKey(30) & 0xFF
            if key == 27:
                break

        try:
            cv2.destroyWindow(window)
        except cv2.error:
            pass
        return selected["code"], selected["label"]

    def draw_text(self, frame, text: str, pos: tuple[int, int], size: int, color: tuple[int, int, int], bold: bool = False) -> None:
        pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)
        font = get_font(size, bold)
        draw.text(pos, text, fill=color, font=font)
        frame[:] = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)

    def draw_multiline(self, frame, text: str, start: tuple[int, int], size: int, color: tuple[int, int, int], width_chars: int) -> None:
        y = start[1]
        for line in wrap_text(text, width_chars):
            self.draw_text(frame, line, (start[0], y), size, color)
            y += size + 10

    def draw_panel(self, frame, rect: tuple[int, int, int, int], fill: tuple[int, int, int], border: tuple[int, int, int]) -> None:
        x1, y1, x2, y2 = rect
        cv2.rectangle(frame, (x1, y1), (x2, y2), fill, -1)
        cv2.rectangle(frame, (x1, y1), (x2, y2), border, 2)

    def draw_button(self, frame, rect: tuple[int, int, int, int], text: str, enabled: bool) -> None:
        fill = (82, 135, 194) if enabled else (90, 90, 90)
        text_color = (24, 18, 15) if enabled else (220, 220, 220)
        self.draw_panel(frame, rect, fill, (194, 135, 82))
        self.draw_text(frame, text, (rect[0] + 24, rect[1] + 18), 26, text_color, True)

    def render(self):
        frame = np.zeros((900, 1500, 3), dtype=np.uint8)
        frame[:] = (15, 18, 24)

        self.draw_panel(frame, (20, 20, 1480, 185), (23, 29, 43), (59, 95, 142))
        self.draw_text(frame, "NOMAD EYES", (50, 48), 18, (224, 178, 122), True)
        self.draw_text(frame, "Places Video Guide", (50, 82), 36, (245, 237, 227), True)
        self.draw_text(frame, f"Language: {self.language_label}", (50, 132), 20, (208, 185, 162))
        self.draw_multiline(
            frame,
            "Click Record and say a place name. Matching videos open in VLC. Guide mode stays available.",
            (760, 74),
            18,
            (208, 185, 162),
            40,
        )

        self.draw_panel(frame, (20, 205, 980, 880), (23, 29, 43), (59, 95, 142))
        self.draw_panel(frame, (1000, 205, 1480, 880), (20, 25, 36), (59, 95, 142))

        self.draw_panel(frame, (40, 235, 940, 330), (43, 73, 113), (194, 135, 82))
        self.draw_text(frame, self.status, (60, 268), 24, (245, 237, 227), True)

        self.draw_button(frame, self.button_rect, self.record_label, self.record_ready)

        self.draw_text(frame, "Recognized Text", (50, 372), 26, (224, 178, 122), True)
        self.draw_multiline(frame, self.recognized, (50, 412), 22, (245, 237, 227), 50)

        self.draw_text(frame, "Matched Topic", (50, 535), 26, (224, 178, 122), True)
        self.draw_multiline(frame, self.topic, (50, 575), 22, (245, 237, 227), 50)

        self.draw_text(frame, "Answer", (50, 660), 26, (224, 178, 122), True)
        self.draw_multiline(frame, self.answer, (50, 700), 20, (245, 237, 227), 70)

        self.draw_text(frame, "Commands", (1020, 240), 28, (224, 178, 122), True)
        if self.language_code != "en-US":
            self.draw_multiline(
                frame,
                "1. бурабай -> Burabay.mp4\n2. шарын / шатқалы -> Charyn Canyon.mp4\n3. балқаш -> balkhash.mp4\n4. гид <орын> -> AI guide",
                (1020, 290),
                20,
                (245, 237, 227),
                28,
            )

        self.draw_text(frame, "Video", (1020, 545), 28, (224, 178, 122), True)
        self.draw_multiline(frame, self.preview, (1020, 595), 22, (245, 237, 227), 28)
        return frame

    def on_mouse(self, event, x, y, _flags, _param):
        if event == cv2.EVENT_LBUTTONDOWN:
            x1, y1, x2, y2 = self.button_rect
            if x1 <= x <= x2 and y1 <= y <= y2 and self.record_ready:
                self.push_event.set()

    def push(self, kind: str, value: Any) -> None:
        self.events.put((kind, value))

    def process_events(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                self.status = value
            elif kind == "recognized":
                self.recognized = value
            elif kind == "topic":
                self.topic = value
            elif kind == "answer":
                self.answer = value
            elif kind == "preview":
                self.preview = value
            elif kind == "record_state":
                ready, label = value
                self.record_ready = ready
                self.record_label = label

    def wait_for_push(self) -> bool:
        self.push_event.clear()
        while not self.stop_event.is_set():
            if self.push_event.wait(0.1):
                self.push_event.clear()
                return True
        return False

    def worker(self) -> None:
        speaker = create_speaker()
        if sr is None:
            self.push("status", "SpeechRecognition is not installed.")
            self.push("answer", "Install SpeechRecognition to use the microphone.")
            return
        try:
            recognizer = sr.Recognizer()
            microphone = sr.Microphone()
        except Exception as exc:
            self.push("status", "Microphone is not available.")
            self.push("answer", str(exc))
            return

        self.push("status", "Calibrating microphone. Please keep the room quiet.")
        self.push("record_state", (False, "Preparing..."))
        with microphone as source:
            recognizer.adjust_for_ambient_noise(source, duration=2.0)
        self.push("status", "Ready.")
        self.push("record_state", (True, "Record"))
        speak(speaker, "Ready.")

        while not self.stop_event.is_set():
            self.push("status", "Waiting for a command.")
            self.push("record_state", (True, "Record"))
            if not self.wait_for_push():
                break
            self.push("status", "Listening...")
            self.push("record_state", (False, "Listening..."))
            try:
                command = listen_once(recognizer, microphone, self.language_code)
            except sr.WaitTimeoutError:
                self.push("status", "No speech detected. Try again.")
                self.push("record_state", (True, "Record"))
                continue
            except Exception as exc:
                self.push("status", "Speech recognition failed.")
                self.push("answer", str(exc))
                self.push("record_state", (True, "Record"))
                continue

            if not command:
                self.push("recognized", "Speech was not understood.")
                self.push("topic", "No match")
                self.push("answer", "Try again with a shorter, clearer command.")
                self.push("preview", "No video selected.")
                self.push("status", "Try again.")
                self.push("record_state", (True, "Record"))
                continue

            self.push("recognized", command)
            if norm(command) in STOP_WORDS:
                self.push("status", "Stopping.")
                self.push("answer", "Assistant stopped.")
                self.push("topic", "Stopped")
                self.push("preview", "No video selected.")
                self.push("record_state", (False, "Stopped"))
                speak(speaker, "Stopping.")
                self.stop_event.set()
                break

            video_match = resolve_video_request(self.video_map, command)
            guide_topic = guide_place(command)
            if video_match:
                status = f"Video match: {video_match[0]}"
            elif guide_topic:
                status = f"Guide mode: {guide_topic}"
            else:
                status = "No video match. Asking AI."
            self.push("status", status)
            response, topic, used_ai, video_path = answer_query(self.video_map, command)
            if video_path is not None:
                video_error = open_video_in_vlc(video_path)
                if video_error:
                    response = video_error
                    topic = "Video error"
            self.push("answer", response)
            self.push("topic", topic or ("AI answer" if used_ai else "No match"))
            if video_path is not None and topic != "Video error":
                self.push("preview", f"{video_path.stem}\nOpening in VLC.")
            else:
                self.push("preview", "No video selected.")
            self.push("status", "Speaking.")
            self.push("record_state", (False, "Speaking..."))
            speak(speaker, response)

    def run(self) -> None:
        cv2.namedWindow(self.window_name, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(self.window_name, 1500, 900)
        try:
            cv2.setWindowProperty(self.window_name, cv2.WND_PROP_TOPMOST, 1)
        except Exception:
            pass
        cv2.setMouseCallback(self.window_name, self.on_mouse)
        while not self.stop_event.is_set():
            self.process_events()
            frame = self.render()
            cv2.imshow(self.window_name, frame)
            key = cv2.waitKey(30) & 0xFF
            if key in (27, ord("q")):
                break
        self.stop_event.set()
        cv2.destroyAllWindows()


def main() -> None:
    LOG_PATH.write_text("", encoding="utf-8")
    configure_output()
    install_exception_logging()
    log_message("main start")
    load_env()
    log_message("env loaded")
    configure_tk_paths()
    log_message("tk paths configured")
    relaunch_with_pythonw()
    log_message("launching UI")
    video_map = load_video_map()
    try:
        VoiceAssistantUI(video_map).run()
    except tk.TclError as exc:
        log_message(f"tkinter failed, switching to cv2 UI: {exc}")
        if cv2 is None or np is None or Image is None or ImageDraw is None:
            raise
        CvAssistantUI(video_map).run()


if __name__ == "__main__":
    main()
