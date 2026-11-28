"""Desktop countdowns for the reset times in a personal Codex quota snapshot."""
from __future__ import annotations

from math import ceil
import tkinter as tk

from floating_countdown import work_area
from panel_logic import clock_text, parse_time, remaining_text, utcnow

BG = "#102C40"
ACCENT = "#B1D6FF"
MUTED = "#B9D0DE"


def quota_window_view(window, now):
    label = window.get("label") or "额度窗口"
    reset = parse_time(window.get("resetsAt"))
    if reset is None:
        return label, "暂无时间", "等待 Codex 提供重置时间"
    remaining = (reset - now).total_seconds()
    countdown = remaining_text(ceil(remaining)) if remaining > 0 else "已到点，待更新"
    return label, countdown, clock_text(reset) + " 北京时间"


class NaturalFloating:
    WIDTH, HEIGHT, MARGIN = 360, 192, 16

    def __init__(self, root, on_hide, on_open, topmost=True):
        self.root = root
        self.window = tk.Toplevel(root)
        self.window.title("Reset Card 自然重置倒计时")
        self.window.overrideredirect(True)
        self.window.configure(bg="#517698", padx=1, pady=1)
        self.window.protocol("WM_DELETE_WINDOW", on_hide)
        self.set_topmost(topmost)

        body = tk.Frame(self.window, bg=BG, padx=12, pady=7)
        body.pack(fill="both", expand=True)
        header = tk.Frame(body, bg=BG)
        header.pack(fill="x")
        title = tk.Label(header, text="个人额度 · 自然重置", bg=BG, fg=ACCENT,
                         font=("Microsoft YaHei UI", 10, "bold"))
        title.pack(side="left")
        self.hide_button = tk.Button(header, text="×", command=on_hide, bg=BG, fg=MUTED,
                                     relief="flat", borderwidth=0, cursor="hand2",
                                     font=("Segoe UI", 12), padx=4, pady=0)
        self.hide_button.pack(side="right")

        self.panels, self.labels, self.values, self.targets = {}, {}, {}, {}
        interactive = [body, header, title]
        for key in ("primary", "secondary"):
            panel = tk.Frame(body, bg=BG)
            row = tk.Frame(panel, bg=BG)
            row.pack(fill="x")
            label = tk.Label(row, fg=ACCENT, bg=BG, font=("Microsoft YaHei UI", 10))
            label.pack(side="left")
            value = tk.Label(row, bg=BG, fg="white", font=("Microsoft YaHei UI", 13, "bold"))
            value.pack(side="right")
            target = tk.Label(panel, bg=BG, fg=MUTED, anchor="e", font=("Microsoft YaHei UI", 9))
            target.pack(fill="x")
            self.panels[key], self.labels[key], self.values[key], self.targets[key] = panel, label, value, target
            interactive.extend([panel, row, label, value, target])
        self.footer = tk.Frame(body, bg=BG)
        self.footer.pack(side="bottom", fill="x")
        self.status = tk.Label(self.footer, anchor="w", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8))
        self.status.pack(fill="x")
        self.observed = tk.Label(self.footer, anchor="w", bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 8))
        self.observed.pack(fill="x")
        for widget in [*interactive, self.footer, self.status, self.observed]:
            widget.bind("<Double-Button-1>", lambda event: on_open())
        self.render(None)
        self.position()

    def render(self, snapshot, now=None):
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        now = now or utcnow()
        windows = {window.get("slot"): window for window in snapshot.get("windows", [])
                   if isinstance(window, dict) and window.get("slot") in self.panels}
        if not windows:
            windows["primary"] = {"label": "个人额度"}
        for key, panel in self.panels.items():
            if key not in windows:
                panel.pack_forget()
                continue
            if not panel.winfo_manager():
                before = self.panels["secondary"] if key == "primary" and self.panels["secondary"].winfo_manager() else self.footer
                panel.pack(fill="x", before=before, pady=(2, 0))
            label, value, target = quota_window_view(windows[key], now)
            self.labels[key].configure(text=label)
            self.values[key].configure(text=value)
            self.targets[key].configure(text=target)
        observed = parse_time(snapshot.get("observedAt"))
        source = snapshot.get("source") or ""
        status = snapshot.get("status") or ""
        detail = source if observed and snapshot.get("windows") else " · ".join(filter(None, (source, status)))
        self.status.configure(text=detail or "等待个人额度快照")
        self.observed.configure(text="采集 " + clock_text(observed) + " 北京时间" if observed else "")

    def set_topmost(self, enabled):
        self.window.attributes("-topmost", bool(enabled))

    def position(self, bottom_offset=0, right_offset=0):
        left, top, right, bottom = work_area(self.root)
        width = min(self.WIDTH, right - left)
        height = min(self.HEIGHT, bottom - top)
        x = right - self.MARGIN - width - right_offset
        y = bottom - self.MARGIN - height - bottom_offset
        self.window.geometry(f"{width}x{height}{max(left, x):+d}{max(top, y):+d}")

    def close(self):
        if self.window.winfo_exists():
            self.window.destroy()
