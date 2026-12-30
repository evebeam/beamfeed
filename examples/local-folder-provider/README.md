# Local Folder Reference Server (BeamFeed v1)

A zero-dependency Python 3 (3.11+) reference implementation of **[BeamFeed v1](https://github.com/evebeam/beamfeed)** for serving a personal local media directory over HTTP.

零外部依赖的 Python 3（3.11+）示范服务端，用于将个人本地媒体目录以只读方式暴露为符合 **[BeamFeed v1](https://github.com/evebeam/beamfeed)** 规范的 HTTP 服务。

## Quick Start / 快速启动

```bash
python3 examples/local-folder-provider/server.py --dir /path/to/your/media
```

On startup, the server derives a stable instance-unique `manifest.id` (`local-folder-<12hex>`) from the resolved `--dir` path, generates a random Bearer token, and prints a single-URL quick-connect string (`http://127.0.0.1:8787#token=...&name=...`). The `#token=` fragment is never sent over HTTP and should only be saved in the client's local secure credential store.

启动后服务端基于规范化后的 `--dir` 路径派生实例级稳定的 `manifest.id`（`local-folder-<12hex>`），自动生成高熵随机 Bearer Token，并在终端打印可直接粘贴的快捷连接单 URL（`http://127.0.0.1:8787#token=...&name=...`）。`#token=` 位于 URL Fragment 中，不会随 HTTP 请求发出，客户端解析后仅应保存在本机安全凭据库中。

## CLI Options / 启动参数

| Option | Default | Description / 说明 |
| --- | --- | --- |
| `--dir <path>` | *(required)* | Local media directory to expose (read-only) / 要暴露的本地媒体目录（只读） |
| `--host <addr>` | `127.0.0.1` | Bind address (use LAN IP for local network playback) / 监听地址 |
| `--port <num>` | `8787` | Listening TCP port / 监听端口 |
| `--name <label>` | `Local Media` | Provider display name in `/v1/manifest` / 清单中的服务名称 |
| `--token <str>` | *(auto-generated)* | Explicit Bearer token / 手动指定 Bearer Token（省略时自动生成） |
| `--no-auth` | `false` | Disable authentication (localhost testing only) / 关闭鉴权（仅限本机测试） |

## Directory Layout / 目录识别规则

- **Top-level video files** (`*.mp4`, `*.mkv`, `*.mov`, `*.m4v`, `*.webm`, `*.avi`, `*.ts`, `*.m2ts`) are indexed as `movie` items in `movies` and `all` with `sizeBytes`, `updatedAt`, and `posterAspect`.
- **Subdirectories containing video files** are indexed as `series` items in `series` and `all`. Nested season folders (e.g. `Season 1/`) and `S01E02` / `1x02` episode numbering are parsed automatically.
- **External subtitles** (`.srt`, `.ass`, `.ssa`, `.vtt`) in the same folder with the same filename stem (e.g. `Movie.srt`, `Movie.en.srt`, `Movie.zh-Hans.forced.vtt`, `Movie.en.sdh.srt`) are attached with BCP 47 `language` detection, `forced`/`default`/`hearingImpaired` flags, and explicit `headers`.

- **根目录下的单个视频文件**：识别为 `movie` 条目（归入 `movies` 与 `all` 目录），附带 `sizeBytes`、`updatedAt` 与 `posterAspect`。
- **包含视频文件的子目录**：识别为 `series` 剧集条目（归入 `series` 与 `all` 目录），自动解析 `Season N` 子目录与 `S01E02` / `1x02` 分集编号。
- **同目录同名外挂字幕**（`.srt`、`.ass`、`.ssa`、`.vtt`，如 `Movie.srt`、`Movie.zh-Hans.forced.vtt`、`Movie.en.sdh.srt`）：自动校验 BCP 47 语言标签，识别 `.forced`/`.default`/`.sdh`/`.hi` 布尔标记，并附带显式请求头 `headers`。

## Example Requests / 接口测试示例

```bash
# 1. Fetch manifest / 获取服务清单
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8787/v1/manifest

# 2. Browse or search (whitespace-tokenized case-insensitive AND) / 浏览与多词检索
curl -H "Authorization: Bearer <TOKEN>" "http://127.0.0.1:8787/v1/catalog/all?limit=20"
curl -H "Authorization: Bearer <TOKEN>" "http://127.0.0.1:8787/v1/catalog/_search?q=planet%20earth"

# 3. Fetch metadata / 获取条目详情
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8787/v1/meta/<ITEM_ID>

# 4. Resolve stream and subtitles / 获取直连流与字幕
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8787/v1/streams/<PLAYABLE_ID>
```

## Security & Caching Properties / 安全与缓存边界

- Read-only `GET`/`HEAD` endpoints only; write methods return `405 Method Not Allowed`.
- Bearer authentication is enabled by default for all `/v1/*` and `/media/*` endpoints using constant-time comparison; `401` responses include `error.details.auth` (`AuthDescriptor`) for bootstrap discovery.
- `/v1/manifest`, `/v1/catalog/{catalogId}`, and `/v1/meta/{itemId}` emit weak `ETag` and `Vary: Accept-Language` headers and support `If-None-Match` → `304 Not Modified`; `/v1/streams/{playableId}` always emits `Cache-Control: no-store`.
- Every indexed and served path is canonicalized with `os.path.realpath` and verified to stay within `--dir`, blocking path traversal (`../`) and symlinks escaping the media root.
