"""Custom HUD-flavoured Tk widgets.

The stock CustomTkinter buttons are rounded rectangles; to echo the boot
sequence's tactical interface we draw chamfered / slanted buttons on a Canvas.
All animation here is local to the widget: no window-level transparency and no
full-window redraw, so it does not reintroduce the layered-window flicker.
"""

import math
import time
import tkinter as tk


class HudButton(tk.Canvas):
    """Canvas button with chamfered / slanted shapes and hover animation."""

    STYLES = {
        "primary": {
            "fill": "primary", "hover_fill": "primary_hover",
            "border": "metal_line", "hover_border": "primary_text",
            "text": "primary_text", "accent": "primary_text",
        },
        "danger": {
            "fill": "ghost", "hover_fill": "ghost_hover",
            "border": "danger", "hover_border": "danger",
            "text": "danger", "accent": "danger",
        },
        "ghost": {
            "fill": "ghost", "hover_fill": "ghost_hover",
            "border": "line", "hover_border": "metal_line",
            "text": "text_soft", "accent": "metal",
        },
        "outline": {
            "fill": None, "hover_fill": "ghost_hover",
            "border": "metal_line", "hover_border": "accent_2",
            "text": "metal", "accent": "accent_2",
        },
        "tab_on": {
            "fill": "tab_sel", "hover_fill": "tab_sel",
            "border": "tab_sel", "hover_border": "tab_sel",
            "text": "tab_sel_text", "accent": "tab_sel_text",
        },
        "tab_off": {
            "fill": "surface", "hover_fill": "ghost_hover",
            "border": "line", "hover_border": "line",
            "text": "tab_text", "accent": "line",
        },
        "disabled": {
            "fill": "surface_2", "hover_fill": "surface_2",
            "border": "line", "hover_border": "line",
            "text": "faint", "accent": "line",
        },
    }

    def __init__(self, master, *, colors, bg_key="surface", text="", command=None,
                 width=120, height=36, shape="chamfer", variant="ghost",
                 selected=False, state="normal", font_size=11, bold=True,
                 cut=None, **kwargs):
        # Attributes needed by configure/draw during/after Tk construction.
        self._colors = colors
        self._bg_key = bg_key
        self._text = text
        self._command = command
        self._req_width = width
        self._req_height = height
        self._shape = shape
        self._variant = variant
        self._selected = bool(selected)
        self._state = state
        self._font_size = font_size
        self._bold = bool(bold)
        self._cut = cut
        self._hover_t = 0.0
        self._hover_target = 0.0
        self._hover_id = None
        self._hover_last = None
        self._pressed = False
        self._focused = False
        super().__init__(
            master, width=width, height=height, highlightthickness=0, bd=0,
            bg=colors(bg_key), takefocus=1, cursor="hand2", **kwargs)

        self.bind("<Configure>", lambda event: self._draw())
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Return>", lambda event: self.invoke())
        self.bind("<space>", lambda event: self.invoke())
        self._draw()

    # ------------------------------------------------------------------ #
    # public / compat API (mirrors enough of CTkButton for the app code)
    # ------------------------------------------------------------------ #
    def invoke(self):
        if self._state != "disabled" and self._command is not None:
            return self._command()

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "command":
            return self._command
        if key == "selected":
            return self._selected
        if key == "variant":
            return self._variant
        if key == "shape":
            return self._shape
        return tk.Canvas.cget(self, key)

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            merged = dict(cnf)
            merged.update(kwargs)
            kwargs = merged
            cnf = None
        changed = False
        if "text" in kwargs:
            self._text = kwargs.pop("text")
            changed = True
        if "state" in kwargs:
            self._state = kwargs.pop("state")
            if self._state == "disabled":
                self._hover_target = 0.0
                self._hover_t = 0.0
                self._pressed = False
                self.configure(cursor="arrow")
            else:
                self.configure(cursor="hand2")
            changed = True
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "selected" in kwargs:
            self._selected = bool(kwargs.pop("selected"))
            changed = True
        if "variant" in kwargs:
            self._variant = kwargs.pop("variant")
            changed = True
        if "shape" in kwargs:
            self._shape = kwargs.pop("shape")
            changed = True
        if "font_size" in kwargs:
            self._font_size = kwargs.pop("font_size")
            changed = True
        if cnf is not None:
            tk.Canvas.configure(self, cnf, **kwargs)
        elif kwargs:
            tk.Canvas.configure(self, **kwargs)
        if changed:
            self._draw()

    config = configure

    def set_variant(self, variant):
        if variant != self._variant:
            self._variant = variant
            self._draw()

    def set_selected(self, selected):
        selected = bool(selected)
        if selected != self._selected:
            self._selected = selected
            self._draw()

    def refresh_theme(self):
        try:
            tk.Canvas.configure(self, bg=self._colors(self._bg_key))
        except Exception:
            pass
        self._draw()

    # ------------------------------------------------------------------ #
    # events
    # ------------------------------------------------------------------ #
    def _on_enter(self, event=None):
        if self._state == "disabled":
            self.configure(cursor="arrow")
            return
        self._hover_target = 1.0
        self._kick_hover()

    def _on_leave(self, event=None):
        self._pressed = False
        if self._state != "disabled":
            self._hover_target = 0.0
            self._kick_hover()
        else:
            self._draw()

    def _on_press(self, event=None):
        if self._state == "disabled":
            return
        self._pressed = True
        try:
            self.focus_set()
        except Exception:
            pass
        self._draw()

    def _on_release(self, event):
        if self._state == "disabled":
            return
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        if was_pressed and inside:
            self.invoke()

    def _on_focus_in(self, event=None):
        self._focused = True
        self._draw()

    def _on_focus_out(self, event=None):
        self._focused = False
        self._draw()

    # ------------------------------------------------------------------ #
    # hover tween
    # ------------------------------------------------------------------ #
    def _kick_hover(self):
        if self._hover_id is None:
            self._hover_last = time.perf_counter()
            self._hover_step()

    def _hover_step(self):
        self._hover_id = None
        if not self.winfo_exists():
            return
        now = time.perf_counter()
        last = self._hover_last if self._hover_last is not None else now
        self._hover_last = now
        dt = max(0.0, min(0.05, now - last))
        if dt <= 0:
            dt = 0.008
        target = self._hover_target
        if abs(target - self._hover_t) <= 0.02:
            self._hover_t = target
        else:
            step = max(0.02, min(1.0, dt * 14.0))
            if target < self._hover_t:
                step = -step
            self._hover_t = max(0.0, min(1.0, self._hover_t + step))
        self._draw()
        if self._hover_t != target:
            self._hover_id = self.after(8, self._hover_step)

    # ------------------------------------------------------------------ #
    # drawing
    # ------------------------------------------------------------------ #
    def _color(self, key):
        if key is None:
            key = self._bg_key
        return self._colors(key)

    def _shape_points(self, width, height):
        cut = self._cut
        if cut is None:
            if self._shape == "mini":
                cut = 7
            elif self._shape == "tab":
                cut = 10
            elif self._shape == "slant":
                cut = 9
            else:
                cut = 12
        cut = max(2, min(cut, width * 0.28, height * 0.46))
        if self._shape in ("tab",):
            return [(0, 0), (width - cut, 0), (width, height), (0, height)]
        if self._shape in ("slant",):
            return [(cut, 0), (width, 0), (width - cut, height), (0, height)]
        if self._shape in ("chamfer_alt",):
            return [(cut, 0), (width, 0), (width, height - cut),
                    (width - cut, height), (0, height), (0, cut)]
        # chamfer + mini
        return [(0, 0), (width - cut, 0), (width, cut),
                (width, height), (cut, height), (0, height - cut)]

    def _style(self):
        if self._state == "disabled":
            return self.STYLES["disabled"]
        if self._shape == "tab" or self._variant == "tab":
            return self.STYLES["tab_on" if self._selected else "tab_off"]
        return self.STYLES.get(self._variant, self.STYLES["ghost"])

    def _draw(self):
        try:
            width = self.winfo_width()
            height = self.winfo_height()
        except Exception:
            width, height = self._req_width, self._req_height
        if width < 10:
            width = self._req_width
        if height < 8:
            height = self._req_height
        width = max(width, 8)
        height = max(height, 8)

        self.delete("all")
        style = self._style()
        hovered = self._hover_t > 0.12
        fill_key = style["fill"]
        if self._pressed:
            fill_key = style["hover_fill"]
        elif hovered and self._hover_target > 0:
            fill_key = style["hover_fill"]
        fill = self._color(fill_key)
        border = self._color(style["hover_border"] if self._hover_t > 0.55 else style["border"])
        text_color = self._color(style["text"])
        accent = self._color(style["accent"])
        parent_bg = self._color(self._bg_key)
        cut = max(2, min(
            self._cut if self._cut is not None else (
                7 if self._shape == "mini" else 10 if self._shape == "tab" else 9 if self._shape == "slant" else 12),
            width * 0.28, height * 0.46))

        points = self._shape_points(width, height)
        self.create_polygon(points, fill=fill, outline=border, width=1)

        # Hover/pressed accent marks. They animate locally on this canvas only.
        if self._shape == "tab":
            length = (width - cut) * (0.32 + 0.58 * self._hover_t)
            if self._selected:
                length = max(length, width * 0.72)
            self.create_line(0, height - 1.5, length, height - 1.5,
                             fill=accent, width=2 if self._selected else 1)
            self.create_line(width - cut, 1, width - 1, 1,
                             fill=accent, width=1)
        elif self._shape == "slant":
            # slanted left marker grows on hover
            bar = max(4.0, height * (0.34 + 0.36 * self._hover_t))
            x = max(6.0, cut * 0.7)
            self.create_line(x, (height - bar) / 2, x, (height + bar) / 2,
                             fill=accent, width=2)
            self.create_line(2, height - 1, max(6.0, width * 0.25), height - 1,
                             fill=accent, width=1)
        else:
            # left status pip + chamfer slash, both grow slightly on hover
            bar = max(6.0, height * (0.42 + 0.34 * self._hover_t))
            x = 7.0
            self.create_rectangle(x, (height - bar) / 2, x + 2.0, (height + bar) / 2,
                                  fill=accent, outline="")
            if self._shape == "chamfer_alt":
                self.create_line(2, cut + 2, cut - 2, 2, fill=accent, width=1)
            else:
                self.create_line(width - cut + 2, 2, width - 2, cut - 2,
                                 fill=accent, width=1)

        if self._focused and self._state != "disabled":
            self.create_line(2, 2, 12, 2, fill=accent, width=1)
            self.create_line(2, 2, 2, 12, fill=accent, width=1)
            self.create_line(width - 2, height - 2, width - 12, height - 2,
                             fill=accent, width=1)
            self.create_line(width - 2, height - 2, width - 2, height - 12,
                             fill=accent, width=1)

        if self._text:
            shift_x = 2.0 * self._hover_t if self._shape != "tab" else 0.0
            shift_y = 1.0 if self._pressed else 0.0
            weight = "bold" if self._bold else "normal"
            self.create_text(
                width / 2 + shift_x, height / 2 + shift_y,
                text=self._text, fill=text_color,
                font=("Microsoft YaHei UI", self._font_size, weight),
                anchor="center")

        # keep the background crisp when the canvas is stretched
        try:
            tk.Canvas.configure(self, bg=parent_bg)
        except Exception:
            pass

    def destroy(self):
        if self._hover_id is not None:
            try:
                self.after_cancel(self._hover_id)
            except Exception:
                pass
            self._hover_id = None
        try:
            super().destroy()
        except Exception:
            pass


class HudPulse(tk.Canvas):
    """Small pulsing indicator used for connection status / live telemetry."""

    def __init__(self, master, *, colors, theme_getter, bg_key="surface",
                 size=14, color=("#237a58", "#63e6b0"), **kwargs):
        self._colors = colors
        self._theme_getter = theme_getter
        self._bg_key = bg_key
        self._size = size
        self._color = color
        self._phase = 0.0
        super().__init__(
            master, width=size, height=size, highlightthickness=0, bd=0,
            bg=colors(bg_key), **kwargs)
        initial = self._resolved()
        self._halo_id = self.create_oval(
            0, 0, 0, 0, fill="", outline=initial, width=1)
        self._core_id = self.create_oval(0, 0, 0, 0, fill=initial, outline="")
        self._draw()

    def set_color(self, color):
        self._color = color
        self._draw()

    def advance(self, dt):
        """Advance the pulse from the main window's single animation ticker."""
        if dt <= 0:
            return
        self._phase = (self._phase + dt * 2.4) % (math.pi * 2)
        self._draw()

    def refresh_theme(self):
        try:
            tk.Canvas.configure(self, bg=self._colors(self._bg_key))
        except Exception:
            pass
        self._draw()

    def _resolved(self):
        color = self._color
        if isinstance(color, tuple):
            return color[0] if self._theme_getter() == "light" else color[1]
        return color

    def _draw(self):
        color = self._resolved()
        size = self._size
        cx = cy = size / 2.0
        # pulsing halo ring + solid centre
        t = 0.5 + 0.5 * math.sin(self._phase)
        radius = 3.0 + (size / 2.0 - 4.0) * t
        try:
            self.coords(self._halo_id, cx - radius, cy - radius,
                        cx + radius, cy + radius)
            self.itemconfigure(self._halo_id, outline=color)
            self.coords(self._core_id, cx - 2.4, cy - 2.4,
                        cx + 2.4, cy + 2.4)
            self.itemconfigure(self._core_id, fill=color)
        except Exception:
            pass

    def destroy(self):
        try:
            super().destroy()
        except Exception:
            pass


class HudActivityBar(tk.Canvas):
    """Indeterminate HUD activity strip with elapsed-time readout."""

    def __init__(self, master, *, colors, bg_key="surface", height=18, **kwargs):
        self._colors = colors
        self._bg_key = bg_key
        self._active = False
        self._elapsed = 0.0
        self._idle_text = "STANDBY"
        self._built_size = None
        self._left_text_id = None
        self._wait_text_id = None
        self._segment_ids = []
        super().__init__(
            master, height=height, highlightthickness=0, bd=0,
            bg=colors(bg_key), **kwargs)
        self.bind("<Configure>", lambda event: self._draw())
        self._draw()

    def set_active(self, active):
        active = bool(active)
        if active == self._active:
            return
        self._active = active
        if active:
            self._elapsed = 0.0
        self._draw()

    def advance(self, dt):
        if not self._active or dt <= 0:
            return
        self._elapsed += dt
        self._draw()

    def set_idle_text(self, text):
        text = str(text)
        if text == self._idle_text:
            return
        self._idle_text = text
        self._draw()

    def refresh_theme(self):
        try:
            tk.Canvas.configure(self, bg=self._colors(self._bg_key))
        except Exception:
            pass
        self._draw()

    def _draw(self):
        try:
            width = self.winfo_width()
            height = self.winfo_height()
        except Exception:
            return
        if width < 20 or height < 8:
            return

        label = self._colors("metal")
        faint = self._colors("faint")
        accent = self._colors("accent_2")
        track = self._colors("line")
        amber = self._colors("metal")

        size = (width, height)
        if self._built_size != size:
            self.delete("all")
            self._left_text_id = self.create_text(
                0, 0, text="// LINK ACTIVITY", anchor="nw",
                fill=label, font=("Consolas", 7))
            self._wait_text_id = self.create_text(
                width, 0, text="", anchor="ne",
                fill=faint, font=("Consolas", 7))
            self._segment_ids = [
                self.create_rectangle(0, 0, 0, 0, fill=track, outline="")
                for _ in range(28)
            ]
            self._built_size = size
        else:
            self.itemconfigure(self._left_text_id, fill=label)
            self.coords(self._wait_text_id, width, 0)
        if self._active:
            wait_text = f"WAIT {self._elapsed:4.1f}s"
            wait_color = accent
        else:
            wait_text = self._idle_text
            wait_color = faint if wait_text == "STANDBY" else label
        self.itemconfigure(
            self._wait_text_id, text=wait_text, fill=wait_color)

        segments = 28
        gap = 3
        y0 = max(10, height - 6)
        y1 = max(y0 + 3, height - 2)
        seg_w = max(1.0, (width - gap * (segments - 1)) / segments)
        head = (self._elapsed * 0.7 % 1.0) * segments if self._active else -100.0
        for index in range(segments):
            sx0 = index * (seg_w + gap)
            sx1 = sx0 + seg_w
            if self._active:
                distance = (head - index) % segments
                if distance < 3.2:
                    color = accent
                elif distance < 8.0:
                    color = amber
                else:
                    color = track
            else:
                color = track
            segment_id = self._segment_ids[index] if index < len(self._segment_ids) else None
            if segment_id is not None:
                self.coords(segment_id, sx0, y0, sx1, y1)
                self.itemconfigure(segment_id, fill=color)
