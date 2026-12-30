# BeamFeed v1

[简体中文](README.zh-CN.md) | **English** | [GitHub](https://github.com/evebeam/beamfeed)

A lightweight, stateless, read-only HTTP/JSON media feed specification (OpenAPI 3.1) for exposing personal local media libraries, NAS archives, self-hosted media gateways, and AI-agent-managed collections to media players.

## Core Design Principles

1. **Frozen 4-Endpoint Read-Only Boundary**: The entire `v1` surface consists of four stateless `GET` endpoints (`GET /v1/manifest`, `GET /v1/catalog/{catalogId}`, `GET /v1/meta/{itemId}`, `GET /v1/streams/{playableId}`), with no write mutations, server-side session state, or remote script execution.
2. **Dual-Layer `headers` for Direct Playback**: `StreamOption.headers` and `SubtitleTrack.headers` carry per-resource HTTP headers independently, allowing clients to fetch authenticated media streams and external subtitles directly without an intermediate media proxy.
3. **Native `intro`/`outro` Markers and `expiresAt` Hints**: Streams can declare optional intro/outro skip ranges (`TimeRange`) and dynamic URL expiration timestamps (`expiresAt`), allowing clients to offer skip actions and automatically re-resolve `/v1/streams/{playableId}` upon expiration, `403` responses, or playback resume.
4. **RFC 3986 `#token=` Single-URL Quick Connect**: Connection credentials can be passed in a single URL fragment (`http(s)://host[:port]#token=...`), which is never transmitted in HTTP requests. Clients strip `#fragment` immediately after parsing and store tokens exclusively in system secure credential storage.
5. **Stable Identifiers Decoupled from Dynamic Streams**: Catalog `id` and `playableId` remain stable across sessions for favorites, playback progress, and sync, while concrete stream URLs are resolved on demand at playback time.

## Specification

| Document | Description |
| --- | --- |
| [spec/openapi-v1.yaml](spec/openapi-v1.yaml) | Machine-readable OpenAPI 3.1.0 contract |
| [spec/beamfeed-v1.en.md](spec/beamfeed-v1.en.md) | Normative specification (English) |
| [spec/beamfeed-v1.md](spec/beamfeed-v1.md) | Normative specification (Simplified Chinese) |

### Endpoints Overview

| Method & Path | Purpose |
| --- | --- |
| `GET /v1/manifest` | Service metadata, authentication mode, catalogs, and optional `searchCatalogId` |
| `GET /v1/catalog/{catalogId}` | Cursor-paginated catalog browsing (`cursor`, `limit`) and keyword search (`q`) |
| `GET /v1/meta/{itemId}` | Full metadata for a movie, video, or multi-season series |
| `GET /v1/streams/{playableId}` | Direct stream options, request headers, external subtitles, `expiresAt`, and `intro`/`outro` ranges |

## Quick Start

This repository includes a zero-dependency Python 3 reference server ([examples/local-folder-provider/server.py](examples/local-folder-provider/server.py)) that serves a local media directory with HTTP `Range` streaming, external subtitle matching (`.srt`, `.ass`, `.ssa`, `.vtt`), and Bearer authentication.

Start the reference provider pointing to a local folder:

```bash
python3 examples/local-folder-provider/server.py --dir /path/to/your/media
```

The server prints a random Bearer token and a single-URL quick-connect string. Verify the connection with `curl`:

```bash
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8787/v1/manifest
```

See [examples/local-folder-provider/README.md](examples/local-folder-provider/README.md) for all CLI options and directory layout rules.

## Conformance Testing

Run the zero-dependency standard-library test suite:

```bash
python3 -m unittest discover -s tests -v
```

## Repository Structure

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

## Scope & Acceptable Use

BeamFeed is strictly a read-only metadata and direct-link transport specification intended for **personal media libraries, self-hosted NAS/storage systems, and lawfully authorized media services**.

- This repository contains **no built-in media sources, content indexes, or third-party service integrations**.
- The protocol defines **no remote code execution, plugin runtime, or client-side scripting mechanism**.
- Operators and developers deploying a provider server are solely responsible for ensuring they hold the necessary rights and authorization for all media they expose.

## License

Licensed under the [MIT License](LICENSE).
