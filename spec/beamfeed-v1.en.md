# BeamFeed v1 Specification

BeamFeed v1 is a lightweight, stateless, read-only HTTP JSON open protocol for self-hosted and personal media services (repository: <https://github.com/evebeam/beamfeed>). Servers implementing this specification connect directly to BeamFeed-compatible clients (including Evebeam) to provide catalog browsing, aggregated search, metadata retrieval, and direct media stream playback.

The key words **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, and **MAY** in this document are to be interpreted as described in RFC 2119 and RFC 8179.

## 0. Frozen Protocol Boundary, Core Principles & Non-Goals

### 0.1 Frozen Boundary & Backward Compatibility
- The `v1` protocol freezes four stateless, read-only `GET` endpoints and their required response structures. Any breaking change requires a new major version path prefix (such as `/v2`).
- Within the `apiVersion: "1"` lifecycle, servers may introduce only backward-compatible optional field additions.
- Clients parsing `apiVersion: "1"` responses **MUST** ignore unknown optional fields and **MUST** tolerate both omission and explicit `null` for all optional fields.

### 0.2 Core Design Principles
1. **Four Stateless Read-Only `GET` Endpoints**: Defines only `GET /v1/manifest`, `GET /v1/catalog/{catalogId}`, `GET /v1/meta/{itemId}`, and `GET /v1/streams/{playableId}`, with no server-side session state dependency.
2. **Four-Scope Credential Isolation & Dual-Layer `headers`**: Strictly isolates credentials across API, image, media stream, and external subtitle scopes; `StreamOption.headers` and `SubtitleTrack.headers` carry explicit per-resource headers so clients fetch media streams and protected subtitles directly without proxying.
3. **Native `intro`/`outro` Skip Ranges & `expiresAt` Refresh Hints**: Servers can attach intro/outro skip segments and dynamic URL expiration timestamps. Clients use these fields to offer skip controls and automatically re-resolve `/v1/streams/{playableId}` on expiration, `403` responses, or playback resume.
4. **RFC 3986 `#token=` Single-URL Quick Connect**: Quick-connect credentials are passed strictly via the URL fragment, which is never sent in HTTP requests. Clients strip `#fragment` immediately after parsing and store tokens exclusively in system secure credential storage.
5. **Stable Identifiers Decoupled from Dynamic Streams**: Server instance `manifest.id`, item `itemId`, timeline `playableId`, and track `id` values remain stable, while concrete stream URLs are resolved dynamically on demand.

### 0.3 Non-Goals
BeamFeed v1 explicitly excludes:
- Write mutations, favorites editing, playback progress write-back, or cross-device user state synchronization;
- Server-side transcoding sessions, adaptive transcode negotiation, or stateful playback session machines;
- Complex query languages, graph queries, or custom filtering DSLs;
- Interactive OAuth2 authorization flows, DRM key exchange, remote scripting/plugin runtimes, danmaku/bullet-comment feeds, or mandatory server-side media probing.

---

## 1. General Conventions

### 1.1 Transport, Encoding, URI Schemes & Path Identifiers
- **Protocol & Global URI Scheme Redline**: Service base URLs, all media stream URLs (`StreamOption.url`), external subtitle URLs (`SubtitleTrack.url`), and image URLs (`posterURL`, `backdropURL`, `stillURL`) **MUST** be absolute `http://` (local networks) or `https://` (recommended) URIs. Clients **MUST** reject every other scheme (including `file://`, `edl://`, `lavfi://`, `javascript:`, `data:`, etc.).
- **Data Format**: API requests and responses use UTF-8 encoded `application/json`.
- **Path Prefix**: All API endpoints use the `/v1` path prefix appended to the user-configured base URL (with trailing slashes removed).
- **Path Identifier Character Set**: `catalogId`, `itemId`, and `playableId` **SHOULD** use the URL-path-safe character set `^[A-Za-z0-9._~-]+$` with a maximum length of `256` characters, and **MUST NOT** contain `/`, `\`, `?`, `#`, or control characters.
- **RFC 3986 Percent-Encoding**: Quick-connect fragment parameters (such as `#token=`) and query parameters (such as `q=`) use **RFC 3986 percent-encoding** (`%20` for space; literal `+` stays `+` or is encoded as `%2B`). Implementations **MUST NOT** apply `application/x-www-form-urlencoded` `+`-to-space decoding, preventing corruption of Base64 `+` tokens or queries such as `C++`.
- **Response Size & Timeouts**: Clients enforce a per-response payload limit (default 10 MiB) and request timeouts. Servers should control page size with cursor pagination.

### 1.2 Identifier Stability & Timeline Identity
- **Instance-Unique `manifest.id`**: `manifest.id` **MUST** be a stable, unique identifier per server instance (for example, derived from the configured root path, database identifier, or a persisted UUID). Servers **MUST NOT** hardcode a static constant shared across independent deployments, which causes multi-instance collisions.
- **Provider-Unique `itemId`**: `itemId` **MUST** be stable and unique across all catalogs within a provider instance.
- **Timeline-Scoped `playableId`**: `playableId` anchors a **single playback timeline**. Multiple quality tiers, containers, or mirrors of the exact same cut share one `playableId`; distinct cuts (such as theatrical vs. director's cut) **MUST** use distinct `playableId` values.
- **Stable Track IDs Across Refreshes & Resume Semantics**: `StreamOption.id` and `SubtitleTrack.id` **MUST** remain stable across repeated `GET /v1/streams/{playableId}` refreshes. After expiration or refresh, clients re-anchor to the active track by `StreamOption.id` and resume strictly by **playback timestamp** (clients **MUST NOT** reuse byte offsets across encodings or stream refreshes). On direct-link failure, clients coalesce concurrent refresh requests and retry `/v1/streams/{playableId}` at most once per failure.

### 1.3 Authentication, 401 Bootstrap & Four-Scope Credential Isolation
- **Authentication Modes**:
  - `none`: Anonymous access. Omitting `manifest.auth` is equivalent to `{"type": "none"}`.
  - `bearer`: The client sends `Authorization: Bearer <token>`.
  - `header`: The client sends the explicitly configured header or `manifest.auth.headerName`; when `type == "header"` and `headerName` is omitted, it defaults to `X-API-Key`.
- **`/v1/manifest` `401` Bootstrap Discovery**: When a protected `GET /v1/manifest` endpoint returns `401 UNAUTHORIZED`, the server **SHOULD** return an `AuthDescriptor` in `error.details.auth` (for example, `{"type": "header", "headerName": "X-API-Key"}`). Explicit client configuration or quick-connect `#header=` takes precedence over server hints; clients **MUST NOT** blindly probe or guess alternative header names on authentication failure.
- **Four-Scope Credential Isolation**: The protocol enforces strict separation across four credential scopes with no cross-origin credential inheritance:
  1. **API Scope (`/v1/*`)**: Carries only the configured or manifest-declared provider authentication header.
  2. **Image Scope (`posterURL`, `backdropURL`, `stillURL`)**: Clients **MUST NOT** send provider authentication headers to cross-origin image URLs.
  3. **Media Stream Scope (`StreamOption.url`)**: Carries only headers explicitly declared in `StreamOption.headers`; clients **MUST NOT** implicitly attach provider authentication headers to cross-origin stream URLs.
  4. **External Subtitle Scope (`SubtitleTrack.url`)**: External subtitles are standalone static text resources fetched separately by the client using only the headers explicitly declared in `SubtitleTrack.headers`; clients **MUST NOT** inherit global video stream authentication headers or `StreamOption.headers`.
- **Header Security Redline**: Header names in `StreamOption.headers` and `SubtitleTrack.headers` **MUST** conform to RFC 7230 token syntax, and header names and values **MUST NOT** contain `CR` (`\r`), `LF` (`\n`), or `NUL` (`\0`) control characters. Clients **MUST** reject and strip attempts to override protected transport headers: `Host`, `Range`, `Content-Length`, `Transfer-Encoding`, `Connection`, and any `Proxy-*` header.
- **Cross-Origin `302` Redirect Warning**: If a server-hosted stream redirects (`302`/`307`) across origins to an object-storage presigned URL (such as S3, R2, or OSS), player engines carrying `Authorization` (such as `libmpv` or FFmpeg) may forward that header to the target host, leaking credentials and causing `400 Bad Request` signature conflicts. Servers should return the final direct URL directly from `/v1/streams/{playableId}` or issue headerless short-lived signed URLs.

### 1.4 Single-URL Quick Connect Format (Fragment Convention)
To support one-step client onboarding, a server may provide a single connection URL containing a URL fragment:

```text
http(s)://<host>[:<port>][/<base-path>]#token=<token>[&name=<encoded-name>][&header=<header-name>]
```

- **Fragment-Only Credentials (`#...`)**: URL fragments are never sent in HTTP requests or written to proxy access logs.
- **Parameters** (RFC 3986 percent-encoded key-value pairs; `%20` for space, `+` kept literal or encoded as `%2B`):
  - `token` (optional, string): Authentication token, trimmed of leading/trailing whitespace; **MUST NOT** contain `CR`, `LF`, or `NUL` control characters.
  - `name` (optional, string): Suggested display name for the provider (UTF-8 RFC 3986 percent-encoded).
  - `header` (optional, string): Custom HTTP header name; **MUST** conform to RFC 7230 token syntax and must not override `Host`, `Range`, `Content-Length`, `Transfer-Encoding`, `Connection`, or `Proxy-*`. Defaults to `Authorization: Bearer <token>` when omitted.
- **Client Security Requirements**:
  - Clients **MUST** reject URLs containing `user:pass@` userinfo.
  - After parsing, clients **MUST** immediately strip `#fragment`, persist only the clean `http(s)://...` base URL, store `token` exclusively in system secure credential storage (such as Keychain), and never write `token` to databases or logs.

### 1.5 Pagination, Caching, Localization & Backoff
- **Cursor Pagination**: Catalog browsing and search endpoints use opaque cursor-based pagination:
  - `cursor` (optional, string): The `nextCursor` value returned by the previous page; omit for the first page.
  - `limit` (optional, integer): Maximum items per page (`1...100`, default `20`).
  - Servers **MUST NOT** return an empty string `nextCursor: ""` (or `searchCatalogId: ""`). Omit `nextCursor` or return `null` on the final page.
  - Clients **MUST** stop paginating immediately when `nextCursor` is omitted, `null`, `""`, or repeats a previously seen cursor.
  - When a cursor is malformed or expired, the server **MUST** return HTTP `400` with `error.code` set to `INVALID_CURSOR` (or `BAD_REQUEST` / `INVALID_REQUEST` with a machine-readable `details.reason`, such as `{"reason": "INVALID_CURSOR"}`).
- **Localization & Conditional Caching**:
  - Clients **MAY** send standard `Accept-Language` headers to request localized metadata.
  - Servers **MAY** return `ETag` and `Vary: Accept-Language` on `GET /v1/manifest`, `GET /v1/catalog/{catalogId}`, and `GET /v1/meta/{itemId}`, and respond with `304 Not Modified` when `If-None-Match` matches.
  - Responses to `GET /v1/streams/{playableId}` **MUST** include `Cache-Control: no-store`.
- **Rate Limiting & Backoff**: On `429 RATE_LIMITED` and `503 UNAVAILABLE`, servers **SHOULD** send a standard HTTP `Retry-After` header, and clients **MUST** honor it for backoff.

### 1.6 Standard Error Format
For any `4xx` or `5xx` HTTP response from an API endpoint, the server returns the following JSON `ErrorEnvelope` structure:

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

| HTTP Status | Recommended `error.code` | Meaning & Notes |
| --- | --- | --- |
| 400 | `BAD_REQUEST` / `INVALID_CURSOR` / `INVALID_REQUEST` | Missing/invalid parameter or expired cursor (optional `details.reason`) |
| 401 | `UNAUTHORIZED` | Missing or invalid credentials (`/v1/manifest` should include `details.auth`) |
| 403 | `FORBIDDEN` | Authenticated but not authorized |
| 404 | `NOT_FOUND` | Catalog, item, or playable resource does not exist (or no stream available) |
| 429 | `RATE_LIMITED` | Request rate limit exceeded (should include `Retry-After`) |
| 500 | `INTERNAL_ERROR` | Internal server error |
| 503 | `UNAVAILABLE` | Service temporarily unavailable (should include `Retry-After`) |

> Error responses from direct media stream URLs (`StreamOption.url`) or external subtitle URLs (`SubtitleTrack.url`) are not required to conform to BeamFeed JSON `ErrorEnvelope`.

---

## 2. Endpoints

### 2.1 Fetch Provider Manifest: `GET /v1/manifest`
Returns service metadata, authentication descriptor, and available catalogs. Supports optional `ETag`, `Vary: Accept-Language`, and `304 Not Modified`.

**Example Response (`200 OK`):**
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

Field notes:
- `id` (string, required): Stable, instance-unique server identifier.
- `auth` (`AuthDescriptor`, optional): Omission is equivalent to `{"type": "none"}`. `auth.type` is `none`, `bearer`, or `header`. When `type == "header"` and `auth.headerName` is omitted, it defaults to `X-API-Key`.
- `searchCatalogId` (optional, non-empty string or `null`; empty string `""` is forbidden): Optional virtual catalog identifier for aggregated search. For global search, clients prefer `GET /v1/catalog/{searchCatalogId}?q=...`. When `searchCatalogId` is omitted or `null`, clients search only catalogs with `supportsSearch: true` (or restrict search to the currently active catalog).
- `catalogs[].kind`: `movie`, `series`, `video`, or `mixed`.
- `catalogs[].supportsSearch` (boolean, optional, default `true`): Whether the catalog supports `q` search.

### 2.2 Browse and Search a Catalog: `GET /v1/catalog/{catalogId}`
Returns a paginated list of media summaries in the specified catalog, with optional keyword filtering. Supports optional `ETag`, `Vary: Accept-Language`, and `304 Not Modified`.

**Path Parameters**:
- `catalogId` (string, required): Identifier from `manifest.catalogs[].id` or `manifest.searchCatalogId`.

**Query Parameters**:
- `q` (string, optional): RFC 3986 percent-encoded search keyword.
- `cursor` (string, optional): Opaque pagination cursor.
- `limit` (integer, optional): Page size (`1...100`, default `20`).

**Example Response (`200 OK`):**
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

Field notes (`MediaSummary`):
- `rating` (number, optional): Ten-point scale (`0.0`–`10.0`).
- `posterAspect` (string, optional): Poster aspect hint (`poster`, `landscape`, or `square`).
- `externalIds` (`ExternalIds`, optional): External catalog cross-references (`tmdb`, `imdb`, `tvdb`, `douban`, `bgm` — all optional strings).
- `addedAt` / `updatedAt` (string, optional): ISO-8601 UTC timestamps indicating library addition and last update times.

### 2.3 Fetch Media Metadata: `GET /v1/meta/{itemId}`
Returns detailed metadata for a single media item. Items of kind `movie` or `video` typically provide `playableId` directly; items of kind `series` provide `seasons` containing `episodes`. Supports optional `ETag`, `Vary: Accept-Language`, and `304 Not Modified`.

**Path Parameters**:
- `itemId` (string, required): Item identifier from a catalog entry's `id`.

**Example Response (`200 OK`):**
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

Field notes (`MediaDetail` / `Episode`):
- `MediaDetail` supports the same optional `rating` (`0.0`–`10.0`), `externalIds`, `addedAt`, `updatedAt`, and `posterAspect` fields as `MediaSummary`.
- `Episode.airDate` (string, optional): Original air date formatted as `YYYY-MM-DD`.

### 2.4 Resolve Playable Streams: `GET /v1/streams/{playableId}`
Returns one or more direct media stream options for a playable resource, along with optional external subtitles and intro/outro skip ranges.

- Responses **MUST** include `Cache-Control: no-store`.
- `streams` is a non-empty array (`minItems: 1`). When no playable stream is available, the server **MUST** return `404 NOT_FOUND` or `503 UNAVAILABLE` rather than an empty list.
- **Single-File HTTP `Range` Contract**: Every single-file media stream URL **MUST** support HTTP byte `Range` requests (`206 Partial Content` with `Accept-Ranges: bytes` and `Content-Range`) to enable seeking and resumable playback.

**Path Parameters**:
- `playableId` (string, required): Playable identifier from `MediaSummary.playableId`, `MediaDetail.playableId`, or `Episode.playableId`.

**Example Response (`200 OK`):**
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

#### Optional Stream Technical Metadata & Recommended Vocabularies
- `sizeBytes` (integer, optional, `>= 0`): Total file size in bytes.
- `dynamicRange` (string, optional): Dynamic range hint (`sdr`, `hdr10`, `hdr10plus`, `dovi`, or `hlg`).
- `fps` (number, optional, `> 0`): Video frame rate (e.g. `23.976`, `24`, `25`, `30`, `60`).
- Recommended lowercase vocabularies (open conventions, not closed enums):
  - `container`: `mp4`, `mkv`, `mov`, `m4v`, `webm`, `avi`, `ts`, `m2ts`, `hls`, `dash`
  - `videoCodec`: `h264`, `hevc`, `av1`, `vp9`, `mpeg2`
  - `audioCodec`: `aac`, `ac3`, `eac3`, `dts`, `truehd`, `flac`, `opus`, `mp3`

### 2.5 Subtitles, Expiration Hints & Intro/Outro Ranges
- `subtitles` (optional array): Each track provides a refresh-stable `id`, `label`, `url` (absolute `http://` or `https://` URI), and optional BCP 47 `language`, `format` (`srt`, `ass`, `ssa`, `vtt`), boolean flags `forced`, `default`, `hearingImpaired`, and explicit request `headers` (`Record<string, string>`). External subtitles are standalone static text resources fetched separately using only their explicit `headers`, without inheriting global video stream authentication headers.
- `expiresAt` (optional string or `null`, ISO-8601 UTC timestamp with or without fractional seconds, e.g. `2026-12-30T14:00:00Z`): Expiration time for a dynamic or signed stream URL. On expiration, `403`, or playback resume, clients re-request `GET /v1/streams/{playableId}`, re-anchor by `StreamOption.id`, and resume by playback timestamp (never by byte offset across encodings), coalescing and retrying at most once per direct-link failure. Omitting this field or setting it to `null` indicates no explicit expiration time.
- `intro` / `outro` (optional `TimeRange` object): Measured in seconds, satisfying `0 <= startSeconds < endSeconds`. Clients use these ranges to offer skip-intro or next-episode controls and **MUST** silently ignore invalid (negative, inverted, non-finite) or overlong ranges (such as exceeding media duration) to prevent playback loops.
