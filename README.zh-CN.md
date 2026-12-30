# BeamFeed v1

**简体中文** | [English](README.md) | [GitHub](https://github.com/evebeam/beamfeed)

面向个人本地媒体库、NAS、自建媒体网关与 AI Agent 的语言无关、轻量级、无状态、只读 HTTP/JSON 媒体源开放协议规范（OpenAPI 3.1）。

正式规范正文与 OpenAPI 3.1 Schema 均位于 [`spec/`](spec/) 目录。[`examples/`](examples/) 与 [`tests/`](tests/) 中附带的零依赖 Python 脚本仅用于提供可运行的参考实现与协议一致性验收，服务端和客户端可使用任意语言实现。

## 核心设计原则

1. **4 端点只读冻结边界**：`v1` 协议仅定义 4 个无状态 `GET` 端点（`GET /v1/manifest`、`GET /v1/catalog/{catalogId}`、`GET /v1/meta/{itemId}`、`GET /v1/streams/{playableId}`）；客户端忽略未知可选字段，并对所有可选字段同时容忍省略与 `null`。
2. **4 作用域凭据隔离与双层 `headers`**：严格隔离 API、图片、媒体流与外挂字幕 4 个凭据作用域，严禁跨源继承；`StreamOption.headers` 与 `SubtitleTrack.headers` 独立声明请求头，客户端直接拉取受保护流与字幕，无需服务端中转代理。
3. **原生 `intro`/`outro` 跳过段、`expiresAt` 刷新与 HTTP `Range`（`206`）**：单文件媒体流支持 HTTP Byte `Range`（`206 Partial Content`），`/v1/streams/{playableId}` 返回 `Cache-Control: no-store`，元数据端点支持可选 `ETag` / `Vary: Accept-Language` / `304 Not Modified`。
4. **RFC 3986 `#token=` 单 URL 快捷连接**：接入凭据仅通过 URL Fragment（`http(s)://host[:port]#token=...`）以 RFC 3986 百分号编码传递，不随 HTTP 请求发送；客户端解析后立即剥离 `#fragment` 并将凭据仅保存在系统安全凭据库中。
5. **稳定 ID 与动态流解耦**：实例级 `manifest.id`、同源唯一 `itemId`、时间线级 `playableId` 及跨刷新稳定的流/字幕 `id` 保持稳定，真实流地址按需动态解析。

## 非目标（Non-Goals）

BeamFeed v1 明确不包含以下能力：
- 写操作、收藏修改、播放进度回写或用户状态同步；
- 服务端转码会话管理或有状态播放会话；
- 复杂查询语言或自定义过滤 DSL；
- OAuth2 授权流、DRM 密钥交换、远程脚本/插件运行时、弹幕协议或强制服务端媒体探轨。

## 协议文档

| 文件 | 说明 |
| --- | --- |
| [spec/openapi-v1.yaml](spec/openapi-v1.yaml) | 机器可读的 OpenAPI 3.1.0 契约文件 |
| [spec/beamfeed-v1.md](spec/beamfeed-v1.md) | 正式规范文档（简体中文） |
| [spec/beamfeed-v1.en.md](spec/beamfeed-v1.en.md) | 正式规范文档（英文） |

### 端点总览

| 方法与路径 | 用途 |
| --- | --- |
| `GET /v1/manifest` | 获取实例元信息、鉴权模式（`401` 附 `details.auth` 引导）、目录列表与可选 `searchCatalogId` |
| `GET /v1/catalog/{catalogId}` | 游标分页浏览目录（`cursor`、`limit`）与 RFC 3986 关键字搜索（`q`） |
| `GET /v1/meta/{itemId}` | 获取电影、单视频或分季剧集的完整元数据（含可选 `externalIds`、`airDate`、`posterAspect`、`updatedAt`） |
| `GET /v1/streams/{playableId}` | 解析直连媒体流（`Cache-Control: no-store`）、`sizeBytes`/`dynamicRange`/`fps`、隔离请求头、外挂字幕、`expiresAt` 与 `intro`/`outro` 时间段 |

## 快速开始

仓库内置纯 Python 3 标准库、零外部依赖的本地目录示范服务端（[examples/local-folder-provider/server.py](examples/local-folder-provider/server.py)），支持实例唯一 `manifest.id`、HTTP `Range`（`206`）断点续传、`ETag`/`304` 条件缓存、BCP 47 与 `.forced`/`.default`/`.sdh`/`.hi` 外挂字幕识别以及带 `401` `details.auth` 引导的 Bearer 鉴权。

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
