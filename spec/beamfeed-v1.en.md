# BeamFeed v1 Specification

BeamFeed v1 is a lightweight, read-only HTTP JSON protocol for self-hosted and personal media services (repository: <https://github.com/evebeam/beamfeed>). Servers implementing this specification connect directly to BeamFeed-compatible clients (including Evebeam) to provide catalog browsing, aggregated search, metadata retrieval, and direct media stream playback.

## 0. Frozen Protocol Boundary & Core Design Principles

The `v1` protocol freezes four read-only `GET` endpoints and their required response structures. It intentionally excludes write operations, playback state synchronization, server-side script execution, and stateful session workflows. Within `v1`, only backward-compatible optional field additions are permitted; any breaking change requires a new major path prefix (such as `/v2`).

This protocol follows five core design principles:

1. **Four Stateless Read-Only `GET` Endpoints**: Defines only `GET /v1/manifest`, `GET /v1/catalog/{catalogId}`, `GET /v1/meta/{itemId}`, and `GET /v1/streams/{playableId}`, with no server-side session state requirement.
2. **Dual-Layer `headers` for Direct Playback Without Proxying**: `StreamOption.headers` and `SubtitleTrack.headers` independently carry request headers so clients fetch media streams and protected external subtitles directly without an intermediate proxy.
3. **Native `intro`/`outro` Skip Ranges and `expiresAt` Refresh Hints**: Servers can attach intro/outro skip segments and dynamic stream expiration timestamps. Clients use these fields to offer skip controls and automatically re-request `/v1/streams/{playableId}` upon expiration, `403` responses, or playback resume.
4. **RFC 3986 `#token=` Single-URL Quick Connect**: Quick-connect credentials are passed strictly via the URL fragment, which is never transmitted in HTTP requests. Clients strip `#fragment` immediately after parsing and store credentials in the system secure credential store.
5. **Stable Identifiers Decoupled from Dynamic Streams**: Catalog item `id` and playable resource `playableId` remain stable over time for favorites, watch progress, and cross-device association; concrete direct stream URLs are resolved dynamically when playback begins.

## 1. General Conventions

### 1.1 Transport and Encoding
- **Protocol**: Only `https` (recommended) and `http` (for local networks) are permitted. Clients reject any scheme other than `http` or `https`.
- **Format**: Requests and responses use UTF-8 encoded `application/json`.
- **Path Prefix**: All endpoints use the `/v1` path prefix appended to the user-configured base URL (with trailing slashes removed).
- **Response Size and Timeouts**: Clients enforce a per-response payload limit (default 10 MiB) and request timeouts. Servers should control page size using cursor pagination.

### 1.2 Authentication
A server may allow anonymous access or require token authentication using either of the following standard methods:
1. **Bearer Token**: The client sends `Authorization: Bearer <token>`.
2. **Custom Header**: The client sends a user-configured or manifest-declared header, such as `X-API-Key: <token>`.

When authentication fails, the server returns HTTP `401 Unauthorized` or `403 Forbidden` with the standard error envelope.

### 1.3 Single-URL Quick Connect Format (Fragment Convention)
To support one-step client onboarding, a server may provide a single connection URL containing a URL fragment:

```text
http(s)://<host>[:<port>][/<base-path>]#token=<token>[&name=<encoded-name>][&header=<header-name>]
```

- **Fragment-Only Credentials (`#...`)**: URL fragments are never sent in HTTP requests or written to proxy access logs.
- **Parameters** (percent-encoded query key-value pairs inside the fragment):
  - `token` (optional, string): Authentication token, trimmed of leading/trailing whitespace, must not contain `CR`, `LF`, or `NUL` control characters.
  - `name` (optional, string): Suggested display name for the provider (UTF-8 percent-encoded).
  - `header` (optional, string): Custom HTTP header name (must conform to RFC 7230 token syntax and must not override `Host`, `Content-Length`, or `Transfer-Encoding`). Defaults to `Authorization: Bearer <token>` when omitted.
- **Client Security Requirements**:
  - Clients must reject URLs containing `user:pass@` userinfo.
  - After parsing, clients must **immediately strip `#fragment`**, persist only the clean `http(s)://...` base URL, store `token` exclusively in system secure credential storage (such as Keychain), and never write `token` to databases or logs.

### 1.4 Pagination
Catalog browsing and search endpoints use opaque cursor-based pagination:
- `cursor` (optional, string): The `nextCursor` value returned by the previous page. Omit or leave empty for the first page.
- `limit` (optional, integer): Maximum items per page. Defaults to `20`; valid range is `1...100`.
- When `nextCursor` is `null` or omitted in the response, there are no further pages.

### 1.5 Standard Error Format
For any `4xx` or `5xx` HTTP response, the server returns the following JSON structure:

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

| HTTP Status | Recommended `error.code` | Meaning |
| --- | --- | --- |
| 400 | `BAD_REQUEST` | Missing or invalid request parameter |
| 401 | `UNAUTHORIZED` | Missing or invalid credentials |
| 403 | `FORBIDDEN` | Authenticated but not authorized |
| 404 | `NOT_FOUND` | Catalog, item, or playable resource does not exist |
| 429 | `RATE_LIMITED` | Request rate limit exceeded |
| 500 | `INTERNAL_ERROR` | Internal server error |
| 503 | `UNAVAILABLE` | Service temporarily unavailable |

---

## 2. Endpoints

### 2.1 Fetch Provider Manifest: `GET /v1/manifest`
Returns service metadata, authentication descriptor, and available catalogs.

**Example Response (`200 OK`):**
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

Field notes:
- `auth.type`: `none`, `bearer`, or `header`. When set to `header`, `auth.headerName` specifies the custom header name (for example, `X-API-Key`).
- `searchCatalogId` (optional, string or `null`): Optional virtual catalog identifier for aggregated search. When performing a global search without selecting a specific catalog, clients prefer `GET /v1/catalog/{searchCatalogId}?q=...` to avoid fanning out requests across multiple catalogs. When omitted or empty, clients fall back to the first catalog.
- `catalogs[].kind`: `movie`, `series`, `video`, or `mixed`.

### 2.2 Browse and Search a Catalog: `GET /v1/catalog/{catalogId}`
Returns a paginated list of media summaries in the specified catalog, with optional keyword filtering.

**Path Parameters**:
- `catalogId` (string, required): Identifier from `manifest.catalogs[].id` or `manifest.searchCatalogId`.

**Query Parameters**:
- `q` (string, optional): Search keyword.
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
      "overview": "A nature documentary series.",
      "rating": 9.4,
      "genres": ["Documentary", "Nature"]
    }
  ],
  "nextCursor": "eyJvZmZzZXQiOjIwfQ",
  "totalCount": 128
}
```

### 2.3 Fetch Media Metadata: `GET /v1/meta/{itemId}`
Returns detailed metadata for a single media item. Items of kind `movie` or `video` typically provide `playableId` directly; items of kind `series` provide `seasons` containing `episodes`.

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

### 2.4 Resolve Playable Streams: `GET /v1/streams/{playableId}`
Returns one or more direct media stream options for a playable resource, along with optional external subtitles and intro/outro skip ranges.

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

### 2.5 Subtitles, Expiration Hints, and Intro/Outro Ranges
- `subtitles` (optional array): Each subtitle track includes `id`, `label`, and `url` (an absolute `http` or `https` URI), plus optional BCP 47 `language`, `format` (`srt`, `ass`, `ssa`, `vtt`), and per-subtitle request `headers` (`Record<string, string>`) for authenticated subtitle downloads.
- `expiresAt` (optional string or `null`, ISO-8601 UTC timestamp with or without fractional seconds, e.g. `2026-12-30T14:00:00Z`): Expiration time for a dynamic or signed stream URL. Clients may automatically re-request `GET /v1/streams/{playableId}` when the timestamp is reached, on HTTP `403`, or when resuming paused playback. Omitting this field or setting it to `null` indicates no explicit expiration time.
- `intro` / `outro` (optional `TimeRange` object): Measured in seconds, satisfying `0 <= startSeconds < endSeconds`. Clients use these ranges to offer skip-intro prompts or next-episode transitions.
