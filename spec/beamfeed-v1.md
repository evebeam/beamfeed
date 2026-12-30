# BeamFeed v1 协议规范

BeamFeed v1 是面向自托管与个人媒体服务的轻量级只读 HTTP JSON 开放协议规范（项目主页：<https://github.com/evebeam/beamfeed>）。符合本规范的服务端可直接接入支持 BeamFeed 的客户端（包括 Evebeam），提供目录浏览、聚合检索、元数据展示与直连媒体流播放能力。

## 0. 协议冻结边界与核心设计原则

`v1` 协议以 4 个只读 GET 端点及其必填响应结构为冻结边界，不引入写操作、状态同步、服务端脚本执行或复杂会话状态机。`v1` 周期内仅允许向后兼容的可选字段扩展；任何破坏性变更须升级至新主版本路径前缀（如 `/v2`）。

本协议遵循以下 5 项核心设计原则：
1. **4 个无状态只读 GET 端点**：仅定义 `GET /v1/manifest`、`GET /v1/catalog/{catalogId}`、`GET /v1/meta/{itemId}` 与 `GET /v1/streams/{playableId}`，无服务端会话状态依赖。
2. **播放与字幕双层 `headers` 直连免代理**：`StreamOption.headers` 与 `SubtitleTrack.headers` 独立携带请求头，客户端直接拉取媒体流与受保护外挂字幕，无需中转代理。
3. **原生 `intro`/`outro` 跳过段与 `expiresAt` 过期刷新提示**：服务端可随流声明片头/片尾跳过区间及动态直链有效期；客户端据此提供跳过提示，并在直链过期、遇到 `403` 或恢复播放时自动重新请求 `/v1/streams/{playableId}` 刷新直链。
4. **RFC 3986 `#token=` 安全单 URL 接入**：快捷连接凭据仅通过 URL Fragment 传递，不随 HTTP 请求发送；客户端解析后立即剥离 `#fragment` 并将凭据存入系统安全凭据库。
5. **稳定 ID 与动态流解耦**：目录条目 `id` 与可播放资源 `playableId` 保持长期稳定，用于收藏、观看进度与跨端同步关联；真实直链 URL 仅在起播时动态解析。

## 1. 通用约定

### 1.1 传输与编码
- **协议**：仅允许 `https`（推荐）或 `http`（局域网场景）。客户端拒绝非 `http`/`https` scheme。
- **数据格式**：请求与响应均采用 UTF-8 编码的 `application/json`。
- **路径前缀**：所有端点以 `/v1` 为路径前缀，拼接在用户配置的 Base URL 之后（去除末尾多余斜杠）。
- **响应体积与超时**：客户端对单次 API 响应实施体积上限（默认 10 MiB）与请求超时保护，服务端应通过分页控制单页数据量。

### 1.2 鉴权方式
服务可选择匿名访问或启用令牌鉴权，支持以下两种标准方式：
1. **Bearer Token**：客户端在请求头携带 `Authorization: Bearer <token>`。
2. **自定义 Header**：客户端在请求头携带用户配置或 Manifest 声明的自定义字段，例如 `X-API-Key: <token>`。

鉴权失败时，服务端返回 HTTP `401 Unauthorized` 或 `403 Forbidden` 及标准错误体。

### 1.3 单 URL 快捷连接格式（Fragment 约定）
为简化客户端一次性粘贴接入，服务端可向用户提供携带 URL Fragment 的单条快捷连接地址：

```text
http(s)://<host>[:<port>][/<base-path>]#token=<token>[&name=<encoded-name>][&header=<header-name>]
```

- **仅使用 Fragment（`#...`）传递凭据**：URL Fragment 不会随 HTTP 请求发送到服务端或代理日志。
- **参数说明**（按标准 query 键值对百分号编码）：
  - `token`（可选，string）：鉴权令牌，去除首尾空白，禁止包含 `CR`/`LF`/`NUL` 控制字符。
  - `name`（可选，string）：建议的来源显示名称（UTF-8 百分号编码）。
  - `header`（可选，string）：自定义 HTTP 请求头名（需符合 RFC 7230 token 规范且不得覆盖 `Host`/`Content-Length`/`Transfer-Encoding`）；省略时默认使用 `Authorization: Bearer <token>`。
- **客户端安全要求**：
  - 严禁接受带 `user:pass@` userinfo 的 URL；
  - 解析完成后须**立即剥离 `#fragment`**，仅将纯净 `http(s)://...` 地址写入持久化配置，将 `token` 存入系统安全凭据库（如 Keychain），不得将 `token` 写入数据库或日志。

### 1.4 分页约定
目录与搜索接口采用基于不透明游标（Cursor-based）的分页：
- `cursor`（可选，string）：上一页响应返回的 `nextCursor`。首页请求不传或为空。
- `limit`（可选，integer）：单页返回条数，默认 `20`，有效范围 `1...100`。
- 响应中的 `nextCursor` 为 `null` 或省略时，表示已到达末页。

### 1.5 统一错误格式
当 HTTP 状态码为 `4xx` 或 `5xx` 时，服务端返回如下 JSON 结构：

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

| HTTP 状态码 | 建议 `error.code` | 含义 |
| --- | --- | --- |
| 400 | `BAD_REQUEST` | 请求参数缺失或格式非法 |
| 401 | `UNAUTHORIZED` | 缺少凭据或凭据无效 |
| 403 | `FORBIDDEN` | 已认证但无访问权限 |
| 404 | `NOT_FOUND` | 目录、条目或可播放资源不存在 |
| 429 | `RATE_LIMITED` | 请求频率超限 |
| 500 | `INTERNAL_ERROR` | 服务端内部错误 |
| 503 | `UNAVAILABLE` | 服务暂时不可用 |

---

## 2. 端点定义

### 2.1 获取服务清单：`GET /v1/manifest`
返回服务元信息、鉴权说明与可用目录列表。

**响应示例（`200 OK`）：**
```json
{
  "id": "home-nas-provider",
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
- `auth.type`：`none`、`bearer` 或 `header`。当取值为 `header` 时，可通过 `auth.headerName` 指定请求头名称（如 `X-API-Key`）。
- `searchCatalogId`（string，可选）：服务端可选声明的聚合搜索虚拟目录 ID。客户端在未指定具体目录执行全局搜索时，优先调用 `GET /v1/catalog/{searchCatalogId}?q=...`，避免对多目录扇出并发请求；省略或为空时回退至首个目录。
- `catalogs[].kind`：`movie`、`series`、`video` 或 `mixed`。

### 2.2 浏览与搜索目录：`GET /v1/catalog/{catalogId}`
获取指定目录的媒体摘要列表，支持关键字过滤与游标分页。

**路径参数**：
- `catalogId`（string，必填）：来自 `manifest.catalogs[].id` 或 `manifest.searchCatalogId`。

**查询参数**：
- `q`（string，可选）：搜索关键词。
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
      "overview": "A nature documentary series.",
      "rating": 9.4,
      "genres": ["Documentary", "Nature"]
    }
  ],
  "nextCursor": "eyJvZmZzZXQiOjIwfQ",
  "totalCount": 128
}
```

### 2.3 获取媒体详情：`GET /v1/meta/{itemId}`
返回单个媒体条目的完整元数据。对于 `movie` 或 `video` 类型，通常直接提供 `playableId`；对于 `series` 类型，提供按季组织的 `seasons` 与 `episodes` 列表。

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
  "overview": "A nature documentary series.",
  "rating": 9.4,
  "genres": ["Documentary", "Nature"],
  "cast": ["David Attenborough"],
  "directors": ["Alastair Fothergill"],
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
          "durationSeconds": 3000,
          "playableId": "play-101-s01e01"
        }
      ]
    }
  ]
}
```

### 2.4 解析播放流：`GET /v1/streams/{playableId}`
返回指定可播放资源的一个或多个直连媒体流，以及可选的外挂字幕与片头/片尾跳过时间段。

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

### 2.5 字幕、直链过期提示与片头/片尾时间范围说明
- `subtitles`（可选数组）：每个字幕轨道包含 `id`、`label`、`url`（必须为 `http`/`https` 绝对地址），以及可选的 BCP 47 语言代码 `language`、格式 `format`（`srt`、`ass`、`ssa`、`vtt`）和同源请求头 `headers`（`Record<string, string>`，用于受保护字幕拉取）。
- `expiresAt`（可选 string，ISO-8601 UTC 时间戳，支持带或不带小数秒，如 `2026-12-30T14:00:00Z`）：标识动态直链或签名代理流的有效截止时间。客户端在达到该时间、遇到 `403` 或暂停后恢复播放时，可自动重新调用 `GET /v1/streams/{playableId}` 获取最新直链；省略或为 `null` 表示无显式过期时间。
- `intro` / `outro`（可选 `TimeRange` 对象）：单位为秒，需满足 `0 <= startSeconds < endSeconds`。客户端据此提供跳过片头或自动切下一集提示。
