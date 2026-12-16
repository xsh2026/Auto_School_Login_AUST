"""
GitHub Releases 版本检查与更新包下载。

检查使用公开的 GitHub REST API，无需 token；未认证请求限制为每小时 60 次，
程序默认每天检查一次。更新包下载必须提供 Release 资产中的 SHA256 校验值。
"""

import hashlib
import os
import re
import warnings

import requests

GITHUB_REPO = "xsh2026/Auto_School_Login_AUST"
RELEASES_LATEST_API = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
RELEASE_ASSET_NAME = "AUST.exe"
UPDATE_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
REPO_PREFIX = f"https://github.com/{GITHUB_REPO}/"
MAX_UPDATE_ASSET_BYTES = 256 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def normalize_sha256(value):
    """Return a lowercase 64-char hex SHA256 from 'sha256:...' or plain hex."""
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text[len("sha256:"):]
    return text if _SHA256_RE.match(text) else ""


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
      release_url / release_notes / asset_url / asset_sha256 / asset_size /
      published_at / tls_fallback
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
    asset_digest = ""
    asset_size = 0
    assets = data.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            if name.lower() == RELEASE_ASSET_NAME.lower():
                asset_url = str(asset.get("browser_download_url") or "")
                asset_digest = str(asset.get("digest") or "")
                raw_size = asset.get("size")
                asset_size = raw_size if isinstance(raw_size, int) and raw_size > 0 else 0
                break
    if asset_url and not asset_url.startswith(REPO_PREFIX + "releases/download/"):
        asset_url = ""
        asset_digest = ""
        asset_size = 0
    asset_sha256 = normalize_sha256(asset_digest) if asset_url else ""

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
        "asset_digest": asset_digest,
        "asset_sha256": asset_sha256,
        "asset_size": asset_size,
        "published_at": str(data.get("published_at") or ""),
        "tls_fallback": tls_fallback,
    }


def download_update_asset(asset_url, dest_path, expected_sha256, timeout=60,
                          progress_cb=None, chunk_size=64 * 1024,
                          allow_tls_fallback=True):
    """Download a release asset to dest_path and verify its SHA256.

    The download URL must point at this repository's GitHub Release assets and
    expected_sha256 must be a valid 64-char hex digest (from GitHub's release
    asset metadata). A `.part` file is used so a failed download never leaves a
    half-written executable at dest_path.

    Returns {"ok", "path", "sha256", "size", "tls_fallback"} or {"ok": False,
    "error"}.
    """
    expected = normalize_sha256(expected_sha256)
    if not expected:
        return {"ok": False, "error": "缺少有效的 SHA256 校验值，无法自动更新"}
    url = str(asset_url or "")
    if not url.startswith(REPO_PREFIX + "releases/download/"):
        return {"ok": False, "error": "更新包下载地址不在允许范围"}

    dest_path = os.path.abspath(dest_path)
    part_path = dest_path + ".part"
    try:
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        if os.path.exists(part_path):
            os.remove(part_path)
    except OSError as exc:
        return {"ok": False, "error": f"无法准备更新目录: {exc}"}

    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": "AUST-School-Login-Updater",
    }
    response = None
    tls_fallback = False
    try:
        try:
            response = requests.get(
                url, headers=headers, timeout=timeout, stream=True, verify=True)
        except requests.exceptions.SSLError:
            if not allow_tls_fallback:
                return {"ok": False, "error": "下载时 HTTPS 证书校验失败"}
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                response = requests.get(
                    url, headers=headers, timeout=timeout, stream=True,
                    verify=False)
            tls_fallback = True

        status = getattr(response, "status_code", 0)
        if status != 200:
            return {"ok": False, "error": f"下载失败：GitHub 返回 HTTP {status}"}
        try:
            total = int((getattr(response, "headers", {}) or {}).get(
                "Content-Length") or 0)
        except (TypeError, ValueError):
            total = 0

        digest = hashlib.sha256()
        size = 0
        with open(part_path, "wb") as output:
            for chunk in response.iter_content(chunk_size=chunk_size):
                if not chunk:
                    continue
                size += len(chunk)
                if size > MAX_UPDATE_ASSET_BYTES:
                    raise ValueError("更新包超过允许大小")
                digest.update(chunk)
                output.write(chunk)
                if progress_cb is not None:
                    try:
                        progress_cb(size, total)
                    except Exception:
                        pass

        actual = digest.hexdigest()
        if actual != expected:
            raise ValueError(
                f"SHA256 校验失败（期望 {expected[:12]}…，实际 {actual[:12]}…）")
        os.replace(part_path, dest_path)
        return {
            "ok": True,
            "path": dest_path,
            "sha256": actual,
            "size": size,
            "tls_fallback": tls_fallback,
        }
    except Exception as exc:
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass
        return {"ok": False, "error": str(exc)}
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
