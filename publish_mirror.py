"""
生成阿里云更新源（Next.js 站点 public/aust/）所需的静态文件。

输出结构（默认 dist/mirror/aust/）：
  latest.json
  releases/vX.Y.Z/AUST.exe
  releases/vX.Y.Z/SHA256SUMS.txt
  releases/vX.Y.Z/index.html

用法示例：
  python publish_mirror.py --version 2.4.0 --notes-file release_notes.md

生成后，把整个 aust/ 目录内容上传到 Next.js 站点的 public/aust/，
使以下地址可访问：
  https://www.xushuhe.com/aust/latest.json
  https://www.xushuhe.com/aust/releases/v2.4.0/AUST.exe

注意：先上传 releases/ 下的文件，最后再替换 latest.json，避免用户拿到
尚未上传完成的更新包地址。
"""

import argparse
import hashlib
import html
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from src.version import APP_VERSION

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_EXE = SCRIPT_DIR / "dist" / "AUST校园网自动登录.exe"
DEFAULT_BASE_URL = "https://www.xushuhe.com/aust/"
DEFAULT_OUTPUT = SCRIPT_DIR / "dist" / "mirror" / "aust"


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_page(version, tag, notes, asset_name, sha256, size):
    body = html.escape(notes.strip()) if notes.strip() else "（无更新说明）"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AUST 校园网自动登录 {html.escape(tag)}</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:760px;margin:40px auto;padding:0 20px;line-height:1.7;color:#1f2937}}
a.btn{{display:inline-block;padding:10px 18px;background:#1f2937;color:#fff;text-decoration:none;border-radius:6px}}
code{{background:#f3f4f6;padding:2px 6px;border-radius:4px;word-break:break-all}}
pre{{white-space:pre-wrap;background:#f9fafb;border:1px solid #e5e7eb;padding:14px;border-radius:6px}}
</style>
</head>
<body>
<h1>AUST 校园网自动登录 {html.escape(tag)}</h1>
<p><a class="btn" href="./{html.escape(asset_name)}">下载 {html.escape(asset_name)}（{size / (1024 * 1024):.1f} MB）</a></p>
<p>SHA256：<code>{html.escape(sha256)}</code></p>
<h2>更新说明</h2>
<pre>{body}</pre>
<p>本页面由阿里云更新源提供；程序会自动校验下载文件的 SHA256。</p>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="生成阿里云更新源静态文件")
    parser.add_argument("--version", default=APP_VERSION,
                        help=f"版本号，默认 {APP_VERSION}")
    parser.add_argument("--exe", default=str(DEFAULT_EXE),
                        help="Windows 单文件 exe 路径")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL,
                        help="阿里云更新源根地址（以 / 结尾）")
    parser.add_argument("--notes", default="", help="更新说明文本")
    parser.add_argument("--notes-file", default="", help="从文件读取更新说明")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="输出目录")
    args = parser.parse_args()

    version = str(args.version).strip().lstrip("vV")
    if not version:
        raise SystemExit("版本号不能为空")
    tag = f"v{version}"
    exe = Path(args.exe).resolve()
    if not exe.is_file():
        raise SystemExit(f"找不到程序文件: {exe}")
    base_url = str(args.base_url).strip()
    if not base_url.endswith("/"):
        base_url += "/"
    if not base_url.startswith("https://") and not base_url.startswith("http://127.0.0.1"):
        raise SystemExit("更新源必须是 HTTPS 地址")

    notes = str(args.notes or "")
    if args.notes_file:
        notes = Path(args.notes_file).read_text(encoding="utf-8")
    notes = notes.strip()

    out = Path(args.output).resolve()
    release_dir = out / "releases" / tag
    release_dir.mkdir(parents=True, exist_ok=True)
    asset_name = "AUST.exe"
    asset_path = release_dir / asset_name
    shutil.copy2(exe, asset_path)

    sha = sha256_file(asset_path)
    size = asset_path.stat().st_size
    asset_url = f"{base_url}releases/{tag}/{asset_name}"
    # Next.js public/ 下目录不会自动作为 index 页面；使用明确的 index.html 路径，
    # 避免浏览器打开 /releases/vX.Y.Z/ 时被 308 重定向到 404。
    release_url = f"{base_url}releases/{tag}/index.html"
    published_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    (release_dir / "index.html").write_text(
        release_page(version, tag, notes, asset_name, sha, size),
        encoding="utf-8")
    (release_dir / "SHA256SUMS.txt").write_text(
        f"{sha}  {asset_name}\n", encoding="utf-8")
    (out / "SHA256SUMS.txt").write_text(
        f"{sha}  releases/{tag}/{asset_name}\n", encoding="utf-8")

    manifest = {
        "schema": 1,
        "version": version,
        "tag": tag,
        "published_at": published_at,
        "release_url": release_url,
        "notes": notes,
        "asset_url": asset_url,
        "asset_sha256": sha,
        "asset_size": size,
    }
    (out / "latest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")

    print(f"更新源已生成: {out}")
    print(f"  latest.json")
    print(f"  releases/{tag}/{asset_name} ({size / (1024 * 1024):.2f} MB)")
    print(f"  releases/{tag}/index.html")
    print(f"  SHA256: {sha}")
    print(f"  asset_url: {asset_url}")
    print(f"  release_url: {release_url}")
    print("\n上传顺序：先上传 releases/ 下的文件，最后替换 latest.json。")
    print("目标（Next.js 站点）：<站点目录>/public/aust/")
    print(f"验证：{base_url}latest.json")


if __name__ == "__main__":
    main()
