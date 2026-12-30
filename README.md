# BeamFeed v1

[简体中文](README.zh-CN.md) | **English** | [GitHub](https://github.com/evebeam/beamfeed)

A language-agnostic, lightweight, stateless, read-only HTTP/JSON media feed specification (OpenAPI 3.1) for exposing personal local media libraries, NAS archives, self-hosted media gateways, and AI-agent-managed collections to media players.

The normative specification and OpenAPI 3.1 schema live in [`spec/`](spec/). The zero-dependency Python scripts under [`examples/`](examples/) and [`tests/`](tests/) are provided solely as a runnable reference implementation and conformance test suite; servers and clients can be implemented in any language.

## Core Design Principles

1. **Frozen 4-Endpoint Read-Only Boundary**: The entire `v1` surface consists of four stateless `GET` endpoints (`GET /v1/manifest`, `GET /v1/catalog/{catalogId}`, `GET /v1/meta/{itemId}`, `GET /v1/streams/{playableId}`). Clients ignore unknown optional fields and tolerate both omission and `null` for all optional fields.
2. **Four-Scope Credential Isolation & Dual-Layer `headers`**: Credentials are strictly isolated across API, image, media stream, and external subtitle scopes without cross-origin inheritance. `StreamOption.headers` and `SubtitleTrack.headers` carry explicit per-resource headers so clients fetch media streams and protected subtitles directly without an intermediate proxy.
3. **Native `intro`/`outro` Markers, `expiresAt` Hints & HTTP `Range` (`206`)**: Single-file stream URLs support HTTP byte `Range` (`206 Partial Content`), `/v1/streams/{playableId}` returns `Cache-Control: no-store`, and metadata endpoints support optional `ETag` / `Vary: Accept-Language` / `304 Not Modified`.
4. **RFC 3986 `#token=` Single-URL Quick Connect**: Quick-connect credentials pass strictly through the URL fragment (`http(s)://host[:port]#token=...`) with RFC 3986 percent-encoding, never sent over HTTP. Clients strip `#fragment` immediately and store tokens exclusively in system secure credential storage.
5. **Stable Identifiers Decoupled from Dynamic Streams**: Instance-unique `manifest.id`, provider-unique `itemId`, timeline-scoped `playableId`, and refresh-stable stream/subtitle `id` values remain stable across sessions while stream URLs resolve dynamically on demand.

## Non-Goals

BeamFeed v1 intentionally excludes:
- Write mutations, favorites editing, playback progress write-back, or user state sync;
- Server-side transcoding sessions or stateful playback machines;
- Complex query languages or custom filtering DSLs;
- OAuth2 flows, DRM key exchange, remote scripting/plugin runtimes, danmaku feeds, or mandatory server-side media probing.

## Specification

| Document | Description |
| --- | --- |
| [spec/openapi-v1.yaml](spec/openapi-v1.yaml) | Machine-readable OpenAPI 3.1.0 contract |
| [spec/beamfeed-v1.en.md](spec/beamfeed-v1.en.md) | Normative specification (English) |
| [spec/beamfeed-v1.md](spec/beamfeed-v1.md) | Normative specification (Simplified Chinese) |

### Endpoints Overview

| Method & Path | Purpose |
| --- | --- |
| `GET /v1/manifest` | Instance metadata, authentication descriptor (`401` bootstrap via `details.auth`), catalogs, and optional `searchCatalogId` |
| `GET /v1/catalog/{catalogId}` | Cursor-paginated catalog browsing (`cursor`, `limit`) and RFC 3986 keyword search (`q`) |
| `GET /v1/meta/{itemId}` | Full metadata for a movie, video, or multi-season series (`externalIds`, `airDate`, `posterAspect`, `updatedAt`) |
| `GET /v1/streams/{playableId}` | Direct stream options (`Cache-Control: no-store`), `sizeBytes`/`dynamicRange`/`fps`, isolated headers, subtitles, `expiresAt`, and `intro`/`outro` ranges |

## Quick Start

This repository includes a zero-dependency Python 3 reference server ([examples/local-folder-provider/server.py](examples/local-folder-provider/server.py)) that serves a local media directory with instance-unique `manifest.id`, HTTP `Range` (`206`) streaming, `ETag`/`304` conditional caching, BCP 47 + `.forced`/`.default`/`.sdh`/`.hi` external subtitle matching, and Bearer authentication with `401` `details.auth` bootstrap hints.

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
