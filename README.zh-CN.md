# BeamFeed v1

**简体中文** | [English](README.md) | [GitHub](https://github.com/evebeam/beamfeed)

面向个人本地媒体库、NAS、自建媒体网关与 AI Agent 的轻量级、无状态、只读 HTTP/JSON 媒体源开放协议规范（OpenAPI 3.1）。

## 核心设计原则

1. **4 端点只读冻结边界**：`v1` 协议仅定义 4 个无状态 `GET` 端点（`GET /v1/manifest`、`GET /v1/catalog/{catalogId}`、`GET /v1/meta/{itemId}`、`GET /v1/streams/{playableId}`），不引入写操作、服务端会话状态或远程脚本执行。
2. **双层 `headers` 直连免代理**：`StreamOption.headers` 与 `SubtitleTrack.headers` 独立携带请求头，客户端直接拉取受保护的媒体流与外挂字幕，无需服务端中转代理。
3. **原生 `intro`/`outro` 跳过段与 `expiresAt` 刷新提示**：播放流支持声明片头/片尾跳过区间（`TimeRange`）及动态直链过期时间（`expiresAt`），客户端据此提供跳过交互，并在过期、遇到 `403` 或恢复播放时自动重新请求 `/v1/streams/{playableId}` 刷新直链。
4. **RFC 3986 `#token=` 单 URL 快捷连接**：接入凭据仅通过 URL Fragment（`http(s)://host[:port]#token=...`）传递，不随 HTTP 请求发送；客户端解析后立即剥离 `#fragment` 并将凭据仅保存在系统安全凭据库中。
5. **稳定 ID 与动态流解耦**：目录条目的 `id` 与可播放资源 `playableId` 保持长期稳定，用于收藏、播放进度与跨端关联；真实流地址仅在起播时动态解析。

## 协议文档

| 文件 | 说明 |
| --- | --- |
| [spec/openapi-v1.yaml](spec/openapi-v1.yaml) | 机器可读的 OpenAPI 3.1.0 契约文件 |
| [spec/beamfeed-v1.md](spec/beamfeed-v1.md) | 正式规范文档（简体中文） |
| [spec/beamfeed-v1.en.md](spec/beamfeed-v1.en.md) | 正式规范文档（英文） |

### 端点总览

| 方法与路径 | 用途 |
| --- | --- |
| `GET /v1/manifest` | 获取服务元信息、鉴权模式、目录列表与可选聚合搜索目录 `searchCatalogId` |
| `GET /v1/catalog/{catalogId}` | 游标分页浏览目录（`cursor`、`limit`）与关键字搜索（`q`） |
| `GET /v1/meta/{itemId}` | 获取电影、单视频或分季剧集的完整元数据 |
| `GET /v1/streams/{playableId}` | 解析直连媒体流、请求头、外挂字幕、`expiresAt` 与 `intro`/`outro` 时间段 |

## 快速开始

仓库内置纯 Python 3 标准库、零外部依赖的本地目录示范服务端（[examples/local-folder-provider/server.py](examples/local-folder-provider/server.py)），支持 HTTP `Range` 断点续传、同目录同名外挂字幕（`.srt`、`.ass`、`.ssa`、`.vtt`）自动匹配与 Bearer Token 鉴权。

一条命令启动本地目录示范 Provider：

```bash
python3 examples/local-folder-provider/server.py --dir /path/to/your/media
```

启动后终端会输出随机生成的 Bearer Token 与可直接粘贴的单 URL 快捷连接地址，可使用 `curl` 验证连接：

```bash
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8787/v1/manifest
```

完整启动参数与目录组织约定见 [examples/local-folder-provider/README.md](examples/local-folder-provider/README.md)。

## 契约一致性测试

运行零依赖标准库自动化测试：

```bash
python3 -m unittest discover -s tests -v
```

## 仓库结构

```text
.
├── LICENSE
├── README.md
├── README.zh-CN.md
├── spec/
│   ├── openapi-v1.yaml
│   ├── beamfeed-v1.en.md
│   └── beamfeed-v1.md
├── examples/
│   └── local-folder-provider/
│       ├── README.md
│       └── server.py
└── tests/
    └── test_conformance.py
```

## 适用范围与合规声明（Scope & Acceptable Use）

BeamFeed 是纯只读元数据与直连媒体流协议规范，仅面向**个人自有媒体库、自托管 NAS/存储设备及合法授权的媒体服务**。

- 本仓库**不包含任何内置媒体内容源、第三方站点适配或内容索引**。
- 本协议**不提供任何远程代码执行、插件运行时或客户端脚本执行机制**。
- 部署 Provider 服务端的运维方与开发者须自行确保对其所暴露的全部媒体内容拥有合法权利与授权。

## 开源许可

本项目采用 [MIT License](LICENSE) 开源。
