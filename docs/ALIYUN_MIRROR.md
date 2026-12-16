# 阿里云更新源部署说明（www.xushuhe.com）

程序默认更新源：

- 版本清单：`https://www.xushuhe.com/aust/latest.json`
- 更新包：`https://www.xushuhe.com/aust/releases/vX.Y.Z/AUST.exe`

程序优先读取阿里云更新源；如果阿里云不可用，自动回退到 GitHub Releases。
更新包始终强制校验清单里的 SHA256，校验失败不会替换程序。

## 一、生成静态文件

每次发布新版本、完成 `build.py` 和 GitHub Release 后，在项目根目录执行：

```powershell
python publish_mirror.py --version 2.4.0 --notes-file RELEASE_NOTES.md
```

默认生成到 `dist/mirror/aust/`：

```text
dist/mirror/aust/
├── latest.json
├── SHA256SUMS.txt
└── releases/
    └── v2.4.0/
        ├── AUST.exe
        ├── SHA256SUMS.txt
        └── index.html
```

也可以直接用发行说明作为 `--notes-file`（纯文本/Markdown 均可，`index.html` 会转义显示）。

## 二、上传到服务器

站点是 Next.js；把 `dist/mirror/aust/` 整个目录放到站点的 `public/aust/`。
最终对外 URL 对齐为：

- `https://www.xushuhe.com/aust/latest.json`
- `https://www.xushuhe.com/aust/releases/v2.4.0/AUST.exe`

注意事项：

1. **先上传 `releases/vX.Y.Z/` 下的 exe、SHA256SUMS、index.html**；
2. 最后再替换 `latest.json`，避免用户拿到还没上传完的更新包地址；
3. **Next.js 会缓存 public 文件列表**：新增 `public/aust/` 后必须重启站点进程，否则新文件会返回 404。  
   例如本站使用 PM2 运行 `mistdew`，上传完成后执行：
   ```powershell
   pm2 restart mistdew
   ```
   等待几秒后验证 URL。之后每次发布新版本目录同样需要重启（或在部署流程中重启）；
   如果使用 standalone/静态导出/容器，请确认对应运行目录下的 `public/aust/`；
4. 不需要重启程序；`latest.json` 不要设置长缓存（建议 `Cache-Control: no-cache` 或很短）。
5. 证书已由站点现有 ZeroSSL 覆盖 `www.xushuhe.com`，无需额外配置。

## 三、清单格式（latest.json）

```json
{
  "schema": 1,
  "version": "2.4.0",
  "tag": "v2.4.0",
  "published_at": "2026-12-16T10:00:00Z",
  "release_url": "https://www.xushuhe.com/aust/releases/v2.4.0/index.html",
  "notes": "更新说明文本",
  "asset_url": "https://www.xushuhe.com/aust/releases/v2.4.0/AUST.exe",
  "asset_sha256": "64位十六进制SHA256",
  "asset_size": 38342910
}
```

安全限制：

- 更新源必须是 HTTPS（仅 `127.0.0.1/localhost` 可用于本地测试）；
- `asset_url` 必须与 `latest.json` 同源，且位于其所在目录下（`/aust/`）；
- `asset_sha256` 必填，缺失则不会自动更新；
- `release_url` 也限制同源；打开下载页时不会跳到其他域名。Next.js 静态目录不会自动索引，所以发布脚本把 `release_url` 指向 `.../index.html`（不要写成 `.../v2.4.0/`，否则会 308 重定向到 404）。

## 四、程序侧配置

`config.json` 新增字段：

| 字段 | 说明 | 默认 |
| --- | --- | --- |
| `update_feed_url` | 阿里云更新源清单地址；留空则只用 GitHub | `https://www.xushuhe.com/aust/latest.json` |

程序检查顺序：

1. 有 `update_feed_url` 时请求阿里云 `latest.json`；
2. 成功则按清单里的版本、SHA256、下载地址更新；
3. 阿里云失败（超时、404、格式错误等）则回退 GitHub Releases API；
4. 更新包优先从阿里云清单的 `asset_url` 下载；不存在时回退 GitHub 资产；
5. 下载超过 20 分钟或平均速度低于 40KB/s（前 60 秒后开始判断）会中止并提示手动下载，避免慢速连接无限挂起。

## 五、验证步骤

在服务器上放置文件后，从本机执行：

```powershell
curl.exe -sS https://www.xushuhe.com/aust/latest.json
curl.exe -sS -I https://www.xushuhe.com/aust/releases/v2.4.0/AUST.exe
```

然后打开程序（v2.4.0 及以上）→ 配置页 → 检查更新，日志应出现
`检查更新：使用阿里云更新源`；如果出现“已回退 GitHub”，说明清单或
exe 地址尚未部署好。

## 六、回滚

阿里云更新源保留历史版本目录。需要回退时：

- 把 `latest.json` 改回旧版本（同时确保旧 exe 仍存在），或
- 直接把程序目录的 `AUST.exe.bak` 改回 `AUST.exe`。

## 七、本机上传方式

服务器当前 22 端口（SSH）未开放、3389（RDP）开放。可选：

1. 在服务器启用 OpenSSH Server 后，用 SSH 密钥 + `scp` 上传（推荐，后续可自动化）；
2. 通过 RDP 把 `dist/mirror/aust/` 复制到站点 `public/aust/`，再验证 URL；
3. 如果站点通过 Git/CI 部署，可把 `aust/` 静态文件加入站点部署产物（exe 较大，不建议提交到代码仓库）。
