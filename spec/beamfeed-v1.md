# BeamFeed v1 协议规范

BeamFeed v1 是面向自托管与个人媒体服务的轻量级、无状态、只读 HTTP JSON 开放协议规范（项目主页：<https://github.com/evebeam/beamfeed>）。符合本规范的服务端可直接接入支持 BeamFeed 的客户端（包括 Evebeam），提供目录浏览、聚合检索、元数据展示与直连媒体流播放能力。

本规范中的关键词 **MUST**、**MUST NOT**、**SHOULD**、**SHOULD NOT** 与 **MAY** 按 RFC 2119 / RFC 8179 解释。

## 0. 协议冻结边界、核心设计原则与非目标

### 0.1 协议冻结边界与向后兼容性
- `v1` 协议以 4 个无状态只读 `GET` 端点及其必填响应结构为冻结边界，任何破坏性变更须升级至新主版本路径前缀（如 `/v2`）。
- 在 `apiVersion: "1"` 生命周期内，服务端仅允许进行向后兼容的可选字段扩展。
- 客户端在解析 `apiVersion: "1"` 响应时 **MUST** 忽略未知可选字段，并对所有可选字段同时容忍省略与显式 `null`。

### 0.2 核心设计原则
1. **4 个无状态只读 `GET` 端点**：仅定义 `GET /v1/manifest`、`GET /v1/catalog/{catalogId}`、`GET /v1/meta/{itemId}` 与 `GET /v1/streams/{playableId}`，无服务端会话状态依赖。
2. **4 作用域凭据隔离与双层 `headers` 直连免代理**：严格隔离 API、图片、媒体流与外挂字幕 4 个凭据作用域；`StreamOption.headers` 与 `SubtitleTrack.headers` 独立携带请求头，客户端直接拉取媒体流与受保护外挂字幕，无需中转代理。
3. **原生 `intro`/`outro` 跳过段与 `expiresAt` 过期刷新提示**：服务端可随流声明片头/片尾跳过区间及动态直链有效期；客户端据此提供跳过控制，并在直链过期、遇到 `403` 或恢复播放时自动刷新直链。
4. **RFC 3986 `#token=` 安全单 URL 接入**：快捷连接凭据仅通过 URL Fragment 传递，不随 HTTP 请求发送；客户端解析后立即剥离 `#fragment` 并仅将凭据存入系统安全凭据库。
5. **稳定 ID 与动态流解耦**：实例 `manifest.id`、条目 `itemId`、时间线 `playableId` 及流/字幕轨道 `id` 保持稳定；真实直链 URL 仅在起播或过期刷新时动态解析。

### 0.3 非目标（Non-Goals）
BeamFeed v1 明确不包含以下能力：
- 写操作、收藏列表修改、播放进度回写或跨端用户状态同步；
- 服务端转码会话管理、动态转码参数协商或有状态播放会话；
- 复杂查询语言、图查询或自定义过滤 DSL；
- OAuth2 交互式授权流、DRM 密钥交换、远程脚本/插件运行时、弹幕协议或强制服务端媒体探轨。

---

## 1. 通用约定

### 1.1 传输、编码、URI Scheme 与路径标识符
- **协议与全局 URI Scheme 红线**：服务 Base URL、所有媒体流（`StreamOption.url`）、外挂字幕（`SubtitleTrack.url`）及图片（`posterURL`、`backdropURL`、`stillURL`）**MUST** 为绝对 `http://`（局域网场景）或 `https://`（推荐）URI。客户端 **MUST** 拒绝其他一切 scheme（包括但不限于 `file://`、`edl://`、`lavfi://`、`javascript:`、`data:`）。
- **数据格式**：API 请求与响应均采用 UTF-8 编码的 `application/json`。
- **路径前缀**：所有 API 端点以 `/v1` 为路径前缀，拼接在用户配置的 Base URL 之后（去除末尾多余斜杠）。
- **路径参数 ID 字符集**：`catalogId`、`itemId`、`playableId` **SHOULD** 采用 URL Path 安全字符集 `^[A-Za-z0-9._~-]+$`，最大长度 `256` 字符，且 **MUST NOT** 包含 `/`、`\`、`?`、`#` 或控制字符。
- **RFC 3986 百分号编码**：快捷连接 Fragment 参数（如 `#token=`）与查询参数（如 `q=`）均采用 **RFC 3986 百分号编码**（空格编码为 `%20`，`+` 保持字面值或在需要时编码为 `%2B`），不得按 `application/x-www-form-urlencoded` 将 `+` 解码为空格，以避免 Base64 令牌中的 `+` 或 `C++` 等检索词受损。
- **响应体积与超时**：客户端对单次 API 响应实施体积上限（默认 10 MiB）与请求超时保护，服务端应通过游标分页控制单页数据量。

### 1.2 ID 稳定性与时间线唯一性
- **实例级 `manifest.id`**：`manifest.id` **MUST** 为服务端实例级稳定唯一标识（例如基于配置路径、数据库 ID 或持久化 UUID 派生的稳定值）。服务端 **MUST NOT** 将 `manifest.id` 硬编码为全局静态常量，以避免客户端接入多个实例时发生标识冲突。
- **同源唯一 `itemId`**：`itemId` 在同一 Provider 实例内跨所有目录 **MUST** 唯一且长期稳定。
- **时间线级 `playableId`**：`playableId` 锚定**同一播放时间线**。同一剪辑版本的不同画质、封装或镜像线路共享同一个 `playableId`；不同剪辑版本（如院线版与导演剪辑版）**MUST** 使用不同的 `playableId`。
- **跨刷新稳定的轨道 ID 与续播语义**：`StreamOption.id` 与 `SubtitleTrack.id` 在多次 `GET /v1/streams/{playableId}` 过期刷新之间 **MUST** 保持稳定。直链过期或刷新后，客户端按 `StreamOption.id` 锚回原线路，并严格按**播放时间戳**续播（**MUST NOT** 跨编码或跨刷新复用字节偏移）。客户端在直链播放失败时，对同一可播放资源的并发刷新请求合并去重，且单次失败最多触发 `1` 次自动刷新重试。

### 1.3 鉴权、401 引导与 4 作用域凭据隔离
- **鉴权模式**：
  - `none`：匿名访问。`manifest.auth` 省略时等价于 `{"type": "none"}`。
  - `bearer`：客户端发送 `Authorization: Bearer <token>`。
  - `header`：客户端发送显式配置或 `manifest.auth.headerName` 声明的自定义请求头；当 `type == "header"` 且 `headerName` 省略时，默认回退为 `X-API-Key`。
- **`/v1/manifest` `401` 鉴权引导**：受保护的 `GET /v1/manifest` 返回 `401 UNAUTHORIZED` 时，服务端 **SHOULD** 在 `error.details.auth` 中返回 `AuthDescriptor`（例如 `{"type": "header", "headerName": "X-API-Key"}`），供客户端完成首次接入引导。用户显式配置或快捷连接 `#header=` 优先级高于服务端提示；客户端 **MUST NOT** 在鉴权失败时盲猜或遍历尝试其他请求头。
- **4 作用域凭据隔离**：协议严格区分以下 4 个凭据作用域，严禁跨源继承凭据：
  1. **API 作用域（`/v1/*`）**：仅携带 Provider 鉴权头。
  2. **图片作用域（`posterURL`、`backdropURL`、`stillURL`）**：客户端 **MUST NOT** 向跨源图片 URL 附带 Provider 鉴权头。
  3. **媒体流作用域（`StreamOption.url`）**：仅携带该 `StreamOption.headers` 显式声明的请求头，不得隐式向跨源流地址附加 Provider 鉴权头。
  4. **外挂字幕作用域（`SubtitleTrack.url`）**：外挂字幕为独立静态文本资源，客户端按该 `SubtitleTrack.headers` 显式声明的请求头单独拉取，**MUST NOT** 继承视频流的全局鉴权头或 `StreamOption.headers`。
- **请求头安全红线**：`StreamOption.headers` 与 `SubtitleTrack.headers` 的头名称 **MUST** 符合 RFC 7230 token 语法，头名称与头值 **MUST NOT** 包含 `CR`（`\r`）、`LF`（`\n`）或 `NUL`（`\0`）控制字符。客户端 **MUST** 拒绝并过滤覆盖以下受保护传输头的声明：`Host`、`Range`、`Content-Length`、`Transfer-Encoding`、`Connection` 以及所有 `Proxy-*` 请求头。
- **`302` 跨域重定向警示**：若服务端托管流通过 `302`/`307` 跨域重定向至对象存储预签名 URL（如 S3、R2、OSS），携带 `Authorization` 的播放器引擎（如 `libmpv` / FFmpeg）可能将该请求头转发至目标域名，导致凭据泄露并与预签名参数冲突返回 `400`。服务端应在 `/v1/streams/{playableId}` 直接返回终态直链 URL，或签发无需附加请求头的短期签名链接。

### 1.4 单 URL 快捷连接格式（Fragment 约定）
为简化客户端一次性粘贴接入，服务端可向用户提供携带 URL Fragment 的单条快捷连接地址：

```text
http(s)://<host>[:<port>][/<base-path>]#token=<token>[&name=<encoded-name>][&header=<header-name>]
```

- **仅使用 Fragment（`#...`）传递凭据**：URL Fragment 不随 HTTP 请求发送到服务端或代理日志。
- **参数说明**（采用 RFC 3986 百分号编码，空格为 `%20`，`+` 保持字面值或编码为 `%2B`）：
  - `token`（可选，string）：鉴权令牌，去除首尾空白，**MUST NOT** 包含 `CR`/`LF`/`NUL` 控制字符。
  - `name`（可选，string）：建议的来源显示名称（UTF-8 RFC 3986 百分号编码）。
  - `header`（可选，string）：自定义 HTTP 请求头名，**MUST** 符合 RFC 7230 token 语法且不得覆盖 `Host`、`Range`、`Content-Length`、`Transfer-Encoding`、`Connection` 或 `Proxy-*`；省略时默认使用 `Authorization: Bearer <token>`。
- **客户端安全要求**：
  - **MUST** 拒绝携带 `user:pass@` userinfo 的 URL；
  - 解析完成后 **MUST** 立即剥离 `#fragment`，仅将纯净 `http(s)://...` Base URL 写入持久化配置，将 `token` 仅存入系统安全凭据库（如 Keychain），不得将 `token` 写入数据库或日志。

### 1.5 分页、缓存、本地化与退避约定
- **游标分页**：目录与搜索端点使用不透明游标分页：
  - `cursor`（可选，string）：上一页响应返回的 `nextCursor`，首页省略。
  - `limit`（可选，integer）：单页条数，默认 `20`，有效范围 `1...100`。
  - 服务端 **MUST NOT** 返回空字符串 `nextCursor: ""`（亦不得返回空字符串 `searchCatalogId: ""`）；到达末页时省略 `nextCursor` 或返回 `null`。
  - 客户端遇到 `nextCursor` 省略、`null`、空字符串 `""` 或重复游标时，**MUST** 立即停止分页。
  - 游标格式非法或已失效时，服务端 **MUST** 返回 HTTP `400`，`error.code` 为 `INVALID_CURSOR`（或 `BAD_REQUEST` / `INVALID_REQUEST` 并附可机读 `details.reason`，如 `{"reason": "INVALID_CURSOR"}`）。
- **多语言与条件缓存**：
  - 客户端 **MAY** 在请求中携带标准 `Accept-Language` 请求头以获取本地化元数据。
  - 服务端对 `GET /v1/manifest`、`GET /v1/catalog/{catalogId}` 与 `GET /v1/meta/{itemId}` **MAY** 返回 `ETag` 与 `Vary: Accept-Language`，并在匹配客户端 `If-None-Match` 时返回 `304 Not Modified`。
  - 服务端对 `GET /v1/streams/{playableId}` 的响应 **MUST** 返回 `Cache-Control: no-store`。
- **限流与退避**：服务端返回 `429 RATE_LIMITED` 或 `503 UNAVAILABLE` 时，**SHOULD** 附带标准 HTTP `Retry-After` 响应头，客户端 **MUST** 遵守退避时间。

### 1.6 统一错误格式
当 API 端点返回 `4xx` 或 `5xx` 状态码时，服务端返回如下 JSON `ErrorEnvelope` 结构：

```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "Requested media item does not exist.",
    "details": {
      "itemId": "movie-42"
    }
  }
}
```

| HTTP 状态码 | 建议 `error.code` | 含义与约定 |
| --- | --- | --- |
| 400 | `BAD_REQUEST` / `INVALID_CURSOR` / `INVALID_REQUEST` | 请求参数缺失、非法或游标失效（可附 `details.reason`） |
| 401 | `UNAUTHORIZED` | 缺少凭据或凭据无效（`/v1/manifest` 建议附 `details.auth`） |
| 403 | `FORBIDDEN` | 已认证但无访问权限 |
| 404 | `NOT_FOUND` | 目录、条目或可播放资源不存在（或无可用流） |
| 429 | `RATE_LIMITED` | 请求频率超限（建议附 `Retry-After` 响应头） |
| 500 | `INTERNAL_ERROR` | 服务端内部错误 |
| 503 | `UNAVAILABLE` | 服务暂时不可用（建议附 `Retry-After` 响应头） |

> 媒体流 URL（`StreamOption.url`）与外挂字幕 URL（`SubtitleTrack.url`）自身的错误响应不强制要求为 BeamFeed JSON `ErrorEnvelope`。

---

## 2. 端点定义

### 2.1 获取服务清单：`GET /v1/manifest`
返回服务元信息、鉴权说明与可用目录列表。支持可选 `ETag`、`Vary: Accept-Language` 与 `304 Not Modified`。

**响应示例（`200 OK`）：**
```json
{
  "id": "home-nas-9f3a2c1b4e8d",
  "name": "Home Media Library",
  "version": "1.0.0",
  "apiVersion": "1",
  "description": "Personal movies and TV series archive.",
  "auth": {
    "type": "bearer"
  },
  "searchCatalogId": "search",
  "catalogs": [
    {
      "id": "movies",
      "name": "Movies",
      "kind": "movie",
      "supportsSearch": true
    },
    {
      "id": "series",
      "name": "TV Series",
      "kind": "series",
      "supportsSearch": true
    }
  ]
}
```

字段说明：
- `id`（string，必填）：服务端实例级稳定唯一标识。
- `auth`（`AuthDescriptor`，可选）：省略时等价于 `{"type": "none"}`。`auth.type` 取值 `none`、`bearer` 或 `header`；当取值为 `header` 且省略 `auth.headerName` 时，默认回退为 `X-API-Key`。
- `searchCatalogId`（string 或 `null`，可选，严禁空字符串 `""`）：服务端可选声明的聚合搜索虚拟目录 ID。客户端在全局搜索时优先调用 `GET /v1/catalog/{searchCatalogId}?q=...`；当 `searchCatalogId` 省略或为 `null` 时，客户端仅对 `supportsSearch: true` 的目录执行检索（或限定在当前目录搜索）。
- `catalogs[].kind`：`movie`、`series`、`video` 或 `mixed`。
- `catalogs[].supportsSearch`（boolean，可选，默认 `true`）：该目录是否支持 `q` 搜索。

### 2.2 浏览与搜索目录：`GET /v1/catalog/{catalogId}`
获取指定目录的媒体摘要列表，支持关键字过滤与游标分页。支持可选 `ETag`、`Vary: Accept-Language` 与 `304 Not Modified`。

**路径参数**：
- `catalogId`（string，必填）：来自 `manifest.catalogs[].id` 或 `manifest.searchCatalogId`。

**查询参数**：
- `q`（string，可选）：RFC 3986 百分号编码的搜索关键词。
- `cursor`（string，可选）：分页游标。
- `limit`（integer，可选）：每页条数（`1...100`，默认 `20`）。

**响应示例（`200 OK`）：**
```json
{
  "items": [
    {
      "id": "series-101",
      "title": "Planet Earth",
      "originalTitle": "Planet Earth",
      "kind": "series",
      "year": 2006,
      "posterURL": "https://media.example.com/posters/101.jpg",
      "backdropURL": "https://media.example.com/backdrops/101.jpg",
      "posterAspect": "poster",
      "overview": "A nature documentary series.",
      "rating": 9.4,
      "genres": ["Documentary", "Nature"],
      "externalIds": {
        "tmdb": "1044",
        "imdb": "tt0795176",
        "tvdb": "79216"
      },
      "addedAt": "2026-01-10T08:00:00Z",
      "updatedAt": "2026-12-30T10:30:00Z"
    }
  ],
  "nextCursor": "eyJvZmZzZXQiOjIwfQ",
  "totalCount": 128
}
```

字段说明（`MediaSummary`）：
- `rating`（number，可选）：`0.0`–`10.0` 十分制评分。
- `posterAspect`（string，可选）：海报画幅提示，枚举值 `poster`、`landscape`、`square`。
- `externalIds`（`ExternalIds`，可选）：外部数据库关联标识，包含可选字符串字段 `tmdb`、`imdb`、`tvdb`、`douban`、`bgm`。
- `addedAt` / `updatedAt`（string，可选）：ISO-8601 UTC 时间戳，表示入库时间与最近更新时间。

### 2.3 获取媒体详情：`GET /v1/meta/{itemId}`
返回单个媒体条目的完整元数据。对于 `movie` 或 `video` 类型，通常直接提供 `playableId`；对于 `series` 类型，提供按季组织的 `seasons` 与 `episodes` 列表。支持可选 `ETag`、`Vary: Accept-Language` 与 `304 Not Modified`。

**路径参数**：
- `itemId`（string，必填）：来自目录条目的 `id`。

**响应示例（`200 OK`）：**
```json
{
  "id": "series-101",
  "title": "Planet Earth",
  "originalTitle": "Planet Earth",
  "kind": "series",
  "year": 2006,
  "posterURL": "https://media.example.com/posters/101.jpg",
  "backdropURL": "https://media.example.com/backdrops/101.jpg",
  "posterAspect": "poster",
  "overview": "A nature documentary series.",
  "rating": 9.4,
  "genres": ["Documentary", "Nature"],
  "cast": ["David Attenborough"],
  "directors": ["Alastair Fothergill"],
  "externalIds": {
    "tmdb": "1044",
    "imdb": "tt0795176",
    "tvdb": "79216"
  },
  "addedAt": "2026-01-10T08:00:00Z",
  "updatedAt": "2026-12-30T10:30:00Z",
  "seasons": [
    {
      "number": 1,
      "title": "Season 1",
      "episodes": [
        {
          "id": "ep-101-s01e01",
          "seasonNumber": 1,
          "episodeNumber": 1,
          "title": "From Pole to Pole",
          "overview": "A journey across the planet.",
          "stillURL": "https://media.example.com/stills/101-s01e01.jpg",
          "airDate": "2006-03-05",
          "durationSeconds": 3000,
          "playableId": "play-101-s01e01"
        }
      ]
    }
  ]
}
```

字段说明（`MediaDetail` / `Episode`）：
- `MediaDetail` 支持与 `MediaSummary` 相同的 `rating`（`0.0`–`10.0`）、`externalIds`、`addedAt`、`updatedAt` 与 `posterAspect` 可选字段。
- `Episode.airDate`（string，可选）：首播日期，格式为 `YYYY-MM-DD`。

### 2.4 解析播放流：`GET /v1/streams/{playableId}`
返回指定可播放资源的一个或多个直连媒体流，以及可选的外挂字幕与片头/片尾跳过时间段。

- 响应 **MUST** 返回 `Cache-Control: no-store`。
- `streams` 为非空数组（`minItems: 1`）；无可用流时服务端 **MUST** 返回 `404 NOT_FOUND` 或 `503 UNAVAILABLE`，不得返回空数组。
- **单文件流 HTTP `Range` 强制契约**：所有单文件媒体流 URL **MUST** 支持标准 HTTP Byte `Range` 请求（返回 `206 Partial Content`、`Accept-Ranges: bytes` 与 `Content-Range`），以保障随机拖拽与断点续播。

**路径参数**：
- `playableId`（string，必填）：来自 `MediaSummary.playableId`、`MediaDetail.playableId` 或 `Episode.playableId`。

**响应示例（`200 OK`）：**
```json
{
  "streams": [
    {
      "id": "stream-4k-mkv",
      "label": "4K HDR MKV",
      "url": "https://media.example.com/files/101-s01e01-4k.mkv",
      "container": "mkv",
      "videoCodec": "hevc",
      "audioCodec": "eac3",
      "width": 3840,
      "height": 2160,
      "bitrate": 18500000,
      "sizeBytes": 6937500000,
      "dynamicRange": "hdr10",
      "fps": 23.976,
      "headers": {
        "X-Stream-Session": "abc123"
      },
      "expiresAt": "2026-12-30T14:00:00Z",
      "subtitles": [
        {
          "id": "sub-zh",
          "label": "简体中文",
          "language": "zh-Hans",
          "format": "srt",
          "default": true,
          "forced": false,
          "hearingImpaired": false,
          "url": "https://media.example.com/subtitles/101-s01e01.zh.srt",
          "headers": {
            "X-Stream-Session": "abc123"
          }
        }
      ],
      "intro": {
        "startSeconds": 12.0,
        "endSeconds": 98.5
      },
      "outro": {
        "startSeconds": 2880.0,
        "endSeconds": 3000.0
      }
    }
  ]
}
```

#### 流技术属性可选字段与推荐词表
- `sizeBytes`（integer，可选，`>= 0`）：媒体文件总字节数。
- `dynamicRange`（string，可选）：动态范围标识，枚举值 `sdr`、`hdr10`、`hdr10plus`、`dovi`、`hlg`。
- `fps`（number，可选，`> 0`）：视频帧率（如 `23.976`、`24`、`25`、`30`、`60`）。
- 推荐小写词表（规范建议值，非封闭枚举）：
  - `container`：`mp4`、`mkv`、`mov`、`m4v`、`webm`、`avi`、`ts`、`m2ts`、`hls`、`dash`
  - `videoCodec`：`h264`、`hevc`、`av1`、`vp9`、`mpeg2`
  - `audioCodec`：`aac`、`ac3`、`eac3`、`dts`、`truehd`、`flac`、`opus`、`mp3`

### 2.5 字幕、直链过期提示与片头/片尾时间范围说明
- `subtitles`（可选数组）：每条外挂字幕包含跨刷新稳定的 `id`、`label`、`url`（必须为绝对 `http://` 或 `https://` URI），以及可选的 BCP 47 语言代码 `language`、格式 `format`（`srt`、`ass`、`ssa`、`vtt`）、布尔标记 `forced`（强制字幕）、`default`（默认字幕）、`hearingImpaired`（听障辅助/SDH 字幕）与显式请求头 `headers`（`Record<string, string>`）。外挂字幕为独立静态文本资源，由客户端按其显式 `headers` 单独拉取，不得继承视频流全局鉴权头。
- `expiresAt`（可选 string 或 `null`，ISO-8601 UTC 时间戳，支持带或不带小数秒，如 `2026-12-30T14:00:00Z`）：标识动态直链或签名流的有效截止时间。客户端在到达该时间、遇到 `403` 或恢复播放时，重新请求 `GET /v1/streams/{playableId}`，按 `StreamOption.id` 锚回原线路并按播放时间续播（不复用字节偏移）；单次直链失败合并去重并最多重试 1 次。省略或为 `null` 表示无显式过期时间。
- `intro` / `outro`（可选 `TimeRange` 对象）：单位为秒，须满足 `0 <= startSeconds < endSeconds`。客户端据此提供跳过片头或自动切下一集提示，且 **MUST** 静默忽略非法（负值、起止倒置、非有限数）或超出媒体总时长的区间，以防止播放跳转死循环。
