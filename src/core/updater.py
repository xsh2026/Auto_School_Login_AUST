"""
GitHub Releases 版本检查（第一阶段：只检查与提示，不自动下载/替换程序）。

使用公开的 GitHub REST API，无需 token；未认证请求限制为每小时 60 次，
程序默认每天检查一次，完全足够。
"""

import warnings

import requests

GITHUB_REPO = "xsh2026/Auto_School_Login_AUST"
RELEASES_LATEST_API = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
RELEASE_ASSET_NAME = "AUST.exe"
UPDATE_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
REPO_PREFIX = f"https://github.com/{GITHUB_REPO}/"


def parse_version(value):
    """Parse 'v2.10.1' / '2.10.1' into a comparable integer tuple."""
    if value is None:
        return None
    text = str(value).strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    text = text.split("+", 1)[0].split("-", 1)[0]
    parts = text.split(".")
    if not parts or any(not part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def is_newer_version(remote_version, current_version):
    """Return True only when remote_version is a higher semantic version."""
    remote = parse_version(remote_version)
    current = parse_version(current_version)
    if remote is None or current is None:
        return False
    length = max(len(remote), len(current))
    remote += (0,) * (length - len(remote))
    current += (0,) * (length - len(current))
    return remote > current


def check_latest_release(current_version, timeout=8, api_url=RELEASES_LATEST_API):
    """Query GitHub's latest release and compare it with current_version.

    Returns a dict:
      ok                 -> whether the check itself succeeded
      error              -> error text when ok is False
      current / latest   -> version strings
      tag                -> release tag, e.g. 'v2.2.0'
      update_available   -> bool
      release_url / release_notes / asset_url / published_at
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"AUST-School-Login-Updater/{current_version}",
    }
    tls_fallback = False
    try:
        response = requests.get(
            api_url, headers=headers, timeout=timeout, verify=True)
    except requests.exceptions.SSLError:
        # 某些校园网/网络加速器（如 FastGithub）会替换 HTTPS 证书。
        # 第一阶段只读取版本信息并打开官方 GitHub 页面，不下载/执行文件；
        # 降级读取时仍会限定页面链接必须是本仓库的 GitHub Release。
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                response = requests.get(
                    api_url, headers=headers, timeout=timeout, verify=False)
            tls_fallback = True
        except Exception as exc:
            return {"ok": False, "error": f"网络请求失败: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"网络请求失败: {exc}"}

    status = getattr(response, "status_code", 0)
    if status != 200:
        return {"ok": False, "error": f"GitHub 返回 HTTP {status}"}
    try:
        data = response.json()
    except Exception:
        return {"ok": False, "error": "GitHub 返回内容无法解析"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "GitHub 返回格式异常"}

    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return {"ok": False, "error": "未找到最新版本标签"}
    latest = tag[1:] if tag[:1] in ("v", "V") else tag
    if parse_version(latest) is None:
        return {"ok": False, "error": f"版本标签无法识别: {tag}"}
    if parse_version(current_version) is None:
        return {"ok": False, "error": f"当前版本号无法识别: {current_version}"}

    asset_url = ""
    assets = data.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            if name.lower() == RELEASE_ASSET_NAME.lower():
                asset_url = str(asset.get("browser_download_url") or "")
                break
    if asset_url and not asset_url.startswith(REPO_PREFIX + "releases/download/"):
        asset_url = ""

    release_url = str(data.get("html_url") or "")
    if not release_url.startswith(REPO_PREFIX + "releases/"):
        release_url = RELEASES_PAGE

    return {
        "ok": True,
        "current": str(current_version),
        "latest": latest,
        "tag": tag,
        "update_available": is_newer_version(latest, current_version),
        "release_url": release_url,
        "release_notes": str(data.get("body") or ""),
        "asset_url": asset_url,
        "published_at": str(data.get("published_at") or ""),
        "tls_fallback": tls_fallback,
    }
