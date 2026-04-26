from __future__ import annotations

import tkinter as tk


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

SANS = "Helvetica"
SERIF = "Times"


class NomadEyesUI:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Nomad Eyes")
        self.root.configure(bg=PALETTE["root"])
        self.root.bind("<F11>", self.toggle_fullscreen)
        self.root.bind("<Escape>", self.exit_fullscreen)

        self.fullscreen = True
        self.status = tk.StringVar(value="Ready")
        self.recognized = tk.StringVar(value="No command yet")
        self.topic = tk.StringVar(value="No match yet")

        self.build_ui()
        self.root.after(100, self.go_fullscreen)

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
        tk.Label(left, text=title, bg=bg, fg=PALETTE["accent_soft"], font=(SERIF, 18, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(left, text=subtitle, bg=bg, fg=PALETTE["subtle"], font=(SANS, 10)).pack(anchor="w", pady=(2, 0))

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

        shell = tk.Frame(self.root, bg=PALETTE["root"], padx=16, pady=16)
        shell.grid(row=0, column=0, sticky="nsew")
        shell.grid_columnconfigure(0, weight=7)
        shell.grid_columnconfigure(1, weight=4)
        shell.grid_rowconfigure(1, weight=1)

        hero = tk.Frame(shell, bg=PALETTE["outer"], padx=1, pady=1)
        hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 18))
        hero_inner = tk.Frame(hero, bg=PALETTE["left"], padx=18, pady=16)
        hero_inner.pack(fill="both", expand=True)
        hero_inner.grid_columnconfigure(0, weight=5)
        hero_inner.grid_columnconfigure(1, weight=2)

        hero_left = tk.Frame(hero_inner, bg=PALETTE["left"])
        hero_left.grid(row=0, column=0, sticky="w")
        tk.Label(hero_left, text="NOMAD EYES", bg=PALETTE["status"], fg=PALETTE["accent_soft"], font=(SANS, 11, "bold"), padx=12, pady=6).pack(anchor="w", pady=(0, 12))
        tk.Label(hero_left, text="Places Video Guide", bg=PALETTE["left"], fg=PALETTE["text"], font=(SERIF, 26, "bold")).pack(anchor="w")
        tk.Label(
            hero_left,
            text="Raspberry Pi UI build. This screen is for presentation and layout only.",
            bg=PALETTE["left"],
            fg=PALETTE["soft"],
            font=(SANS, 12),
            wraplength=600,
            justify="left",
            pady=10,
        ).pack(anchor="w")

        hero_right = tk.Frame(hero_inner, bg=PALETTE["left"])
        hero_right.grid(row=0, column=1, sticky="e")
        self.pattern(hero_right, 220, 50, PALETTE["left"], PALETTE["accent"]).pack(anchor="e")
        tk.Label(hero_right, text="Raspberry Pi display mode", bg=PALETTE["left"], fg=PALETTE["subtle"], font=(SANS, 10), wraplength=220, justify="right", pady=8).pack(anchor="e")

        left_panel = tk.Frame(shell, bg=PALETTE["left"], padx=18, pady=18)
        left_panel.grid(row=1, column=0, sticky="nsew", padx=(0, 12))

        right_panel = tk.Frame(shell, bg=PALETTE["right"], padx=16, pady=18)
        right_panel.grid(row=1, column=1, sticky="nsew", padx=(12, 0))
        right_panel.grid_columnconfigure(0, weight=1)
        right_panel.grid_rowconfigure(1, weight=1)

        tk.Label(
            left_panel,
            textvariable=self.status,
            bg=PALETTE["status"],
            fg=PALETTE["text"],
            font=(SANS, 15, "bold"),
            justify="left",
            anchor="w",
            padx=20,
            pady=16,
            wraplength=380,
        ).pack(fill="x", pady=(0, 18))

        tk.Button(
            left_panel,
            text="Demo Button",
            command=self.demo_action,
            bg=PALETTE["accent"],
            fg=PALETTE["root"],
            activebackground=PALETTE["accent_soft"],
            activeforeground=PALETTE["root"],
            font=(SANS, 14, "bold"),
            relief="flat",
            bd=0,
            padx=20,
            pady=14,
            cursor="hand2",
        ).pack(fill="x", pady=(0, 18))

        self.pattern(left_panel, 380, 40, PALETTE["left"], PALETTE["accent"]).pack(fill="x", pady=(0, 18))

        self.info_card(left_panel, "Recognized Text", self.recognized)
        self.info_card(left_panel, "Matched Topic", self.topic)
        self.answer_card(left_panel)

        tk.Label(
            left_panel,
            text="F11 switches fullscreen. Esc exits fullscreen. Close the window to quit.",
            bg=PALETTE["left"],
            fg=PALETTE["subtle"],
            font=(SANS, 11),
            wraplength=390,
            justify="left",
            pady=18,
        ).pack(anchor="w", side="bottom")

        topics_frame, topics_body = self.card(right_panel, "Commands", "Visible demo commands", PALETTE["inner"])
        topics_frame.grid(row=0, column=0, sticky="ew", pady=(0, 18))
        tk.Label(
            topics_body,
            text="1. бурабай\n2. шарын / шатқалы\n3. балқаш\n4. гид <орын>",
            bg=PALETTE["inner"],
            fg=PALETTE["soft"],
            font=(SANS, 13),
            justify="left",
            anchor="nw",
            padx=4,
            pady=4,
        ).pack(fill="x")

        preview_frame, preview_body = self.card(right_panel, "Preview", "Static placeholder block", PALETTE["preview"])
        preview_frame.grid(row=1, column=0, sticky="nsew")
        preview_body.grid_columnconfigure(0, weight=1)
        preview_body.grid_rowconfigure(1, weight=1)
        self.pattern(preview_body, 300, 42, PALETTE["preview"], PALETTE["accent"]).grid(row=0, column=0, sticky="ew", pady=(4, 10))
        frame = tk.Frame(preview_body, bg=PALETTE["preview"], highlightbackground=PALETTE["accent"], highlightthickness=2, padx=18, pady=18)
        frame.grid(row=1, column=0, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(0, weight=1)
        self.preview_label = tk.Label(frame, text="Preview area", bg=PALETTE["preview"], fg=PALETTE["subtle"], font=(SERIF, 18, "bold"), justify="center")
        self.preview_label.grid(row=0, column=0, sticky="nsew")
        self.pattern(preview_body, 300, 42, PALETTE["preview"], PALETTE["accent"]).grid(row=2, column=0, sticky="ew", pady=(10, 0))

    def info_card(self, parent: tk.Widget, title: str, variable: tk.StringVar) -> None:
        frame, body = self.card(parent, title, "", PALETTE["inner"])
        frame.pack(fill="x", pady=(0, 18))
        tk.Label(body, textvariable=variable, bg=PALETTE["inner"], fg=PALETTE["text"], font=(SANS, 14), justify="left", anchor="nw", wraplength=340, padx=6, pady=6, height=4).pack(fill="x")

    def answer_card(self, parent: tk.Widget) -> None:
        frame, body = self.card(parent, "Answer", "", PALETTE["inner"])
        frame.pack(fill="x", pady=(0, 18))
        self.answer_text = tk.Text(body, bg=PALETTE["inner"], fg=PALETTE["text"], font=(SANS, 14), wrap="word", height=8, relief="flat", borderwidth=0, padx=16, pady=14)
        self.answer_text.pack(fill="both", expand=True)
        self.set_answer("This is a UI-only build for Raspberry Pi.")

    def set_answer(self, text: str) -> None:
        self.answer_text.configure(state="normal")
        self.answer_text.delete("1.0", tk.END)
        self.answer_text.insert("1.0", text)
        self.answer_text.configure(state="disabled")

    def demo_action(self) -> None:
        self.status.set("Demo mode")
        self.recognized.set("бурабай")
        self.topic.set("Video: Burabay")
        self.set_answer("UI only. No speech, AI, or video playback is connected in this build.")
        self.preview_label.config(text="Burabay")

    def go_fullscreen(self) -> None:
        self.root.attributes("-fullscreen", True)

    def toggle_fullscreen(self, _event=None) -> str:
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        return "break"

    def exit_fullscreen(self, _event=None) -> str:
        self.fullscreen = False
        self.root.attributes("-fullscreen", False)
        return "break"

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    NomadEyesUI().run()
