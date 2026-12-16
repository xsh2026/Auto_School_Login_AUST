# 更新记录

本项目版本号定义在 `src/version.py`（`APP_VERSION`），GitHub Release tag 使用 `vX.Y.Z` 格式，两者保持同步。

## [2.4.1] - 2026-12-16

### 修复
- 阿里云更新源 `release_url` 改为指向 `releases/vX.Y.Z/index.html`（Next.js 静态目录不会自动索引，原目录地址会 308 重定向到 404）
- `publish_mirror.py` 同步修正，并输出 `release_url` 便于核对
- `docs/ALIYUN_MIRROR.md` 更新清单示例与说明

### 验证与部署
- 阿里云更新源已部署到 `https://www.xushuhe.com/aust/`：
  - `latest.json` 可访问
  - `releases/v2.4.0/AUST.exe` 可下载（本机实测约 1.4MB/s，25.5 秒下载 38MB）
- 单元测试：`57 passed, 10 subtests passed`
- 本版本对应 Git tag `v2.4.1`

## [2.4.0] - 2026-12-16

### 新增
- **阿里云更新源（主源）+ GitHub 兜底**
  - 默认更新源：`https://www.xushuhe.com/aust/latest.json`
  - 程序优先读取阿里云更新清单（版本、更新说明、SHA256、下载地址），大文件从阿里云下载
  - 阿里云超时/404/格式错误时自动回退 GitHub Releases API，不阻断更新
  - 清单与更新包地址限制为 HTTPS、同源、更新源目录下；更新包强制校验 SHA256
  - 新增配置项 `update_feed_url`（默认阿里云清单；留空则只用 GitHub）
- **慢速下载保护**
  - 下载总超时 20 分钟；开始 60 秒后若平均速度低于 40KB/s，自动中止并提示改用下载页
  - 仍保留 SHA256 强制校验、下载失败回退手动下载页面
- **发布工具与部署文档**
  - 新增 `publish_mirror.py`：生成 `latest.json`、`releases/vX.Y.Z/AUST.exe`、SHA256SUMS、下载页
  - 新增 `docs/ALIYUN_MIRROR.md`：Next.js `public/aust/` 部署、上传顺序、验证与回滚说明

### 验证
- 单元测试：`57 passed, 10 subtests passed`
- 新增阿里云清单解析/同源限制/HTTPS 限制/GitHub 回退、镜像下载前缀、低速中止等测试
- 本地 mock 更新源验证了完整 UI 链路：拉清单 → 新版本提示 → 镜像下载 → SHA256 → 准备 helper
- 此前已验证过的 helper 替换/回滚/重启/清理逻辑保持不变

### 升级说明
- v2.3.1 及更早版本第一次升级到 v2.4.0 仍需通过 GitHub 或手动/镜像下载一次；从 v2.4.0 起默认使用阿里云更新源
- 部署阿里云更新源后，确认 `https://www.xushuhe.com/aust/latest.json` 可访问

## [2.3.1] - 2026-12-16

### 新增
- **自动更新体验版 / 启动提示**
  - 启动日志显示当前版本号，便于升级后确认
  - 打包版启动时若发现同目录 `AUST.exe.bak`，日志提示旧版备份位置与手动回滚方法
- 用于验证 v2.3.0 → v2.3.1 的完整自动更新流程（检查 → 下载 → 校验 → 退出旧版 → 备份替换 → 重启）

### 验证
- 单元测试：`50 passed, 10 subtests passed`
- 自动更新替换/回滚/清理由 `src/core/self_update.py` 测试覆盖
- 本版本对应 Git tag `v2.3.1`

## [2.3.0] - 2026-12-16

### 新增
- **自动更新（第二阶段）**
  - 发现新版本后可直接“立即下载并自动更新”，不再只打开浏览器
  - 从 GitHub Release 下载 `AUST.exe`，强制校验 Release 资产 SHA256
  - 通过同目录 helper 进程（`AUST.exe --apply-update`）等待旧版退出后替换程序，避免新旧版本重叠运行
  - 旧版备份为 `AUST.exe.bak`，替换或启动失败时自动恢复旧版并重新启动
  - 替换成功后自动启动新版本；`config.json`、快捷方式和开机自启路径保持不变
  - 新版本启动后自动清理 helper/payload/日志遗留文件，保留 `.bak` 供手动回滚
  - 程序目录不可写、源码运行、Release 缺少 SHA256 等情况下回退为打开下载页面
  - 下载/替换过程中界面显示“更新中...”，并记录进度和结果日志
- **旧实例保护**
  - 运行实例写入版本标记（`%LOCALAPPDATA%\AUST_School_Login\instance.json`）
  - 启动时若发现运行中的是旧版本/无标记旧实例，明确提示先退出旧版本，不再静默激活旧窗口
  - 同版本实例仍按原有单实例逻辑恢复窗口
- 新增 `src/core/self_update.py`（helper/备份/回滚/清理）及对应离线测试
- 下载器 `download_update_asset`：URL 白名单、SHA256 强制校验、`.part` 原子写入、TLS 降级说明

### 升级说明
- v2.2.0 及更早版本没有自动替换能力，需要**手动下载一次 v2.3.0**；从 v2.3.0 起可自动检查并一键更新后续版本
- 手动升级建议：退出旧版 → 新 `AUST.exe` 放到旧目录 → 启动确认版本号；不要同时保留多处自启
- 自动更新只替换当前运行的 exe（同路径），不会删除其他目录中的旧副本；请自行只保留一份
- 源码方式运行（`python main.py`）不支持自动替换，会提示打开下载页

### 验证
- 单元测试：`50 passed, 10 subtests passed`
- 覆盖下载校验/失败清理/TLS 降级、helper 备份替换/回滚/超时、遗留清理、实例标记
- 本地 mock 验证来源为源码时打开下载页、冻结版自动下载→准备 helper→退出、下载失败回退手动下载
- 未在测试中发送真实登录/注销请求

## [2.2.0] - 2026-12-16

### 新增
- **版本更新检查（第一阶段）**
  - 配置页底部显示当前版本号 `v2.2.0`
  - 新增「检查更新」按钮：查询 GitHub 最新 Release 并与当前版本做数字比较
  - 新增「自动检查更新」开关，默认开启；每天最多自动检查一次，结果记录在 `last_update_check`
  - 发现新版本时显示更新说明，可打开下载页、跳过该版本或稍后提醒
  - 隐藏到托盘时通过托盘通知提醒，恢复主界面后再弹窗；托盘菜单新增「检查更新」
  - 自动检查失败时静默写日志，手动检查失败时弹窗提示
  - Release 页面/下载链接白名单校验，只接受本仓库 GitHub 地址
  - 当本机网络/加速器替换 HTTPS 证书时，降级读取版本信息（第一阶段不下载、不执行文件）
  - 新增配置项：`auto_check_updates`、`last_update_check`、`skipped_update_version`

### 版本控制
- 新增 `src/version.py` 统一维护应用版本号
- 新增 `src/core/updater.py`、`tests/test_offline.py` 中的更新检查测试
- 本版本对应 Git tag `v2.2.0`

### 验证
- 单元测试：`38 passed, 10 subtests passed`
- 本地 mock 验证：手动检查新版本/已是最新/失败、跳过版本、自动启动检查、隐藏时托盘通知、恢复后提示、遵守跳过版本
- 未在测试中发送真实登录/注销请求

> 第一阶段只做检查、提示和打开下载页，不自动下载或替换 exe；下载校验与重启替换将在后续版本实现。

## [2.1.0] - 2026-12-16

### 新增
- 战术 HUD 双主题（深色 / 暖白）、启动动画、活动进度条与阶段提示
- 官方 ePortal 完整登录/注销参数、动态页面配置、多运营商与访问校内资源（免费）
- 幽灵会话检测与自动强制重连
- 后台持续监测：断线自动登录、退避重试、自定义检测间隔（5–3600 秒）、自定义监测时段（支持跨午夜）
- 手动注销暂停、外部注销保护（键鼠活动启发式）、非校园网保护
- 系统托盘隐藏与恢复、关闭窗口时最小化、开机隐藏到托盘、单实例
- 隐藏到托盘后暂停 60fps 动画，降低后台 CPU 占用
- 新增配置项：`background_monitor`、监测时段、`monitor_manual_logout_guard`、`minimize_on_close`、`monitor_interval_seconds` 等

### 验证
- 单元测试：`31 passed, 10 subtests passed`
- 发布资产：`AUST.exe`（Windows 便携版）、源码包、使用说明

## [2.0.0] - 2026-07-23

- 初始公开版本：PowerShell 脚本迁移到 Python 图形界面，支持配置账号、运营商与一键登录/注销、开机自启与静默重试。
