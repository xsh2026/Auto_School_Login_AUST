"""
主窗口 — 标签页切换：登录页 / 配置页
"""

import threading
import datetime
import customtkinter as ctk
from tkinter import messagebox

from core.login import (
    build_login_url, send_login_request, send_logout_request,
    set_auto_start, is_auto_start_enabled, is_auto_start_silent,
)
from core.config import load_config, save_config, ISP_LABELS


class MainWindow(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("AUST 校园网自动登录")
        self.geometry("520x460")
        self.minsize(480, 420)

        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme("blue")

        self._is_logged_in = False
        self._diag_mode = False  # 诊断模式开关
        self._check_timer_id = None
        self._auto_save_timer_id = None  # 自动保存防抖定时器

        self._build_ui()
        self._load_config()

        # 启动时检测网络状态（一次性）
        self.after(1000, self._check_network_once)

        # 启动后自动登录（未登录且有配置时）
        self.after(1500, self._auto_login_on_startup)

    def destroy(self):
        """窗口关闭时清理"""
        if self._check_timer_id:
            self.after_cancel(self._check_timer_id)
        if self._auto_save_timer_id:
            self.after_cancel(self._auto_save_timer_id)
        super().destroy()

    def _check_network_once(self):
        """启动时检测外网是否可访问"""
        self._set_status("检测中...", "#FFA500")
        self.update_idletasks()

        try:
            import urllib.request

            portal_keywords = [
                "10.255.0.19", "Dr.COM", "请输入账号", "登录密码",
                "教职工请选择", "学生请选择", "运营商出口登录",
            ]

            req = urllib.request.Request("http://www.baidu.com", headers={"User-Agent": "Mozilla/5.0"})
            resp = urllib.request.urlopen(req, timeout=4)
            content = resp.read(1000).decode("utf-8", errors="replace")
            resp.close()

            is_portal = any(kw in content for kw in portal_keywords)
            if is_portal:
                self._is_logged_in = False
                self._set_status("未登录", "gray")
                self._log("外网被劫持，未登录校园网")
            else:
                self._is_logged_in = True
                self._set_status("已登录 ✓", "#2CC985")
                self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
                self._log("外网正常，校园网已连接")
        except Exception as e:
            self._is_logged_in = False
            self._set_status("未登录", "gray")
            self._log(f"外网不可达 ({str(e)[:50]})")

    def _on_refresh(self):
        """
        刷新按钮：检测外网是否可以访问。
        依次尝试访问多个外网站点，如果响应内容被校园网门户劫持则判定为未登录。
        """
        self.btn_refresh.configure(state="disabled", text="检测中")
        self._set_status("检测中...", "#FFA500")
        self._log("正在检测外网...")
        self.update_idletasks()

        try:
            import urllib.request
            import urllib.error

            portal_keywords = [
                "10.255.0.19",
                "Dr.COM",
                "请输入账号",
                "登录密码",
                "教职工请选择",
                "学生请选择",
                "运营商出口登录",
            ]

            test_urls = [
                "http://www.baidu.com",
                "http://www.qq.com",
                "http://www.bilibili.com",
            ]

            logged_in = False
            for url in test_urls:
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    resp = urllib.request.urlopen(req, timeout=4)
                    content = resp.read(1000).decode("utf-8", errors="replace")
                    resp.close()

                    # 判断是否是校园网门户劫持页面
                    is_portal = any(kw in content for kw in portal_keywords)
                    if is_portal:
                        self._log(f"  {url} → 被劫持到门户页")
                        continue

                    self._log(f"  {url} → 可访问")
                    logged_in = True
                    break

                except urllib.error.URLError as e:
                    self._log(f"  {url} → 连接失败")
                    continue
                except Exception:
                    continue

            if logged_in:
                self._is_logged_in = True
                self._set_status("已登录 ✓", "#2CC985")
                self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
                self._log("→ 外网正常，校园网已连接")
            else:
                self._is_logged_in = False
                self._set_status("未登录", "gray")
                self._log("→ 外网不可访问或被劫持，未登录校园网")

        except Exception as e:
            self._is_logged_in = False
            self._set_status("检测失败", "#FF6B6B")
            self._log(f"检测出错: {e}")

        self.btn_refresh.configure(state="normal", text="刷新")

    # ==================== 构建界面 ====================

    def _build_ui(self):
        # 顶部标题
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 5))
        ctk.CTkLabel(header, text="🏫 AUST 校园网自动登录",
                     font=ctk.CTkFont(size=20, weight="bold")).pack()

        # 标签页
        self.tabview = ctk.CTkTabview(self, width=460, height=330)
        self.tabview.pack(fill="both", expand=True, padx=20, pady=(8, 12))

        self.tab_login = self.tabview.add("登录")
        self.tab_config = self.tabview.add("配置")

        # 监听标签页切换
        self.tabview._segmented_button.configure(command=self._on_tab_changed)

        self._build_login_tab()
        self._build_config_tab()

        # 默认显示登录页
        self.tabview.set("登录")

    def _build_login_tab(self):
        tab = self.tab_login

        # 状态栏
        status_frame = ctk.CTkFrame(tab)
        status_frame.pack(fill="x", padx=12, pady=(10, 8))

        ctk.CTkLabel(status_frame, text="状态:", font=ctk.CTkFont(weight="bold")).pack(
            side="left", padx=(12, 4), pady=10)
        self.lbl_status = ctk.CTkLabel(status_frame, text="未登录", text_color="gray")
        self.lbl_status.pack(side="left", pady=10)

        ctk.CTkLabel(status_frame, text="上次:", font=ctk.CTkFont(weight="bold")).pack(
            side="left", padx=(18, 4), pady=10)
        self.lbl_last = ctk.CTkLabel(status_frame, text="--", text_color="gray")
        self.lbl_last.pack(side="left", pady=10)

        # 刷新按钮
        self.btn_refresh = ctk.CTkButton(
            status_frame, text="刷新", width=50, height=28,
            font=ctk.CTkFont(size=12), command=self._on_refresh)
        self.btn_refresh.pack(side="right", padx=(0, 4), pady=6)

        # 诊断按钮（切换诊断模式）
        self.btn_diag = ctk.CTkButton(
            status_frame, text="诊断", width=50, height=28,
            font=ctk.CTkFont(size=12), fg_color="gray", hover_color="#555",
            command=self._toggle_diag_mode)
        self.btn_diag.pack(side="right", padx=(0, 0), pady=6)

        # 诊断模式指示灯标签
        self.lbl_diag = ctk.CTkLabel(status_frame, text="", text_color="red",
                                      font=ctk.CTkFont(size=10, weight="bold"))
        self.lbl_diag.pack(side="right", padx=(0, 3), pady=10)

        # 按钮区
        btn_frame = ctk.CTkFrame(tab, fg_color="transparent")
        btn_frame.pack(pady=(8, 10))

        self.btn_login = ctk.CTkButton(
            btn_frame, text="一键登录", width=140, height=44,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color="#2CC985", hover_color="#229E6A",
            command=self._on_login)
        self.btn_login.grid(row=0, column=0, padx=10)

        self.btn_logout = ctk.CTkButton(
            btn_frame, text="一键注销", width=140, height=44,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color="#FF6B6B", hover_color="#D94F4F",
            command=self._on_logout)
        self.btn_logout.grid(row=0, column=1, padx=10)

        # 日志区
        ctk.CTkLabel(tab, text="运行日志:", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(fill="x", padx=12, pady=(4, 0))

        self.log_text = ctk.CTkTextbox(
            tab, height=130, font=ctk.CTkFont(family="Consolas", size=12))
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(4, 10))
        self._log("程序已启动，请先配置账号信息。")

    def _build_config_tab(self):
        tab = self.tab_config

        # 标题
        ctk.CTkLabel(tab, text="校园网登录配置",
                     font=ctk.CTkFont(size=18, weight="bold")).pack(pady=(15, 10))

        form = ctk.CTkFrame(tab)
        form.pack(fill="both", expand=True, padx=15, pady=5)

        # 账号
        ctk.CTkLabel(form, text="账号:", anchor="w").grid(
            row=0, column=0, sticky="w", padx=15, pady=(15, 5))
        self.entry_user = ctk.CTkEntry(form, placeholder_text="请输入校园网账号")
        self.entry_user.grid(row=0, column=1, sticky="ew", padx=15, pady=(15, 5))
        self.entry_user.bind("<KeyRelease>", lambda e: self._schedule_auto_save())

        # 密码（带显示/隐藏切换）
        ctk.CTkLabel(form, text="密码:", anchor="w").grid(
            row=1, column=0, sticky="w", padx=15, pady=5)
        pw_frame = ctk.CTkFrame(form, fg_color="transparent")
        pw_frame.grid(row=1, column=1, sticky="ew", padx=15, pady=5)
        pw_frame.grid_columnconfigure(0, weight=1)

        self.entry_pw = ctk.CTkEntry(pw_frame, placeholder_text="请输入密码", show="●")
        self.entry_pw.grid(row=0, column=0, sticky="ew")
        self.entry_pw.bind("<KeyRelease>", lambda e: self._schedule_auto_save())
        self.btn_toggle_pw = ctk.CTkButton(
            pw_frame, text="👁", width=36, command=self._toggle_password)
        self.btn_toggle_pw.grid(row=0, column=1, padx=(5, 0))

        # 运营商
        ctk.CTkLabel(form, text="运营商:", anchor="w").grid(
            row=2, column=0, sticky="w", padx=15, pady=5)
        self.combo_isp = ctk.CTkComboBox(form, values=list(ISP_LABELS.values()),
                                          command=lambda _: self._schedule_auto_save())
        self.combo_isp.grid(row=2, column=1, sticky="ew", padx=15, pady=5)

        # 服务器地址
        ctk.CTkLabel(form, text="服务器:", anchor="w").grid(
            row=3, column=0, sticky="w", padx=15, pady=5)
        self.entry_server = ctk.CTkEntry(form, placeholder_text="10.255.0.19")
        self.entry_server.grid(row=3, column=1, sticky="ew", padx=15, pady=5)
        self.entry_server.bind("<KeyRelease>", lambda e: self._schedule_auto_save())

        # 开机自启
        self.switch_auto = ctk.CTkSwitch(form, text="开机自动启动本程序",
                                         command=self._on_auto_start_changed)
        self.switch_auto.grid(row=4, column=0, columnspan=2, sticky="w", padx=15, pady=(10, 5))

        # 静默自启
        self.switch_silent = ctk.CTkSwitch(form, text="开机自启动不显示此窗口",
                                           command=self._on_silent_start_changed)
        self.switch_silent.grid(row=5, column=0, columnspan=2, sticky="w", padx=15, pady=(0, 0))

        # 说明文字
        self.lbl_silent_hint = ctk.CTkLabel(form,
            text="开启此功能后，开机自启动只会自动登录校园网而不会显示此窗口",
            text_color="gray", font=ctk.CTkFont(size=11), anchor="w", justify="left")
        self.lbl_silent_hint.grid(row=6, column=0, columnspan=2, sticky="w", padx=15, pady=(2, 15))

        form.grid_columnconfigure(1, weight=1)

        # 保存按钮
        btn_frame = ctk.CTkFrame(tab, fg_color="transparent")
        btn_frame.pack(pady=(5, 12))
        ctk.CTkButton(btn_frame, text="保存配置", width=160,
                      command=self._on_save).grid(row=0, column=0, padx=10)

        # 提示
        ctk.CTkLabel(tab, text="提示: 密码仅保存在本地 config.json 中",
                     text_color="gray", font=ctk.CTkFont(size=11)).pack(pady=(0, 8))

    # ==================== 配置逻辑 ====================

    def _on_tab_changed(self, value):
        """标签页切换"""
        self.tabview.set(value)

    def _schedule_auto_save(self):
        """输入变化后延迟 800ms 自动保存，避免频繁写盘"""
        if self._auto_save_timer_id:
            self.after_cancel(self._auto_save_timer_id)
        self._auto_save_timer_id = self.after(800, self._do_auto_save)

    def _do_auto_save(self):
        """自动保存配置（静默，无弹窗）"""
        config = self._collect_config()
        if not config["username"] or not config["password"]:
            return  # 必填字段缺一个时不保存，也不打扰用户
        if save_config(config):
            self._log("配置已自动保存")

    def _collect_config(self) -> dict:
        """从 UI 控件读取当前配置，返回 dict"""
        label_to_key = {v: k for k, v in ISP_LABELS.items()}
        return {
            "username": self.entry_user.get().strip(),
            "password": self.entry_pw.get(),
            "isp": label_to_key.get(self.combo_isp.get(), "student_telecom"),
            "server": self.entry_server.get().strip(),
            "auto_start": bool(self.switch_auto.get()),
        }

    def _load_config(self):
        cfg = load_config()
        self.entry_user.insert(0, cfg.get("username", ""))
        self.entry_pw.insert(0, cfg.get("password", ""))
        self.combo_isp.set(ISP_LABELS.get(cfg.get("isp", "student_telecom"), "学生电信出口"))
        self.entry_server.insert(0, cfg.get("server", "10.255.0.19"))

        # 加载开机自启状态（从注册表读取，而非 config.json，确保真实状态）
        auto_start = is_auto_start_enabled()
        if auto_start:
            self.switch_auto.select()
        else:
            self.switch_auto.deselect()

        # 加载静默自启状态（从注册表读取）
        silent = is_auto_start_silent()
        if silent:
            self.switch_silent.select()
        else:
            self.switch_silent.deselect()

        if cfg.get("username"):
            self._log(f"已加载配置: {cfg['username']} / {cfg.get('isp','telecom')}")

    def _toggle_password(self):
        current = self.entry_pw.cget("show")
        self.entry_pw.configure(show="" if current else "●")

    def _on_save(self):
        """手动保存 — 弹窗确认"""
        config = self._collect_config()
        if not config["username"] or not config["password"]:
            messagebox.showwarning("提示", "请填写账号和密码")
            return
        if save_config(config):
            messagebox.showinfo("成功", "配置已保存！")
            self._log("配置已更新")
        else:
            messagebox.showerror("错误", "保存失败，请检查文件权限")

    def _on_auto_start_changed(self):
        """开机自启开关切换时，立即写入注册表（同时带上当前静默状态）"""
        enabled = bool(self.switch_auto.get())
        silent = bool(self.switch_silent.get())
        ok = set_auto_start(enabled, silent=silent)
        if ok:
            status = "已开启" if enabled else "已关闭"
            if enabled and silent:
                status += "（静默模式）"
            self._log(f"开机自启{status}")
        else:
            self._log("开机自启设置失败")
            messagebox.showerror("错误", "设置开机自启失败，请检查权限")

    def _on_silent_start_changed(self):
        """静默自启开关切换时，如果开机自启已开启则同步更新注册表"""
        silent = bool(self.switch_silent.get())
        auto_enabled = bool(self.switch_auto.get())
        if auto_enabled:
            # 同步更新注册表中的命令（带/不带 --silent）
            ok = set_auto_start(True, silent=silent)
            if ok:
                status = "静默模式已开启" if silent else "静默模式已关闭"
                self._log(f"开机自启{status}")
            else:
                self._log("静默自启设置失败")

    # ==================== 登录/注销逻辑 ====================

    def _log(self, msg: str):
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_text.insert("end", f"[{now}] {msg}\n")
        self.log_text.see("end")

    def _set_status(self, text: str, color: str = "gray"):
        self.lbl_status.configure(text=text, text_color=color)

    def _set_buttons_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        self.btn_login.configure(state=state)
        self.btn_logout.configure(state=state)

    # ---- 登录 ----

    def _on_login(self):
        if self._diag_mode:
            self._diag_wrap_login()
            return

        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            messagebox.showwarning("提示", "请先在「配置」页填写账号和密码")
            self.tabview.set("配置")
            return

        self._set_buttons_enabled(False)
        self._log("正在发送登录请求...")
        self._set_status("登录中...", "#FFA500")

        def _do_login():
            url = build_login_url(cfg["username"], cfg["password"], cfg["isp"], cfg["server"])
            result = send_login_request(url, cfg["server"])
            self.after(0, lambda: self._handle_login_result(result))

        threading.Thread(target=_do_login, daemon=True).start()

    def _handle_login_result(self, result: dict):
        self._set_buttons_enabled(True)
        if result["success"]:
            self._is_logged_in = True
            self._set_status("已登录 ✓", "#2CC985")
            self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
        else:
            self._is_logged_in = False
            self._set_status("登录失败 ✗", "#FF6B6B")
            # 账号密码错误时弹窗提示
            msg = result.get("message", "")
            if "密码" in msg or "账号" in msg or result.get("raw_result") == 0:
                messagebox.showerror("登录失败", "账号或密码错误，请检查配置")
        self._log(result["message"])

    # ---- 注销 ----

    def _on_logout(self):
        if self._diag_mode:
            self._diag_wrap_logout()
            return

        cfg = load_config()
        self._set_buttons_enabled(False)
        self._log("正在发送注销请求...")
        self._set_status("注销中...", "#FFA500")

        def _do_logout():
            result = send_logout_request(cfg["server"])
            self.after(0, lambda: self._handle_logout_result(result))

        threading.Thread(target=_do_logout, daemon=True).start()

    def _handle_logout_result(self, result: dict):
        self._set_buttons_enabled(True)
        if result["success"]:
            self._is_logged_in = False
            self._set_status("已注销", "gray")
        else:
            self._is_logged_in = True
            self._set_status("注销失败", "#FF6B6B")
        self._log(result["message"])

    # ---- 刷新 ----

    def _on_refresh(self):
        if self._diag_mode:
            self._diag_wrap_refresh()
            return

        self.btn_refresh.configure(state="disabled", text="检测中")
        self._set_status("检测中...", "#FFA500")
        self._log("正在检测外网...")
        self.update_idletasks()

        try:
            import urllib.request
            import urllib.error

            portal_keywords = [
                "10.255.0.19", "Dr.COM", "请输入账号", "登录密码",
                "教职工请选择", "学生请选择", "运营商出口登录",
            ]

            test_urls = [
                "http://www.baidu.com",
                "http://www.qq.com",
                "http://www.bilibili.com",
            ]

            logged_in = False
            for url in test_urls:
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    resp = urllib.request.urlopen(req, timeout=4)
                    content = resp.read(1000).decode("utf-8", errors="replace")
                    resp.close()

                    is_portal = any(kw in content for kw in portal_keywords)
                    if is_portal:
                        self._log(f"  {url} → 被劫持到门户页")
                        continue

                    self._log(f"  {url} → 可访问")
                    logged_in = True
                    break

                except urllib.error.URLError:
                    self._log(f"  {url} → 连接失败")
                    continue
                except Exception:
                    continue

            if logged_in:
                self._is_logged_in = True
                self._set_status("已登录 ✓", "#2CC985")
                self.lbl_last.configure(text=datetime.datetime.now().strftime("%H:%M"))
                self._log("→ 外网正常，校园网已连接")
            else:
                self._is_logged_in = False
                self._set_status("未登录", "gray")
                self._log("→ 外网不可访问或被劫持，未登录校园网")

        except Exception as e:
            self._is_logged_in = False
            self._set_status("检测失败", "#FF6B6B")
            self._log(f"检测出错: {e}")

        self.btn_refresh.configure(state="normal", text="刷新")

    # ==================== 诊断模式 ====================

    def _toggle_diag_mode(self):
        """切换诊断模式"""
        self._diag_mode = not self._diag_mode
        if self._diag_mode:
            self.btn_diag.configure(fg_color="#FF6B6B", hover_color="#D94F4F", text="退出诊断")
            self.lbl_diag.configure(text="● 诊断中")
            self._log("=" * 40)
            self._log("诊断模式已开启")
            self._log("点击刷新/登录/注销按钮查看原始响应")
            self._log("=" * 40)
        else:
            self.btn_diag.configure(fg_color="gray", hover_color="#555", text="诊断")
            self.lbl_diag.configure(text="")
            self._log("诊断模式已关闭")

    def _diag_show(self, title: str, url: str, raw: str):
        """在日志区显示诊断信息"""
        self._log(f"\n{'='*40}")
        self._log(f"[诊断] {title}")
        self._log(f"URL: {url[:120]}")
        self._log(f"响应:\n{raw[:2000]}")
        self._log(f"{'='*40}\n")

    def _diag_wrap_refresh(self):
        """诊断模式下的刷新：检测外网，显示原始响应"""
        self._log("[诊断] 刷新 → 检测外网访问...")

        def _run():
            try:
                import urllib.request
                req = urllib.request.Request("http://www.baidu.com", headers={"User-Agent": "Mozilla/5.0"})
                resp = urllib.request.urlopen(req, timeout=4)
                content = resp.read(1000).decode("utf-8", errors="replace")
                resp.close()

                portal_kw = ["10.255.0.19", "Dr.COM", "请输入账号", "教职工请选择", "学生请选择"]
                is_portal = any(kw in content for kw in portal_kw)
                verdict = "被劫持 → 未登录" if is_portal else "真实网站 → 已登录"

                info = f"URL: http://www.baidu.com\n\n响应内容 (前300字节):\n{content}\n\n判断: {verdict}"
                self.after(0, lambda: self._diag_show("外网检测", "http://www.baidu.com", info))
            except Exception as e:
                info = f"请求失败: {e}"
                self.after(0, lambda: self._diag_show("外网检测", "http://www.baidu.com", info))

        threading.Thread(target=_run, daemon=True).start()

    def _diag_wrap_login(self):
        """诊断模式下的登录：发送登录请求，显示原始响应"""
        cfg = load_config()
        if not cfg.get("username") or not cfg.get("password"):
            messagebox.showwarning("提示", "请先在「配置」页填写账号和密码")
            self.tabview.set("配置")
            return

        self._log("[诊断] 登录 → 发送登录请求...")

        def _run():
            url = build_login_url(cfg["username"], cfg["password"], cfg["isp"], cfg["server"])
            result = send_login_request(url, cfg["server"])
            raw = result.get("raw", "")
            info = f"URL: {url}\n\n服务器响应:\n{raw[:2000]}"
            self.after(0, lambda: self._diag_show("登录请求", url, info))

        threading.Thread(target=_run, daemon=True).start()

    def _diag_wrap_logout(self):
        """诊断模式下的注销：发送注销请求，显示原始响应"""
        cfg = load_config()
        self._log("[诊断] 注销 → 发送注销请求...")

        def _run():
            url = build_logout_url(cfg["server"])
            result = send_logout_request(cfg["server"])
            raw = result.get("raw", "")
            info = f"URL: {url}\n\n服务器响应:\n{raw[:2000]}"
            self.after(0, lambda: self._diag_show("注销请求", url, info))

        threading.Thread(target=_run, daemon=True).start()

    def _auto_login_on_startup(self):
        """启动时尝试登录（有配置的话）"""
        cfg = load_config()
        if cfg.get("username") and cfg.get("password"):
            self._log("启动自动登录...")
            self._on_login()
        else:
            self._log("未配置账号，请在「配置」页填写")
