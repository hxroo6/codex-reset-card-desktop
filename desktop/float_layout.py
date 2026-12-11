"""Per-window layout and pointer gestures for the three borderless timers."""
import tkinter as tk
from tkinter import font


def clamp(value, low, high):
    return max(low, min(high, value))


def fit(rect, size, area):
    left, top, right, bottom = area
    x, y, w, h = rect
    w = clamp(w, min(round(size[0] * .84), right - left), right - left)
    h = clamp(h, min(round(size[1] * .84), bottom - top), bottom - top)
    return clamp(x, left, right - w), clamp(y, top, bottom - h), w, h


def free_rect(size, area, occupied):
    """Prefer the right-hand column, then adjacent space with least overlap."""
    left, top, right, bottom = area
    w, h = size
    xs, ys = {right - w - 16, left}, {bottom - h - 16, top}
    for x, y, width, height in occupied:
        xs.update((x - w - 12, x + width + 12))
        ys.update((y - h - 12, y + height + 12))

    def score(point):
        x, y = point
        overlap = sum(max(0, min(x + w, a + c) - max(x, a)) *
                      max(0, min(y + h, b + d) - max(y, b)) for a, b, c, d in occupied)
        return overlap, -x, -y

    x, y = min(((clamp(x, left, right - w), clamp(y, top, bottom - h))
                for x in xs for y in ys), key=score)
    return x, y, w, h


class FloatLayout:
    def __init__(self, owner, key, settings, changed):
        self.window = owner.window
        self.size = owner.WIDTH, owner.HEIGHT
        self.key, self.settings, self.changed = key, settings, changed
        self.rect = self.drag = self.scale = None
        self.fonts = []
        self.body = self.window.winfo_children()[0]
        self.collect(self.window)
        self.wrap = owner.status if int(owner.status.cget("wraplength")) else None
        self.grips = []
        for corner, anchor, relative in (("nw", "nw", 0), ("se", "se", 1)):
            grip = tk.Canvas(self.window, width=14, height=14, highlightthickness=0,
                             bg=self.body.cget("bg"), cursor="size_nw_se")
            for n in (4, 8, 12):
                points = (1, n, n, 1) if corner == "nw" else (13, 14-n, 14-n, 13)
                grip.create_line(*points, fill="#85B8C8")
            grip.place(relx=relative, rely=relative, anchor=anchor)
            self.grips.append(grip)
        self.menu = tk.Menu(self.window, tearoff=False)
        self.menu.add_command(label="恢复默认位置和大小", command=self.reset)
        self.window.bind("<ButtonPress-1>", self.start, add="+")
        self.window.bind("<B1-Motion>", self.motion, add="+")
        self.window.bind("<ButtonRelease-1>", self.finish, add="+")
        self.window.bind("<Button-3>", self.popup, add="+")

    def collect(self, widget):
        if isinstance(widget, (tk.Label, tk.Frame, tk.Toplevel)):
            widget.configure(cursor="fleur")
        if isinstance(widget, (tk.Label, tk.Button, tk.Radiobutton, tk.Menubutton)):
            face = font.Font(root=self.window, font=widget.cget("font"))
            self.fonts.append((face, face.cget("size")))
            widget.configure(font=face)
        for child in widget.winfo_children():
            self.collect(child)

    def saved(self):
        rect = self.settings.get(self.key)
        if isinstance(rect, list) and len(rect) == 4 and all(type(n) is int for n in rect) and min(rect[2:]) > 0:
            return tuple(rect)
        return None

    def apply(self, rect, area):
        self.area = area
        rect = fit(rect, self.size, area)
        if rect == self.rect:
            return
        self.rect = rect
        x, y, w, h = rect
        scale = min(w / self.size[0], h / self.size[1], 2)
        if scale != self.scale:
            self.scale = scale
            self.body.configure(pady=max(2, round(5 * scale)), padx=max(12, round(14 * scale)))
            for face, size in self.fonts:
                face.configure(size=max(7, int(size * scale)))
        if self.wrap:
            self.wrap.configure(wraplength=max(1, w - 30))
        self.window.geometry(f"{w}x{h}+{x}+{y}")

    def start(self, event):
        if event.widget in self.grips:
            mode = "nw" if event.widget == self.grips[0] else "se"
        elif isinstance(event.widget, (tk.Label, tk.Frame, tk.Toplevel)):
            mode = "move"
        else:
            return
        self.drag = mode, event.x_root, event.y_root, self.rect

    def motion(self, event):
        if not self.drag:
            return
        mode, sx, sy, (x, y, w, h) = self.drag
        dx, dy = event.x_root - sx, event.y_root - sy
        left, top, right, bottom = self.area
        if mode == "move":
            rect = x + dx, y + dy, w, h
        elif mode == "se":
            rect = x, y, min(right - x, w + dx), min(bottom - y, h + dy)
        else:
            dx = clamp(dx, left - x, w - round(self.size[0] * .84))
            dy = clamp(dy, top - y, h - round(self.size[1] * .84))
            rect = x + dx, y + dy, w - dx, h - dy
        self.apply(rect, self.area)

    def finish(self, event):
        if self.drag:
            original = self.drag[-1]
            self.drag = None
            if original != self.rect:
                self.settings[self.key] = list(self.rect)
                self.changed()

    def popup(self, event):
        if not self.drag:
            try:
                self.menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.menu.grab_release()

    def reset(self):
        self.settings.pop(self.key, None)
        self.changed()
