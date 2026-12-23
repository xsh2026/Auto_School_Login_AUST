"""
GitHub Releases 版本检查与更新包下载。

检查使用公开的 GitHub REST API，无需 token；未认证请求限制为每小时 60 次，
程序默认每天检查一次。更新包下载必须提供 Release 资产中的 SHA256 校验值。
"""

import hashlib
import http.client
import os
import re
import time
import warnings
from urllib.parse import urlsplit

import requests

GITHUB_REPO = "xsh2026/Auto_School_Login_AUST"
RELEASES_LATEST_API = (
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
RELEASE_ASSET_NAME = "AUST.exe"
UPDATE_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
REPO_PREFIX = f"https://github.com/{GITHUB_REPO}/"
MAX_UPDATE_ASSET_BYTES = 256 * 1024 * 1024
DOWNLOAD_TOTAL_TIMEOUT_SECONDS = 20 * 60
DOWNLOAD_MIN_SPEED_BPS = 40 * 1024
DOWNLOAD_SPEED_GRACE_SECONDS = 60
DOWNLOAD_MAX_ATTEMPTS = 4
DOWNLOAD_RETRY_DELAY_SECONDS = 1.2
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UPDATE_CHECK_RETRIES = 2
UPDATE_CHECK_RETRY_DELAY = 0.4


def _describe_request_error(exc):
    """Return a concise, user-facing description of a network/TLS failure."""
    text = str(exc or "")
    lowered = text.lower()
    if (isinstance(exc, requests.exceptions.SSLError)
            or "certificate verify failed" in lowered
            or "certificate_verify_failed" in lowered):
        reason = "TLS 握手失败"
        if "certificate verify failed" in lowered or "certificate_verify_failed" in lowered:
            reason = "证书校验失败"
        if "key too weak" in lowered:
            reason += "（证书密钥强度不足）"
        return f"{reason}；可能是校园网/代理临时干扰，请稍后重试"
    if isinstance(exc, requests.exceptions.Timeout) or "timed out" in lowered:
        return "连接超时"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "网络连接失败（可能是 DNS、链路或代理异常）"
    return text[:160]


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


def sanitize_last_update_check(value, now=None, max_future_seconds=300):
    """规范化上次检查时间；明显在未来的异常值（如测试/改时钟遗留）归零。"""
    try:
        timestamp = int(float(value or 0))
    except (TypeError, ValueError):
        return 0
    if timestamp <= 0:
        return 0
    current = time.time() if now is None else float(now)
    if timestamp > current + max(0.0, float(max_future_seconds)):
        return 0
    return timestamp


def update_check_delay_ms(last_check, now=None,
                          interval=UPDATE_CHECK_INTERVAL_SECONDS,
                          min_delay_ms=5000, max_future_seconds=300):
    """计算下一次自动检查更新的延迟，并限制在安全范围内。

    避免 ``last_update_check`` 被写成很远的未来时间时，Tk ``after`` 延迟溢出
    变成 1ms 空转（会导致后台占满一个 CPU 核心、界面卡死）。
    """
    current = time.time() if now is None else float(now)
    stamp = sanitize_last_update_check(
        last_check, now=current, max_future_seconds=max_future_seconds)
    minimum = max(0, int(min_delay_ms))
    if stamp <= 0:
        return minimum
    due_at = stamp + float(interval)
    if due_at <= current:
        return minimum
    cap = max(minimum, int(float(interval) * 1000))
    return max(minimum, min(cap, int(round((due_at - current) * 1000))))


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


def check_latest_release(current_version, timeout=8, api_url=RELEASES_LATEST_API,
                         retries=UPDATE_CHECK_RETRIES,
                         retry_delay=UPDATE_CHECK_RETRY_DELAY):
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
    response = None
    last_error = ""
    attempts = max(1, int(retries) + 1)
    for attempt in range(attempts):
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
                last_error = ""
                break
            except Exception as exc:
                last_error = _describe_request_error(exc)
                break
        except Exception as exc:
            last_error = _describe_request_error(exc)
            response = None
            if attempt + 1 < attempts:
                time.sleep(max(0.0, float(retry_delay)) * (attempt + 1))
                continue
            break
        status = getattr(response, "status_code", 0)
        if status == 200 or not (500 <= status < 600) or attempt + 1 >= attempts:
            break
        last_error = f"GitHub 返回 HTTP {status}"
        time.sleep(max(0.0, float(retry_delay)) * (attempt + 1))

    if response is None:
        if not last_error:
            last_error = "未知网络错误"
        suffix = f"（已重试 {attempts - 1} 次）" if attempts > 1 else ""
        return {"ok": False, "error": f"网络请求失败{suffix}: {last_error}"}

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
        "source": "github",
    }


def _is_local_http(url):
    try:
        parts = urlsplit(str(url or ""))
        return parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
    except Exception:
        return False


def check_update_feed(feed_url, current_version, timeout=8,
                      retries=UPDATE_CHECK_RETRIES,
                      retry_delay=UPDATE_CHECK_RETRY_DELAY):
    """Fetch the self-hosted update manifest (e.g. Aliyun ECS).

    The manifest is trusted only over HTTPS (localhost HTTP is allowed for
    local testing). Asset and release URLs must stay under the feed's directory
    on the same origin; the asset is always SHA256-verified before use.
    """
    feed_url = str(feed_url or "").strip()
    if not feed_url:
        return {"ok": False, "error": "未配置更新源", "source": "mirror"}
    parts = urlsplit(feed_url)
    if not (parts.scheme == "https" or _is_local_http(feed_url)):
        return {"ok": False, "error": "更新源必须使用 HTTPS", "source": "mirror"}
    headers = {
        "Accept": "application/json",
        "User-Agent": f"AUST-School-Login-Updater/{current_version}",
        "Cache-Control": "no-cache",
    }
    response = None
    last_error = ""
    attempts = max(1, int(retries) + 1)
    for attempt in range(attempts):
        try:
            response = requests.get(feed_url, headers=headers, timeout=timeout)
        except Exception as exc:
            last_error = _describe_request_error(exc)
            response = None
            if attempt + 1 < attempts:
                time.sleep(max(0.0, float(retry_delay)) * (attempt + 1))
                continue
            break
        status = getattr(response, "status_code", 0)
        if status == 200 or not (500 <= status < 600) or attempt + 1 >= attempts:
            break
        last_error = f"更新源返回 HTTP {status}"
        time.sleep(max(0.0, float(retry_delay)) * (attempt + 1))
    if response is None:
        suffix = f"（已重试 {attempts - 1} 次）" if attempts > 1 else ""
        return {
            "ok": False,
            "error": f"更新源请求失败{suffix}: {last_error or '未知网络错误'}",
            "source": "mirror",
        }
    status = getattr(response, "status_code", 0)
    if status != 200:
        return {
            "ok": False,
            "error": f"更新源返回 HTTP {status}",
            "source": "mirror",
        }
    try:
        data = response.json()
    except Exception:
        return {"ok": False, "error": "更新源返回内容无法解析", "source": "mirror"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "更新源返回格式异常", "source": "mirror"}

    raw_version = str(data.get("version") or "").strip()
    tag = str(data.get("tag") or "").strip()
    if not raw_version and tag:
        raw_version = tag[1:] if tag[:1] in ("v", "V") else tag
    latest = raw_version[1:] if raw_version[:1] in ("v", "V") else raw_version
    if not latest or parse_version(latest) is None:
        return {"ok": False, "error": "更新源版本号无法识别", "source": "mirror"}
    if parse_version(current_version) is None:
        return {
            "ok": False,
            "error": f"当前版本号无法识别: {current_version}",
            "source": "mirror",
        }
    if not tag:
        tag = f"v{latest}"

    asset_url = str(data.get("asset_url") or "").strip()
    asset_sha = normalize_sha256(data.get("asset_sha256") or data.get("sha256"))
    if not asset_url or not asset_sha:
        return {
            "ok": False,
            "error": "更新源缺少下载地址或 SHA256",
            "source": "mirror",
        }
    feed_parts = urlsplit(feed_url)
    asset_parts = urlsplit(asset_url)
    asset_scheme_ok = asset_parts.scheme == "https" or _is_local_http(asset_url)
    if not asset_scheme_ok:
        return {
            "ok": False,
            "error": "更新包地址必须使用 HTTPS",
            "source": "mirror",
        }
    base_dir = feed_parts.path.rsplit("/", 1)[0] + "/"
    if (asset_parts.scheme != feed_parts.scheme
            or asset_parts.netloc != feed_parts.netloc
            or not asset_parts.path.startswith(base_dir)):
        return {
            "ok": False,
            "error": "更新包地址必须与更新源同源且在更新源目录下",
            "source": "mirror",
        }
    allowed_prefix = f"{asset_parts.scheme}://{asset_parts.netloc}{base_dir}"

    release_url = str(data.get("release_url") or "").strip()
    rel_parts = urlsplit(release_url) if release_url else None
    if not (rel_parts and rel_parts.scheme == asset_parts.scheme
            and rel_parts.netloc == asset_parts.netloc
            and rel_parts.path.startswith(base_dir)):
        release_url = asset_url

    raw_size = data.get("asset_size")
    asset_size = raw_size if isinstance(raw_size, int) and raw_size > 0 else 0
    return {
        "ok": True,
        "current": str(current_version),
        "latest": latest,
        "tag": tag,
        "update_available": is_newer_version(latest, current_version),
        "release_url": release_url,
        "release_notes": str(data.get("notes") or data.get("body") or ""),
        "asset_url": asset_url,
        "asset_sha256": asset_sha,
        "asset_size": asset_size,
        "published_at": str(data.get("published_at") or ""),
        "tls_fallback": False,
        "source": "mirror",
        "feed_url": feed_url,
        "allowed_asset_prefix": allowed_prefix,
    }


def check_for_update(current_version, feed_url="", timeout=8):
    """Check self-hosted feed first, falling back to GitHub Releases."""
    feed_error = ""
    if str(feed_url or "").strip():
        mirror = check_update_feed(feed_url, current_version, timeout=timeout)
        if mirror.get("ok"):
            return mirror
        feed_error = str(mirror.get("error") or "更新源不可用")
    result = check_latest_release(current_version, timeout=timeout)
    if result.get("ok"):
        result["source"] = "github-fallback" if feed_error else "github"
        result["feed_error"] = feed_error
    else:
        result["source"] = "github"
        result["feed_error"] = feed_error
        if feed_error:
            result["error"] = (
                f"阿里云更新源不可用（{feed_error}）；"
                f"GitHub 兜底也失败（{result.get('error', '未知错误')}）")
    return result


def _parse_content_range(value):
    """Parse 'bytes 100-199/200' into (start, total); total may be 0."""
    match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", str(value or "").strip())
    if not match:
        return 0, 0
    total = 0 if match.group(3) == "*" else int(match.group(3))
    return int(match.group(1)), total


def _is_retryable_download_error(exc):
    """网络中断/半截读取可断点续传重试；校验、超时、磁盘等错误不重试。"""
    if isinstance(exc, TimeoutError):
        return False
    if isinstance(exc, (requests.exceptions.RequestException,
                        http.client.IncompleteRead, ConnectionError)):
        return True
    text = str(exc or "")
    return any(marker in text for marker in (
        "IncompleteRead", "Connection broken", "Connection aborted",
        "Connection reset", "ConnectionResetError", "RemoteDisconnected",
        "Read timed out", "ChunkedEncodingError"))


def _friendly_download_error(exc):
    if isinstance(exc, requests.exceptions.Timeout):
        return "下载超时：网络较慢或连接中断"
    if _is_retryable_download_error(exc):
        return "下载中断：网络连接不稳定，更新包未完整下载"
    return str(exc or "下载失败")


def download_update_asset(asset_url, dest_path, expected_sha256, timeout=60,
                          progress_cb=None, chunk_size=64 * 1024,
                          allow_tls_fallback=True, allowed_prefixes=None,
                          total_timeout=DOWNLOAD_TOTAL_TIMEOUT_SECONDS,
                          min_speed_bps=DOWNLOAD_MIN_SPEED_BPS,
                          speed_grace_seconds=DOWNLOAD_SPEED_GRACE_SECONDS,
                          max_attempts=DOWNLOAD_MAX_ATTEMPTS,
                          retry_delay=DOWNLOAD_RETRY_DELAY_SECONDS):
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
    if allowed_prefixes is None:
        allowed_prefixes = (REPO_PREFIX + "releases/download/",)
    elif isinstance(allowed_prefixes, str):
        allowed_prefixes = (allowed_prefixes,)
    url_scheme_ok = url.startswith("https://") or _is_local_http(url)
    if not url_scheme_ok or not any(url.startswith(p) for p in allowed_prefixes):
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
    started = time.monotonic()
    tls_fallback = False
    attempts = max(1, int(max_attempts or 1))

    def _cleanup_part():
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass

    for attempt in range(attempts):
        response = None
        try:
            resume_from = 0
            try:
                if os.path.exists(part_path):
                    resume_from = os.path.getsize(part_path)
            except OSError:
                resume_from = 0
            attempt_headers = dict(headers)
            if resume_from > 0:
                attempt_headers["Range"] = f"bytes={resume_from}-"
            try:
                response = requests.get(
                    url, headers=attempt_headers, timeout=timeout,
                    stream=True, verify=True)
            except requests.exceptions.SSLError:
                if not allow_tls_fallback:
                    raise ValueError("下载时 HTTPS 证书校验失败")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    response = requests.get(
                        url, headers=attempt_headers, timeout=timeout,
                        stream=True, verify=False)
                tls_fallback = True

            status = getattr(response, "status_code", 0)
            if status not in (200, 206):
                raise ValueError(f"下载失败：服务器返回 HTTP {status}")
            response_headers = getattr(response, "headers", {}) or {}
            content_range = str(response_headers.get("Content-Range") or "")
            range_start, range_total = _parse_content_range(content_range)
            if status == 206 and resume_from > 0:
                if range_start != resume_from:
                    raise ValueError("服务器返回了异常的断点续传范围")
            if status == 200:
                # 服务器不支持/忽略了 Range：从头重下
                resume_from = 0

            if resume_from > 0:
                digest = hashlib.sha256()
                try:
                    with open(part_path, "rb") as existing:
                        for block in iter(lambda: existing.read(1024 * 1024), b""):
                            digest.update(block)
                except OSError:
                    _cleanup_part()
                    resume_from = 0
                    digest = hashlib.sha256()
                    mode = "wb"
                else:
                    mode = "ab"
                size = resume_from
            else:
                digest = hashlib.sha256()
                size = 0
                mode = "wb"

            try:
                content_length = int(response_headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                content_length = 0
            if status == 206:
                total = range_total or (resume_from + content_length)
            else:
                total = content_length

            with open(part_path, mode) as output:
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
                    elapsed = max(0.001, time.monotonic() - started)
                    if total_timeout and elapsed > float(total_timeout):
                        raise TimeoutError(
                            f"下载超时（超过 {int(float(total_timeout))} 秒），"
                            "已中止自动更新")
                    if (min_speed_bps and speed_grace_seconds is not None
                            and elapsed >= float(speed_grace_seconds)
                            and (size / elapsed) < float(min_speed_bps)):
                        raise TimeoutError(
                            f"下载速度过慢（约 {size / elapsed / 1024:.1f} KB/s），"
                            "已中止自动更新")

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
                "attempts": attempt + 1,
            }
        except Exception as exc:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
                response = None
            if not _is_retryable_download_error(exc):
                _cleanup_part()
                return {"ok": False, "error": _friendly_download_error(exc)}
            if attempt + 1 >= attempts:
                _cleanup_part()
                friendly = _friendly_download_error(exc)
                if "下载中断" in friendly:
                    friendly = (
                        f"下载中断：网络连接不稳定，自动重试 "
                        f"{attempts - 1} 次后仍未完成")
                elif "下载超时" in friendly:
                    friendly = (
                        f"下载超时：网络较慢或连接中断（已重试 "
                        f"{attempts - 1} 次）")
                return {"ok": False, "error": friendly}
            if retry_delay:
                time.sleep(float(retry_delay))
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
