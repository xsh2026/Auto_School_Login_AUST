# AUST 校园网自动登录工具

安徽理工大学（AUST）校园网 Dr.COM 认证自动登录桌面软件。

支持配置账号、密码、运营商，一键登录/注销校园网。

![Python](https://img.shields.io/badge/python-3.8%2B-blue)
![CustomTkinter](https://img.shields.io/badge/customtkinter-5.2%2B-green)

---

## 功能

- **可视化配置** — 图形界面填写账号、密码、运营商，不再需要改脚本
- **多运营商支持** — 支持中国电信 / 中国联通 / 中国移动 / 校园网
- **一键登录/注销** — 大按钮操作，状态实时显示
- **运行日志** — 记录每次操作的结果和错误信息
- **开机自启** — 可选开机自动登录，支持 Windows / macOS / Linux ✓
- **打包分发** — 用 PyInstaller 打包成单个可执行文件，无需 Python 环境
- **跨平台** — 核心功能 Windows / macOS / Linux 通用，仅在 AUST 校园网环境下使用

## 截图

> TODO: 添加运行截图

## 快速开始

### 方式一：直接运行（需 Python 环境）

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 运行
python main.py
```

### 方式二：直接使用打包好的可执行文件（推荐给普通用户）

去 [Releases](https://github.com/xsh2026/Auto_School_Login_AUST/releases) 页面下载对应平台的单文件，**无需安装 Python**，双击即用：

| 平台 | 文件 | 
|------|------|
| Windows | `AUST校园网自动登录.exe` |
| macOS | `AUST校园网自动登录` |
| Linux | `AUST校园网自动登录` |

### 方式三：自己打包（给开发者）

如果你想自己构建可执行文件发给别人，在本机跑一次即可：

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 打包（产物在 dist/ 目录下）
python build.py
```

> **注意**: PyInstaller 只能在当前平台构建当前平台的产物。Windows 上打不出 Mac 的包，反之亦然。分发到其他平台需在对应系统上构建。

## 使用说明

1. 首次运行，在配置页面填写：
   - **账号** — 校园网账号（学号）
   - **密码** — 校园网密码
   - **运营商** — 选择你的运营商（电信/联通/移动/校园网）
     - 电信账号会在后台自动加 `@aust` 后缀
   - **服务器** — 认证服务器地址，默认 `10.255.0.19`，一般不需要改
2. 点击 **保存配置**
3. 回到主页，点击 **一键登录**
4. 状态栏和日志区会显示登录结果

## 项目结构

```
Auto_School_Login_AUST/
├── main.py                  # 程序入口
├── requirements.txt         # Python 依赖
├── build.py                 # PyInstaller 打包脚本
├── config.json              # 用户配置（运行时生成，不提交到 git）
├── src/
│   ├── __init__.py
│   ├── core/
│   │   ├── __init__.py
│   │   ├── login.py         # Dr.COM 登录协议实现
│   │   └── config.py        # 配置读写
│   ├── ui/
│   │   ├── __init__.py
│   │   └── main_window.py   # 主窗口（含登录页和配置页）
│   └── assets/
│       └── icon.ico         # 程序图标（可替换）
└── README.md
```

## 技术栈

- **Python 3.8+**
- [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) — 现代化 UI 框架
- [Requests](https://requests.readthedocs.io/) — HTTP 请求

## 常见问题

**Q: 登录失败，提示"无法连接到认证服务器"**
A: 检查是否已连接校园网 WiFi，或尝试修改服务器地址。

**Q: 密码会明文保存吗？**
A: 是的，密码会明文保存在同目录下的 `config.json` 中。请勿将包含密码的配置文件分享给他人。

**Q: 如何在多台电脑上使用？**
A: 在每台电脑上安装 Python 并运行 `python main.py`，或者用 `python build.py` 打包后在对应平台运行。打包产物与平台绑定，Mac/Linux/Windows 需各自构建。

**Q: Mac / Linux 能用吗？**
A: 可以！核心登录功能完全跨平台，开机自启也支持 macOS（LaunchAgent）和 Linux（autostart .desktop）。

**Q: 如何修改程序图标？**
A: 将图标文件放到 `src/assets/`：
- Windows: `icon.ico`
- macOS: `icon.icns`
- Linux: 图标通过 `.desktop` 文件配置

## 协议

MIT License — 欢迎 fork 和二次开发。

## 致谢

- 原 PowerShell 脚本作者：安理工25徐书和
- Dr.COM 认证协议分析参考了社区开源项目
