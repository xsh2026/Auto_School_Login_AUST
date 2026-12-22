"""首次运行安装目录选择窗口。"""

import json
import os
import sys
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from core.install import (
    APP_EXE_NAME, default_install_dir, install_application,
    validate_install_dir,
)


class InstallDialog(ctk.CTk):
    def __init__(self, source_exe, version):
        self.source_exe = os.path.abspath(str(source_exe))
        self.version = str(version)
        self.result = None
        self._installing = False
        self._cfg = self._read_config()
        self._theme = "light" if self._cfg.get("ui_theme") == "light" else "dark"
        if self._theme == "light":
            self._colors = {
                "bg": "#e3ded4", "surface": "#f5f1e8",
                "surface_2": "#ebe5da", "line": "#c9c1b2",
                "text": "#1a1815", "muted": "#6e6659",
                "field": "#fbf8f2", "field_border": "#c9c1b2",
                "accent": "#b38a4d", "accent_hover": "#9e783e",
                "accent_text": "#15120d", "danger": "#9b3c45",
                "ghost": "#e9e3d9", "ghost_hover": "#ddd6c9",
            }
        else:
            self._colors = {
                "bg": "#0a0b0d", "surface": "#111419",
                "surface_2": "#171b21", "line": "#2a2e35",
                "text": "#f2eee6", "muted": "#93908a",
                "field": "#0e1115", "field_border": "#2a3038",
                "accent": "#d8b67e", "accent_hover": "#ead2aa",
                "accent_text": "#17140f", "danger": "#ff8f9f",
                "ghost": "#181c22", "ghost_hover": "#222831",
            }
        try:
            ctk.set_appearance_mode(self._theme)
        except Exception:
            pass
        super().__init__(fg_color=self._colors["bg"])
        self.title("AUST 校园网自动登录 - 首次安装")
        self.geometry("660x455")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._set_icon()
        self._build()
        self._center()
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.bind("<Return>", lambda _e: self._install())
        self.after(220, self._focus_entry)

    def _focus_entry(self):
        try:
            self.entry_path.focus_set()
            self.entry_path.icursor("end")
        except Exception:
            pass

    def _read_config(self):
        try:
            path = os.path.join(os.path.dirname(self.source_exe), "config.json")
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _set_icon(self):
        candidates = []
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            candidates.append(os.path.join(
                bundle_dir, "src", "assets", "icon.ico"))
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        candidates.append(os.path.join(
            project_root, "src", "assets", "icon.ico"))
        for path in candidates:
            if os.path.exists(path):
                try:
                    self.iconbitmap(path)
                    return
                except Exception:
                    continue

    def _build(self):
        c = self._colors
        self.default_dir = default_install_dir()

        top = ctk.CTkFrame(self, fg_color=c["bg"])
        top.pack(fill="x", padx=28, pady=(24, 0))
        ctk.CTkLabel(
            top, text="AUST 校园网自动登录", anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=c["accent"]).pack(anchor="w")
        ctk.CTkLabel(
            top, text="首次安装 · 选择目录", anchor="w",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=c["text"]).pack(anchor="w", pady=(4, 0))
        ctk.CTkLabel(
            top, text="FIRST RUN SETUP · ONLY ASKED ONCE", anchor="w",
            font=ctk.CTkFont(family="Consolas", size=9),
            text_color=c["muted"]).pack(anchor="w", pady=(2, 0))

        body = ctk.CTkFrame(
            self, fg_color=c["surface"], corner_radius=3,
            border_width=1, border_color=c["line"])
        body.pack(fill="both", expand=True, padx=28, pady=(16, 0))
        ctk.CTkLabel(
            body,
            text=("请选择一个有写入权限的本机固定硬盘目录（不要选桌面、下载、"
                  "Program Files、系统目录，或 U 盘/移动硬盘/网络盘）。\n"
                  "安装后程序会在这个目录运行；以后启动和自动更新都留在这里，"
                  "不会再次询问。\n当前目录里的 config.json 和旧版备份会自动迁移。"),
            anchor="w", justify="left", wraplength=580,
            font=ctk.CTkFont(size=12),
            text_color=c["muted"]).pack(anchor="w", padx=16, pady=(14, 10))

        path_row = ctk.CTkFrame(body, fg_color=c["surface"])
        path_row.pack(fill="x", padx=16, pady=(0, 6))
        self.var_path = tk.StringVar(value=self.default_dir)
        self.entry_path = ctk.CTkEntry(
            path_row, textvariable=self.var_path, height=42,
            fg_color=c["field"], border_color=c["field_border"],
            border_width=1, corner_radius=2, text_color=c["text"],
            font=ctk.CTkFont(size=12))
        self.entry_path.pack(side="left", fill="x", expand=True)
        self.entry_path.bind("<KeyRelease>", lambda _e: self._set_error(""))
        ctk.CTkButton(
            path_row, text="浏览...", width=86, height=42, corner_radius=2,
            fg_color=c["ghost"], hover_color=c["ghost_hover"],
            text_color=c["text"], font=ctk.CTkFont(size=12),
            command=self._browse).pack(side="left", padx=(8, 0))
        ctk.CTkButton(
            path_row, text="默认", width=64, height=42, corner_radius=2,
            fg_color=c["ghost"], hover_color=c["ghost_hover"],
            text_color=c["text"], font=ctk.CTkFont(size=12),
            command=self._use_default).pack(side="left", padx=(6, 0))

        ctk.CTkLabel(
            body,
            text=f"默认推荐：{self.default_dir}（会自动创建文件夹）",
            anchor="w", justify="left", wraplength=580,
            font=ctk.CTkFont(size=10),
            text_color=c["muted"]).pack(anchor="w", padx=16, pady=(0, 8))

        self.var_shortcut = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            body, text="在桌面创建 / 更新快捷方式（推荐）",
            variable=self.var_shortcut, checkbox_width=22, checkbox_height=22,
            corner_radius=3, border_width=2,
            fg_color=c["accent"], hover_color=c["accent_hover"],
            border_color=c["muted"], text_color=c["text"],
            font=ctk.CTkFont(size=12)).pack(anchor="w", padx=16, pady=(0, 4))

        self.lbl_error = ctk.CTkLabel(
            body, text="", anchor="w", justify="left", wraplength=580,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=c["danger"])
        self.lbl_error.pack(anchor="w", padx=16, pady=(4, 4))

        footer = ctk.CTkFrame(self, fg_color=c["bg"])
        footer.pack(fill="x", padx=28, pady=(14, 20))
        ctk.CTkLabel(
            footer,
            text=f"安装包版本：v{self.version}  ·  已安装后自动更新不会再询问目录",
            anchor="w", font=ctk.CTkFont(size=10),
            text_color=c["muted"]).pack(side="left")
        self.btn_install = ctk.CTkButton(
            footer, text="安装并启动", width=132, height=44, corner_radius=2,
            fg_color=c["accent"], hover_color=c["accent_hover"],
            text_color=c["accent_text"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._install)
        self.btn_install.pack(side="right")
        self.btn_cancel = ctk.CTkButton(
            footer, text="退出", width=84, height=44, corner_radius=2,
            fg_color=c["ghost"], hover_color=c["ghost_hover"],
            text_color=c["text"], font=ctk.CTkFont(size=12),
            command=self._on_cancel)
        self.btn_cancel.pack(side="right", padx=(0, 8))

    def _center(self):
        try:
            self.update_idletasks()
            width = self.winfo_width()
            height = self.winfo_height()
            x = max(0, (self.winfo_screenwidth() - width) // 2)
            y = max(0, (self.winfo_screenheight() - height) // 2 - 24)
            self.geometry(f"+{x}+{y}")
            self.lift()
            self.attributes("-topmost", True)
            self.after(250, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except Exception:
            pass

    def _set_error(self, text):
        try:
            self.lbl_error.configure(text=text)
        except Exception:
            pass

    def _use_default(self):
        self.var_path.set(self.default_dir)
        self._set_error("")

    def _browse(self):
        current = self.var_path.get().strip() or self.default_dir
        initial = current if os.path.isdir(current) else os.path.dirname(current)
        try:
            chosen = filedialog.askdirectory(
                parent=self, initialdir=initial,
                title="选择 AUST 安装目录（不要选桌面/下载/Program Files）",
                mustexist=False)
        except Exception:
            chosen = ""
        if chosen:
            self.var_path.set(os.path.abspath(chosen))
            self._set_error("")

    def _install(self):
        if self._installing:
            return
        path = self.var_path.get().strip()
        error = validate_install_dir(path, source_exe=self.source_exe)
        if error:
            self._set_error(error)
            return
        self._installing = True
        self._set_error("")
        try:
            self.btn_install.configure(state="disabled", text="正在安装...")
            self.btn_cancel.configure(state="disabled")
            self.update_idletasks()
        except Exception:
            pass
        result = install_application(
            self.source_exe, path, self.version,
            create_shortcut=bool(self.var_shortcut.get()))
        if not result.get("ok"):
            self._installing = False
            self._set_error(str(result.get("error") or "安装失败"))
            try:
                self.btn_install.configure(state="normal", text="安装并启动")
                self.btn_cancel.configure(state="normal")
            except Exception:
                pass
            return
        self.result = result
        try:
            self.btn_install.configure(state="normal", text="安装完成，正在启动...")
            self.lbl_error.configure(
                text="", text_color=self._colors["muted"])
            self.lbl_error.configure(text="安装完成，正在启动新目录中的程序...")
        except Exception:
            pass
        self.after(650, self.destroy)

    def _on_cancel(self):
        if self._installing:
            return
        self.result = None
        self.destroy()


def run_install_dialog(source_exe, version):
    dialog = InstallDialog(source_exe, version)
    dialog.mainloop()
    return dialog.result
