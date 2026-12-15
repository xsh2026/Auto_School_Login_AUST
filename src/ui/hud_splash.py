"""
AUST 启动 HUD —— 原创战术终端风格启动动画（Arknights / 明日方舟式工业 HUD 气质）。

不依赖任何图片或第三方库，全部用 Canvas 实时绘制；点击 / ESC 可跳过。
"""

import math
import time
import tkinter as tk

try:
    from .window_utils import center_window_native
except Exception:  # pragma: no cover - only used outside the normal package import
    def center_window_native(*args, **kwargs):
        return False


class HudSplash(tk.Toplevel):
    WIDTH = 820
    HEIGHT = 460
    DURATION = 3.25
    FADE_TIME = 0.34

    BGC = "#0a0b0d"
    INK = "#f2eee6"
    MUTED = "#8f8b84"
    DIM = "#5c6067"
    LINE = "#242830"
    GRID = "#131519"
    PANEL = "#0d0f12"
    AMBER = "#d8b67e"
    AMBER_DIM = "#6e5b3d"
    TEAL = "#7bd8d0"
    TEAL_DIM = "#385c5a"
    RED = "#d77a7a"

    def __init__(self, parent, on_complete=None, duration=None):
        super().__init__(parent)
        self._on_complete = on_complete
        self._duration = float(duration or self.DURATION)
        self._done = False
        self._after_id = None
        self._start = time.perf_counter()

        self.overrideredirect(True)
        self.configure(bg=self.BGC)
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        try:
            self.attributes("-alpha", 1.0)
        except Exception:
            pass

        self.canvas = tk.Canvas(
            self,
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=self.BGC,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        for sequence in ("<Button-1>", "<Escape>", "<Return>", "<space>"):
            self.bind(sequence, self._skip)
        self.canvas.bind("<Button-1>", self._skip)

        # Fit and center on the actual screen (independent of DPI scaling).
        self.update_idletasks()
        self.geometry(f"{self.WIDTH}x{self.HEIGHT}")
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = self.winfo_width()
        h = self.winfo_height()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 10)
        self.geometry(f"+{x}+{y}")
        self.lift()
        try:
            self.focus_force()
        except Exception:
            pass

        # Belt-and-braces: Tk and Win32 can disagree about DPI-aware coordinates.
        self.after(30, self._native_center)
        self.after(140, self._native_center)
        self.after(20, self._tick)

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def _native_center(self):
        if self._done:
            return
        center_window_native(self)

    def _skip(self, event=None):
        if not self._done:
            self._finish()

    def _tick(self):
        if self._done:
            return
        try:
            elapsed = time.perf_counter() - self._start
            if elapsed >= self._duration:
                self._finish()
                return
            remaining = self._duration - elapsed
            if remaining < self.FADE_TIME:
                try:
                    self.attributes("-alpha", max(0.0, remaining / self.FADE_TIME))
                except Exception:
                    pass
            self._draw(elapsed)
            # Tk's Windows timer granularity is ~15.6 ms; asking for 28 ms
            # usually slips to a ~47 ms frame. A short delay keeps the HUD at
            # roughly 60 fps instead of a visibly uneven ~21 fps.
            self._after_id = self.after(8, self._tick)
        except Exception:
            # Never leave the main window hidden because of a HUD draw failure.
            self._finish()

    def _finish(self):
        if self._done:
            return
        self._done = True
        if self._after_id:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        callback = self._on_complete
        self._on_complete = None
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        if callback:
            try:
                callback()
            except Exception:
                pass

    def destroy(self):
        self._done = True
        if self._after_id:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        try:
            super().destroy()
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # drawing primitives
    # ------------------------------------------------------------------ #
    def _draw(self, elapsed):
        c = self.canvas
        c.delete("all")
        w, h = self.WIDTH, self.HEIGHT
        progress = min(1.0, elapsed / (self._duration - 0.58))
        self._draw_background(c, w, h, elapsed)
        self._draw_header(c, w, elapsed)
        self._draw_title(c, elapsed)
        self._draw_steps(c, progress, elapsed)
        self._draw_reticle(c, w, h, progress, elapsed)
        self._draw_progress(c, w, h, progress, elapsed)

    def _draw_background(self, c, w, h, elapsed):
        # faint tactical grid
        for x in range(0, w + 1, 44):
            c.create_line(x, 0, x, h, fill=self.GRID)
        for y in range(0, h + 1, 44):
            c.create_line(0, y, w, y, fill=self.GRID)

        # left diagonal HUD plate
        c.create_polygon(0, 0, 530, 0, 452, h, 0, h, fill=self.PANEL, outline="")
        c.create_line(530, 0, 452, h, fill=self.AMBER_DIM, width=1)
        c.create_polygon(530, 0, 540, 0, 462, h, 452, h, fill="#15181c", outline="")

        # top strip
        c.create_polygon(0, 0, 210, 0, 184, 50, 0, 50, fill="#111418", outline="")
        c.create_line(184, 50, 210, 0, fill=self.AMBER_DIM, width=1)

        # corner brackets
        L = 18
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            x0 = 16 if sx > 0 else w - 16
            y0 = 16 if sy > 0 else h - 16
            c.create_line(x0, y0, x0 + sx * L, y0, fill=self.MUTED, width=1)
            c.create_line(x0, y0, x0, y0 + sy * L, fill=self.MUTED, width=1)

        # left vertical rail
        c.create_line(32, 78, 32, h - 92, fill=self.LINE, width=1)
        for i in range(21):
            yy = 84 + i * 13
            length = 8 if i % 5 else 14
            c.create_line(32, yy, 32 + length, yy, fill=self.DIM if i % 5 else self.AMBER_DIM, width=1)
        marker = 84 + int(min(1.0, elapsed / (self._duration - 0.6)) * 250)
        c.create_polygon(32, marker - 4, 40, marker, 32, marker + 4, fill=self.AMBER)

        # caution stripes, top right
        self._draw_stripes(c, 528, 60, 264, 9, self.AMBER_DIM, "#14161a", elapsed)

    def _draw_stripes(self, c, x, y, width, height, color_a, color_b, elapsed, step=13):
        c.create_rectangle(x, y, x + width, y + height, fill=color_b, outline="")
        offset = int((elapsed * 14) % step)
        xx = x - height - step + offset
        while xx < x + width:
            x1 = max(x, xx)
            x2 = min(x + width, xx + height)
            if x2 > x1:
                c.create_polygon(
                    x1, y + height, x2, y, min(x + width, x2 + 6), y,
                    min(x + width, x1 + 6), y + height,
                    fill=color_a, outline="",
                )
            xx += step
        c.create_line(x, y, x + width, y, fill="#2f2c25", width=1)
        c.create_line(x, y + height, x + width, y + height, fill="#2f2c25", width=1)

    def _draw_header(self, c, w, elapsed):
        blink = int(elapsed * 2.2) % 2 == 0
        c.create_text(40, 25, text="AUST // NETWORK ACCESS", anchor="w",
                      fill=self.AMBER, font=("Consolas", 9, "bold"))
        c.create_text(w - 38, 25, text="SECURE AUTH TERMINAL  /  HUD-SYS", anchor="e",
                      fill=self.DIM, font=("Consolas", 8))
        c.create_rectangle(40, 39, 46, 45, fill=self.AMBER if blink else self.AMBER_DIM, outline="")
        c.create_text(54, 42, text="LINK INIT", anchor="w", fill=self.MUTED, font=("Consolas", 7))
        c.create_line(40, 52, w - 38, 52, fill=self.LINE)

    def _draw_title(self, c, elapsed):
        show = elapsed > 0.32
        if not show:
            return
        jitter = 0
        if elapsed < 0.72:
            jitter = int(math.sin(elapsed * 95) * 2)
        x, y = 62, 112
        if elapsed < 0.72:
            c.create_text(x + 3 + jitter, y + 2, text="AUST", anchor="nw",
                          fill=self.TEAL_DIM, font=("Bahnschrift", 66, "bold"))
            c.create_text(x - 3 - jitter, y, text="AUST", anchor="nw",
                          fill="#4b2626", font=("Bahnschrift", 66, "bold"))
        c.create_text(x + jitter, y, text="AUST", anchor="nw",
                      fill=self.INK, font=("Bahnschrift", 66, "bold"))

        # slash accent + Chinese block
        c.create_polygon(294, 122, 304, 122, 292, 202, 282, 202, fill=self.AMBER)
        c.create_text(326, 128, text="校园网认证终端", anchor="nw",
                      fill=self.INK, font=("Microsoft YaHei UI", 17, "bold"))
        c.create_text(327, 165, text="CAMPUS IDENTITY LINK", anchor="nw",
                      fill=self.AMBER, font=("Consolas", 9))
        c.create_text(327, 186, text="AUST / HUD-BOOT  ·  LOCAL ONLY", anchor="nw",
                      fill=self.DIM, font=("Consolas", 8))

        # rule under title
        c.create_line(62, 236, 410, 236, fill=self.LINE)
        c.create_rectangle(62, 234, 88, 238, fill=self.AMBER)
        c.create_text(418, 236, text="01", anchor="e", fill=self.DIM, font=("Consolas", 7))

    def _draw_steps(self, c, progress, elapsed):
        steps = (
            ("LINK MODULE", "INITIALIZING"),
            ("AUTH PROFILE", "LOADING"),
            ("IDENTITY CHECK", "VERIFYING"),
            ("UPLINK", "ESTABLISHING"),
        )
        active = min(3, int(progress * 4)) if progress < 1.0 else 4
        for index, (label, active_word) in enumerate(steps):
            y = 262 + index * 23
            if progress < 1.0 and index > active:
                c.create_text(62, y, text=f"0{index + 1}", anchor="w", fill="#30343a",
                              font=("Consolas", 8))
                c.create_text(96, y, text=label, anchor="w", fill="#30343a",
                              font=("Consolas", 9))
                c.create_line(232, y, 356, y, fill="#1b1e23")
                c.create_text(400, y, text="WAIT", anchor="e", fill="#30343a",
                              font=("Consolas", 8))
                continue

            done = progress >= 1.0 or index < active
            if done:
                color = self.MUTED
                state_color = self.TEAL
                state = "OK"
            else:
                color = self.INK
                state_color = self.AMBER
                dots = "." * (1 + int(elapsed * 5) % 3)
                state = active_word + dots
            if not done:
                c.create_polygon(52, y - 4, 58, y, 52, y + 4, fill=self.AMBER)
            c.create_text(62, y, text=f"0{index + 1}", anchor="w", fill=state_color,
                          font=("Consolas", 8, "bold"))
            c.create_text(96, y, text=label, anchor="w", fill=color,
                          font=("Consolas", 9))
            c.create_line(232, y, 356, y, fill=self.LINE)
            c.create_text(400, y, text=state, anchor="e", fill=state_color,
                          font=("Consolas", 8))

    def _draw_reticle(self, c, w, h, progress, elapsed):
        cx, cy = 630, 206
        # outer ring
        c.create_oval(cx - 116, cy - 116, cx + 116, cy + 116, outline="#2b3037", width=1)
        c.create_oval(cx - 92, cy - 92, cx + 92, cy + 92, outline="#22272e", width=1)
        c.create_oval(cx - 64, cy - 64, cx + 64, cy + 64, outline="#2b3037", width=1)

        # rotating tick ring
        rotation = elapsed * 9.0
        for i in range(72):
            angle = math.radians(i * 5 + rotation)
            inner = 121 if i % 6 else 117
            outer = 128 if i % 6 else 134
            color = self.AMBER if i % 6 == 0 else self.DIM
            c.create_line(
                cx + math.cos(angle) * inner, cy + math.sin(angle) * inner,
                cx + math.cos(angle) * outer, cy + math.sin(angle) * outer,
                fill=color, width=1,
            )

        # rotating arcs
        start1 = (elapsed * 52) % 360
        c.create_arc(cx - 104, cy - 104, cx + 104, cy + 104, start=start1, extent=74,
                     style="arc", outline=self.TEAL, width=2)
        start2 = 180 + (elapsed * 35) % 360
        c.create_arc(cx - 104, cy - 104, cx + 104, cy + 104, start=start2, extent=44,
                     style="arc", outline=self.AMBER, width=2)

        # crosshair
        c.create_line(cx - 140, cy, cx - 112, cy, fill=self.DIM)
        c.create_line(cx + 112, cy, cx + 140, cy, fill=self.DIM)
        c.create_line(cx, cy - 140, cx, cy - 112, fill=self.DIM)
        c.create_line(cx, cy + 112, cx, cy + 140, fill=self.DIM)

        # moving scanner line through the reticle
        scan = cy - 108 + ((elapsed * 0.55) % 1.0) * 216
        c.create_line(cx - 108, scan, cx + 108, scan, fill=self.TEAL_DIM)

        # central diamond
        pulse = 0.5 + 0.5 * math.sin(elapsed * 5.0)
        r = 42 + pulse * 2
        c.create_polygon(cx, cy - r, cx + r, cy, cx, cy + r, cx - r, cy,
                         fill="#101317", outline=self.AMBER, width=2)
        r2 = 26
        c.create_polygon(cx, cy - r2, cx + r2, cy, cx, cy + r2, cx - r2, cy,
                         fill=self.AMBER_DIM, outline="")
        c.create_text(cx, cy, text="AUST", fill=self.INK,
                      font=("Bahnschrift", 13, "bold"))

        # cardinal markers
        for angle in (0, 90, 180, 270):
            a = math.radians(angle)
            px = cx + math.cos(a) * 148
            py = cy + math.sin(a) * 148
            c.create_rectangle(px - 3, py - 3, px + 3, py + 3, fill=self.AMBER, outline="")
            c.create_line(px - 6, py, px + 6, py, fill=self.AMBER_DIM)
            c.create_line(px, py - 6, px, py + 6, fill=self.AMBER_DIM)

        # labels around the reticle
        c.create_text(cx, cy - 164, text="CAMPUS UPLINK", anchor="center",
                      fill=self.MUTED, font=("Consolas", 8))
        c.create_text(cx, cy + 168, text="CH-01  //  LINK", anchor="center",
                      fill=self.DIM, font=("Consolas", 8))

        # tiny readout blocks top-right
        c.create_text(w - 40, 86, text="BOOT  " + f"{int(progress * 100):03d}" + "%", anchor="e",
                      fill=self.TEAL, font=("Consolas", 10, "bold"))
        c.create_text(w - 40, 106, text="FRAME  " + f"{int(elapsed * 30):03d}", anchor="e",
                      fill=self.DIM, font=("Consolas", 7))

    def _draw_progress(self, c, w, h, progress, elapsed):
        # bottom status
        if progress >= 1.0:
            status_en = "LINK ESTABLISHED"
            status_cn = "链路就绪，正在进入认证终端"
            status_color = self.AMBER
        elif progress < 0.25:
            status_en = "INITIALIZING LINK MODULE"
            status_cn = "正在初始化认证链路"
            status_color = self.INK
        elif progress < 0.5:
            status_en = "LOADING AUTH PROFILE"
            status_cn = "正在读取校园网登录配置"
            status_color = self.INK
        elif progress < 0.75:
            status_en = "VERIFYING CAMPUS IDENTITY"
            status_cn = "正在校验校园网身份"
            status_color = self.INK
        else:
            status_en = "ESTABLISHING UPLINK"
            status_cn = "正在建立认证会话"
            status_color = self.INK

        c.create_line(40, h - 92, w - 38, h - 92, fill=self.LINE)
        c.create_rectangle(40, h - 93, 58, h - 91, fill=status_color)

        c.create_text(42, h - 68, text="> " + status_en, anchor="w", fill=status_color,
                      font=("Consolas", 9, "bold"))
        c.create_text(42, h - 49, text=status_cn, anchor="w", fill=self.MUTED,
                      font=("Microsoft YaHei UI", 9))
        c.create_text(w - 40, h - 68, text=f"{int(progress * 100):03d}%", anchor="e",
                      fill=self.AMBER, font=("Bahnschrift", 15, "bold"))
        c.create_text(w - 40, h - 50, text="BOOT SEQUENCE / " + status_en.split(" ")[0], anchor="e",
                      fill=self.DIM, font=("Consolas", 7))

        # segmented progress bar
        x0, x1 = 42, w - 42
        y0, y1 = h - 36, h - 27
        segments = 48
        gap = 3
        seg_w = (x1 - x0 - gap * (segments - 1)) / segments
        filled = int(round(progress * segments))
        for i in range(segments):
            sx0 = x0 + i * (seg_w + gap)
            sx1 = sx0 + seg_w
            if i < filled:
                color = self.AMBER if i < segments - 4 else self.TEAL
            else:
                color = "#1c2026"
            c.create_rectangle(sx0, y0, sx1, y1, fill=color, outline="")

        # footer hints
        c.create_text(42, h - 13, text="AUST // SECURE AUTH  ·  HUD BOOT", anchor="w",
                      fill=self.DIM, font=("Consolas", 7))
        if elapsed > 0.5:
            alpha_blink = "" if int(elapsed * 2.4) % 2 == 0 else "  "
            c.create_text(w - 40, h - 13, text="CLICK / ESC TO SKIP" + alpha_blink, anchor="e",
                          fill=self.MUTED, font=("Consolas", 7))
