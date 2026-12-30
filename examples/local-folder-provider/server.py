#!/usr/bin/env python3
"""Reference BeamFeed v1 server for a local folder.

Zero external dependencies (Python 3.11+ standard library only).
Exposes a local directory of personal media files through the 4 read-only
v1 endpoints plus an authenticated HTTP Range media endpoint.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

API_VERSION = "1"
SERVER_VERSION = "1.0.0"
SEARCH_CATALOG_ID = "_search"
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
STREAM_CHUNK_SIZE = 64 * 1024

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".mov",
    ".m4v",
    ".webm",
    ".avi",
    ".ts",
    ".m2ts",
}

SUBTITLE_EXTENSIONS = {
    ".srt": "srt",
    ".ass": "ass",
    ".ssa": "ssa",
    ".vtt": "vtt",
}

MIME_OVERRIDES = {
    ".mp4": "video/mp4",
    ".m4v": "video/x-m4v",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".srt": "application/x-subrip; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
    ".ass": "text/plain; charset=utf-8",
    ".ssa": "text/plain; charset=utf-8",
}

YEAR_SUFFIX_RE = re.compile(r"\s*\((19\d{2}|20\d{2})\)\s*$")
SE_PATTERN_RE = re.compile(r"(?i)(?:^|[\s._-])S(\d{1,2})E(\d{1,3})(?:$|[\s._-])")
ALT_SE_PATTERN_RE = re.compile(r"(?i)(?:^|[\s._-])(\d{1,2})x(\d{1,3})(?:$|[\s._-])")
SEASON_DIR_RE = re.compile(r"(?i)^(?:season|s)\s*0*(\d{1,2})$")
RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
BCP47_TAG_RE = re.compile(
    r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|\d{3}))?(?:-(?:[A-Za-z0-9]{5,8}|\d[A-Za-z0-9]{3}))*$"
)
SUBTITLE_FLAG_TOKENS = {"forced", "default", "sdh", "hi"}


def short_hash(value: str, length: int = 16) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]


def format_utc_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rfc3986_query(query: str) -> Dict[str, List[str]]:
    """Parse query string using RFC 3986 percent-decoding (+ stays literal)."""
    params: Dict[str, List[str]] = {}
    if not query:
        return params
    for pair in query.split("&"):
        if not pair:
            continue
        if "=" in pair:
            raw_key, raw_val = pair.split("=", 1)
        else:
            raw_key, raw_val = pair, ""
        key = urllib.parse.unquote(raw_key)
        val = urllib.parse.unquote(raw_val)
        params.setdefault(key, []).append(val)
    return params


def parse_subtitle_suffix(suffix: str) -> Tuple[Optional[str], bool, bool, bool]:
    """Extract BCP 47 language tag and subtitle flags from dot-separated suffix."""
    if not suffix:
        return None, False, False, False
    forced = False
    is_default = False
    hearing_impaired = False
    language: Optional[str] = None
    for token in suffix.split("."):
        cleaned = token.strip()
        if not cleaned:
            continue
        lowered = cleaned.lower()
        if lowered == "forced":
            forced = True
        elif lowered == "default":
            is_default = True
        elif lowered in ("sdh", "hi"):
            hearing_impaired = True
        elif language is None and BCP47_TAG_RE.match(cleaned):
            language = cleaned
    return language, forced, is_default, hearing_impaired


def etag_matches(if_none_match: Optional[str], current_etag: str) -> bool:
    """Evaluate weak ETag matching per RFC 9110 Section 8.8.3.2."""
    if not if_none_match:
        return False

    def _opaque(tag: str) -> str:
        t = tag.strip()
        if t.startswith("W/") or t.startswith("w/"):
            t = t[2:].strip()
        return t

    target = _opaque(current_etag)
    for candidate in if_none_match.split(","):
        stripped = candidate.strip()
        if not stripped:
            continue
        if stripped == "*":
            return True
        if _opaque(stripped) == target:
            return True
    return False


def is_within_root(root_real: str, candidate_path: str, allow_root: bool = False) -> bool:
    """Return True iff candidate_path resolves inside root_real without escaping."""
    try:
        resolved = os.path.realpath(candidate_path)
        common = os.path.commonpath([root_real, resolved])
    except ValueError:
        return False
    if common != root_real:
        return False
    if not allow_root and resolved == root_real:
        return False
    return True


def extract_title_and_year(raw_name: str) -> Tuple[str, Optional[int]]:
    match = YEAR_SUFFIX_RE.search(raw_name)
    if match:
        title = raw_name[: match.start()].strip()
        return (title or raw_name.strip(), int(match.group(1)))
    return (raw_name.strip(), None)


def parse_season_episode(
    filename_stem: str, parent_dir_name: Optional[str]
) -> Tuple[Optional[int], Optional[int]]:
    match = SE_PATTERN_RE.search(filename_stem) or ALT_SE_PATTERN_RE.search(filename_stem)
    if match:
        return int(match.group(1)), int(match.group(2))
    if parent_dir_name:
        dir_match = SEASON_DIR_RE.match(parent_dir_name.strip())
        if dir_match:
            return int(dir_match.group(1)), None
    return None, None


def encode_cursor(offset: int) -> str:
    payload = json.dumps({"offset": offset}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> int:
    if not cursor or len(cursor) > 256:
        raise ValueError("Invalid cursor")
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid cursor") from exc
    if not isinstance(data, dict) or "offset" not in data:
        raise ValueError("Invalid cursor")
    offset = data["offset"]
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("Invalid cursor")
    return offset


def parse_byte_range(range_header: str, file_size: int) -> Optional[Tuple[int, int]]:
    """Parse a single HTTP byte range header.

    Returns (start, end) inclusive, or None if invalid/unsatisfiable.
    """
    if file_size <= 0:
        return None
    value = range_header.strip()
    if "," in value:
        return None
    match = RANGE_HEADER_RE.match(value)
    if not match:
        return None
    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        return None
    if not start_str:
        suffix_len = int(end_str)
        if suffix_len <= 0:
            return None
        start = max(0, file_size - suffix_len)
        end = file_size - 1
        return (start, end)
    start = int(start_str)
    if start >= file_size:
        return None
    if not end_str:
        end = file_size - 1
    else:
        end = min(int(end_str), file_size - 1)
    if end < start:
        return None
    return (start, end)


@dataclass
class SubtitleEntry:
    sub_id: str
    media_id: str
    label: str
    language: Optional[str]
    fmt: str
    path: str
    forced: bool = False
    default: bool = False
    hearing_impaired: bool = False


@dataclass
class PlayableEntry:
    playable_id: str
    media_id: str
    container: str
    label: str
    path: str
    size_bytes: int
    subtitles: List[SubtitleEntry]


@dataclass
class MediaFileEntry:
    media_id: str
    path: str
    content_type: str


class MediaLibrary:
    """Indexes local video files and matched external subtitles within root_dir."""

    def __init__(self, root_dir: str) -> None:
        if not os.path.isdir(root_dir):
            raise ValueError(f"Media directory does not exist: {root_dir}")
        self.root_real = os.path.realpath(root_dir)
        self.provider_id = f"local-folder-{short_hash(self.root_real, length=12)}"
        self.items_by_id: Dict[str, Dict[str, Any]] = {}
        self.summaries_all: List[Dict[str, Any]] = []
        self.summaries_movies: List[Dict[str, Any]] = []
        self.summaries_series: List[Dict[str, Any]] = []
        self.search_corpus: Dict[str, str] = {}
        self.playables: Dict[str, PlayableEntry] = {}
        self.media_files: Dict[str, MediaFileEntry] = {}
        self.scan()

    def scan(self) -> None:
        self.items_by_id.clear()
        self.summaries_all.clear()
        self.summaries_movies.clear()
        self.summaries_series.clear()
        self.search_corpus.clear()
        self.playables.clear()
        self.media_files.clear()

        entries = sorted(os.listdir(self.root_real), key=lambda s: s.lower())
        for name in entries:
            if name.startswith("."):
                continue
            full_path = os.path.join(self.root_real, name)
            if not is_within_root(self.root_real, full_path):
                continue
            resolved = os.path.realpath(full_path)
            if os.path.isfile(resolved):
                ext = os.path.splitext(name)[1].lower()
                if ext in VIDEO_EXTENSIONS:
                    self._index_movie(full_path, name)
            elif os.path.isdir(resolved):
                self._index_series(full_path, name)

        self.summaries_all.sort(key=lambda item: item["title"].lower())
        self.summaries_movies.sort(key=lambda item: item["title"].lower())
        self.summaries_series.sort(key=lambda item: item["title"].lower())

    def _rel_posix(self, path: str) -> str:
        rel = os.path.relpath(path, self.root_real)
        return rel.replace(os.sep, "/")

    def _content_type(self, path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        if ext in MIME_OVERRIDES:
            return MIME_OVERRIDES[ext]
        guessed, _ = mimetypes.guess_type(path)
        return guessed or "application/octet-stream"

    def _register_media_file(self, prefix: str, path: str) -> str:
        rel_posix = self._rel_posix(path)
        media_id = f"{prefix}-{short_hash(rel_posix)}"
        self.media_files[media_id] = MediaFileEntry(
            media_id=media_id,
            path=path,
            content_type=self._content_type(path),
        )
        return media_id

    def _find_subtitles(self, video_path: str) -> List[SubtitleEntry]:
        parent_dir = os.path.dirname(video_path)
        video_stem = os.path.splitext(os.path.basename(video_path))[0]
        video_stem_lower = video_stem.lower()
        matched: List[SubtitleEntry] = []

        try:
            siblings = sorted(os.listdir(parent_dir), key=lambda s: s.lower())
        except OSError:
            return matched

        for sibling in siblings:
            if sibling.startswith("."):
                continue
            sub_ext = os.path.splitext(sibling)[1].lower()
            if sub_ext not in SUBTITLE_EXTENSIONS:
                continue
            sub_stem = os.path.splitext(sibling)[0]
            sub_stem_lower = sub_stem.lower()
            if sub_stem_lower != video_stem_lower and not sub_stem_lower.startswith(
                video_stem_lower + "."
            ):
                continue

            sub_path = os.path.join(parent_dir, sibling)
            if not is_within_root(self.root_real, sub_path):
                continue
            if not os.path.isfile(os.path.realpath(sub_path)):
                continue

            suffix = sub_stem[len(video_stem) :].lstrip(".")
            fmt = SUBTITLE_EXTENSIONS[sub_ext]
            language, forced, is_default, hearing_impaired = parse_subtitle_suffix(suffix)
            label = f"{suffix} ({fmt.upper()})" if suffix else f"Default ({fmt.upper()})"
            rel_posix = self._rel_posix(sub_path)
            sub_id = f"sub-{short_hash(rel_posix)}"
            media_id = self._register_media_file("s", sub_path)
            matched.append(
                SubtitleEntry(
                    sub_id=sub_id,
                    media_id=media_id,
                    label=label,
                    language=language,
                    fmt=fmt,
                    path=sub_path,
                    forced=forced,
                    default=is_default,
                    hearing_impaired=hearing_impaired,
                )
            )
        return matched

    def _register_playable(self, video_path: str) -> str:
        rel_posix = self._rel_posix(video_path)
        ext = os.path.splitext(video_path)[1].lower().lstrip(".")
        playable_id = f"play-{short_hash(rel_posix)}"
        media_id = self._register_media_file("v", video_path)
        subtitles = self._find_subtitles(video_path)
        try:
            size_bytes = os.path.getsize(os.path.realpath(video_path))
        except OSError:
            size_bytes = 0
        self.playables[playable_id] = PlayableEntry(
            playable_id=playable_id,
            media_id=media_id,
            container=ext,
            label=f"Original ({ext.upper()})",
            path=video_path,
            size_bytes=size_bytes,
            subtitles=subtitles,
        )
        return playable_id

    def _index_movie(self, file_path: str, filename: str) -> None:
        stem = os.path.splitext(filename)[0]
        title, year = extract_title_and_year(stem)
        rel_posix = self._rel_posix(file_path)
        item_id = f"movie-{short_hash(rel_posix)}"
        playable_id = self._register_playable(file_path)
        try:
            updated_at = format_utc_timestamp(os.path.getmtime(os.path.realpath(file_path)))
        except OSError:
            updated_at = None

        summary: Dict[str, Any] = {
            "id": item_id,
            "title": title,
            "kind": "movie",
            "posterAspect": "poster",
            "playableId": playable_id,
        }
        detail: Dict[str, Any] = {
            "id": item_id,
            "title": title,
            "kind": "movie",
            "posterAspect": "poster",
            "playableId": playable_id,
        }
        if year is not None:
            summary["year"] = year
            detail["year"] = year
        if updated_at is not None:
            summary["updatedAt"] = updated_at
            detail["updatedAt"] = updated_at

        self.items_by_id[item_id] = detail
        self.summaries_all.append(summary)
        self.summaries_movies.append(summary)
        self.search_corpus[item_id] = f"{title} {stem}".lower()

    def _index_series(self, dir_path: str, dirname: str) -> None:
        video_files: List[str] = []
        for current_root, dirs, files in os.walk(dir_path, followlinks=False):
            dirs[:] = sorted(
                d
                for d in dirs
                if not d.startswith(".")
                and is_within_root(self.root_real, os.path.join(current_root, d))
            )
            for fname in sorted(files, key=lambda s: s.lower()):
                if fname.startswith("."):
                    continue
                ext = os.path.splitext(fname)[1].lower()
                if ext not in VIDEO_EXTENSIONS:
                    continue
                fpath = os.path.join(current_root, fname)
                if not is_within_root(self.root_real, fpath):
                    continue
                if not os.path.isfile(os.path.realpath(fpath)):
                    continue
                video_files.append(fpath)

        if not video_files:
            return

        title, year = extract_title_and_year(dirname)
        dir_rel = self._rel_posix(dir_path)
        item_id = f"series-{short_hash(dir_rel)}"

        seasons_map: Dict[int, List[Tuple[int, str, Dict[str, Any]]]] = {}
        next_ep_num: Dict[int, int] = {}
        episode_titles: List[str] = []

        for fpath in sorted(video_files, key=lambda p: self._rel_posix(p).lower()):
            stem = os.path.splitext(os.path.basename(fpath))[0]
            parent_name = os.path.basename(os.path.dirname(fpath))
            if os.path.realpath(os.path.dirname(fpath)) == os.path.realpath(dir_path):
                parent_name = None
            season_num, ep_num = parse_season_episode(stem, parent_name)
            if season_num is None:
                season_num = 1
            if ep_num is None:
                ep_num = next_ep_num.get(season_num, 1)
            next_ep_num[season_num] = max(next_ep_num.get(season_num, 1), ep_num + 1)

            rel_posix = self._rel_posix(fpath)
            ep_id = f"ep-{short_hash(rel_posix)}"
            playable_id = self._register_playable(fpath)
            episode_obj: Dict[str, Any] = {
                "id": ep_id,
                "seasonNumber": season_num,
                "episodeNumber": ep_num,
                "title": stem,
                "playableId": playable_id,
            }
            episode_titles.append(stem)
            seasons_map.setdefault(season_num, []).append((ep_num, rel_posix.lower(), episode_obj))

        seasons: List[Dict[str, Any]] = []
        for season_num in sorted(seasons_map.keys()):
            ep_list = [
                ep_obj
                for _, _, ep_obj in sorted(
                    seasons_map[season_num], key=lambda entry: (entry[0], entry[1])
                )
            ]
            seasons.append(
                {
                    "number": season_num,
                    "title": f"Season {season_num}",
                    "episodes": ep_list,
                }
            )

        mtimes: List[float] = []
        for fpath in video_files:
            try:
                mtimes.append(os.path.getmtime(os.path.realpath(fpath)))
            except OSError:
                pass
        updated_at = format_utc_timestamp(max(mtimes)) if mtimes else None

        summary: Dict[str, Any] = {
            "id": item_id,
            "title": title,
            "kind": "series",
            "posterAspect": "poster",
        }
        detail: Dict[str, Any] = {
            "id": item_id,
            "title": title,
            "kind": "series",
            "posterAspect": "poster",
            "seasons": seasons,
        }
        if year is not None:
            summary["year"] = year
            detail["year"] = year
        if updated_at is not None:
            summary["updatedAt"] = updated_at
            detail["updatedAt"] = updated_at

        self.items_by_id[item_id] = detail
        self.summaries_all.append(summary)
        self.summaries_series.append(summary)
        self.search_corpus[item_id] = " ".join([title, dirname, *episode_titles]).lower()

    def get_catalog_items(self, catalog_id: str, query: Optional[str]) -> Optional[List[Dict[str, Any]]]:
        if catalog_id in ("all", SEARCH_CATALOG_ID):
            source = self.summaries_all
        elif catalog_id == "movies":
            source = self.summaries_movies
        elif catalog_id == "series":
            source = self.summaries_series
        else:
            return None

        if not query or not query.strip():
            return source

        tokens = query.strip().lower().split()
        if not tokens:
            return source
        return [
            item
            for item in source
            if all(
                tok in self.search_corpus.get(item["id"], item["title"].lower())
                for tok in tokens
            )
        ]

    def resolve_media_file(self, media_id: str) -> Tuple[Optional[MediaFileEntry], bool]:
        """Look up a media file and re-verify symlink containment on every request.

        Returns (entry, is_safe). If entry is None, the media_id does not exist.
        If entry is present and is_safe is False, the file escaped root_real.
        """
        entry = self.media_files.get(media_id)
        if entry is None:
            return None, True
        if not is_within_root(self.root_real, entry.path):
            return entry, False
        resolved = os.path.realpath(entry.path)
        if not os.path.isfile(resolved):
            return entry, False
        return entry, True


class LocalProviderServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        library: MediaLibrary,
        provider_name: str,
        token: Optional[str],
    ) -> None:
        super().__init__(server_address, ProviderRequestHandler)
        self.library = library
        self.provider_name = provider_name
        self.token = token


def _has_unsafe_path_syntax(raw_path: str) -> bool:
    """Detect traversal tokens before or after percent-decoding."""
    lowered = raw_path.lower()
    if "\x00" in raw_path or "\\" in raw_path or "%00" in lowered or "%5c" in lowered:
        return True
    if "%2e" in lowered or "%2f" in lowered:
        return True
    segments = [seg for seg in raw_path.split("/") if seg != ""]
    for seg in segments:
        if seg in (".", ".."):
            return True
    return False


class ProviderRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: LocalProviderServer

    def log_message(self, format: str, *args: Any) -> None:
        # Keep logs concise and avoid leaking sensitive headers.
        sys.stderr.write(f"[provider] {self.address_string()} - {format % args}\n")

    def _send_json(
        self,
        status: int,
        payload: Dict[str, Any],
        extra_headers: Optional[Dict[str, str]] = None,
        head_only: bool = False,
        cacheable: bool = False,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if cacheable and status == HTTPStatus.OK:
            etag = f'W/"{hashlib.sha256(body).hexdigest()[:16]}"'
            if etag_matches(self.headers.get("If-None-Match"), etag):
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Vary", "Accept-Language")
                self.send_header("Cache-Control", "private, no-cache")
                if extra_headers:
                    for key, value in extra_headers.items():
                        self.send_header(key, value)
                self.end_headers()
                return
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", etag)
            self.send_header("Vary", "Accept-Language")
            self.send_header("Cache-Control", "private, no-cache")
        else:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_error_json(
        self,
        status: int,
        code: str,
        message: str,
        details: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        head_only: bool = False,
    ) -> None:
        error_obj: Dict[str, Any] = {"code": code, "message": message}
        if details is not None:
            error_obj["details"] = details
        self._send_json(status, {"error": error_obj}, extra_headers=extra_headers, head_only=head_only)

    def _check_auth(self, head_only: bool = False) -> bool:
        expected = self.server.token
        if expected is None:
            return True
        auth_details = {"auth": {"type": "bearer"}}
        auth_header = self.headers.get("Authorization", "")
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED,
                "UNAUTHORIZED",
                "Missing or invalid Bearer token.",
                details=auth_details,
                extra_headers={"WWW-Authenticate": "Bearer"},
                head_only=head_only,
            )
            return False
        provided = parts[1].strip()
        if not hmac.compare_digest(provided, expected):
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED,
                "UNAUTHORIZED",
                "Missing or invalid Bearer token.",
                details=auth_details,
                extra_headers={"WWW-Authenticate": "Bearer"},
                head_only=head_only,
            )
            return False
        return True

    def _base_url(self) -> str:
        proto = self.headers.get("X-Forwarded-Proto", "http").strip().lower()
        if proto not in ("http", "https"):
            proto = "http"
        host_header = self.headers.get("Host", "").strip()
        if host_header and not any(ch in host_header for ch in ("/", "\\", "@", " ", "\r", "\n")):
            return f"{proto}://{host_header}"
        host, port = self.server.server_address[:2]
        return f"{proto}://{host}:{port}"

    def _auth_headers(self) -> Optional[Dict[str, str]]:
        if self.server.token is None:
            return None
        return {"Authorization": f"Bearer {self.server.token}"}

    def do_GET(self) -> None:
        self._dispatch(head_only=False)

    def do_HEAD(self) -> None:
        self._dispatch(head_only=True)

    def _method_not_allowed(self) -> None:
        self._send_error_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            "METHOD_NOT_ALLOWED",
            "Only GET and HEAD methods are supported.",
            extra_headers={"Allow": "GET, HEAD"},
        )

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def _dispatch(self, head_only: bool) -> None:
        if not self._check_auth(head_only=head_only):
            return

        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path

        if _has_unsafe_path_syntax(raw_path):
            self._send_error_json(
                HTTPStatus.BAD_REQUEST,
                "BAD_REQUEST",
                "Invalid path segment.",
                head_only=head_only,
            )
            return

        if raw_path == "/v1/manifest":
            self._handle_manifest(head_only=head_only)
            return

        if raw_path.startswith("/v1/catalog/"):
            catalog_id = urllib.parse.unquote(raw_path[len("/v1/catalog/") :])
            if not catalog_id or "/" in catalog_id:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Invalid catalogId.",
                    head_only=head_only,
                )
                return
            query_params = parse_rfc3986_query(parsed.query)
            self._handle_catalog(catalog_id, query_params, head_only=head_only)
            return

        if raw_path.startswith("/v1/meta/"):
            item_id = urllib.parse.unquote(raw_path[len("/v1/meta/") :])
            if not item_id or "/" in item_id:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Invalid itemId.",
                    head_only=head_only,
                )
                return
            self._handle_meta(item_id, head_only=head_only)
            return

        if raw_path.startswith("/v1/streams/"):
            playable_id = urllib.parse.unquote(raw_path[len("/v1/streams/") :])
            if not playable_id or "/" in playable_id:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Invalid playableId.",
                    head_only=head_only,
                )
                return
            self._handle_streams(playable_id, head_only=head_only)
            return

        if raw_path.startswith("/media/"):
            media_id = urllib.parse.unquote(raw_path[len("/media/") :])
            if not media_id or "/" in media_id:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Invalid media identifier.",
                    head_only=head_only,
                )
                return
            self._handle_media(media_id, head_only=head_only)
            return

        self._send_error_json(
            HTTPStatus.NOT_FOUND,
            "NOT_FOUND",
            "Endpoint not found.",
            head_only=head_only,
        )

    def _handle_manifest(self, head_only: bool) -> None:
        auth_descriptor = {"type": "none"} if self.server.token is None else {"type": "bearer"}
        payload: Dict[str, Any] = {
            "id": self.server.library.provider_id,
            "name": self.server.provider_name,
            "version": SERVER_VERSION,
            "apiVersion": API_VERSION,
            "description": "Read-only local directory media provider.",
            "auth": auth_descriptor,
            "searchCatalogId": SEARCH_CATALOG_ID,
            "catalogs": [
                {
                    "id": "all",
                    "name": "All Media",
                    "kind": "mixed",
                    "supportsSearch": True,
                },
                {
                    "id": "movies",
                    "name": "Movies",
                    "kind": "movie",
                    "supportsSearch": True,
                },
                {
                    "id": "series",
                    "name": "Series",
                    "kind": "series",
                    "supportsSearch": True,
                },
            ],
        }
        self._send_json(HTTPStatus.OK, payload, head_only=head_only, cacheable=True)

    def _handle_catalog(
        self, catalog_id: str, query_params: Dict[str, List[str]], head_only: bool
    ) -> None:
        limit = DEFAULT_LIMIT
        if "limit" in query_params and query_params["limit"][0] != "":
            try:
                limit = int(query_params["limit"][0])
            except ValueError:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Query parameter 'limit' must be an integer between 1 and 100.",
                    head_only=head_only,
                )
                return
            if limit < 1 or limit > MAX_LIMIT:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Query parameter 'limit' must be between 1 and 100.",
                    head_only=head_only,
                )
                return

        offset = 0
        if "cursor" in query_params and query_params["cursor"][0] != "":
            try:
                offset = decode_cursor(query_params["cursor"][0])
            except ValueError:
                self._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "BAD_REQUEST",
                    "Query parameter 'cursor' is malformed.",
                    details={"reason": "INVALID_CURSOR"},
                    head_only=head_only,
                )
                return

        q = query_params.get("q", [None])[0]
        matched = self.server.library.get_catalog_items(catalog_id, q)
        if matched is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Requested catalog does not exist.",
                details={"catalogId": catalog_id},
                head_only=head_only,
            )
            return

        total_count = len(matched)
        page_items = matched[offset : offset + limit]
        next_offset = offset + len(page_items)
        next_cursor = encode_cursor(next_offset) if next_offset < total_count else None

        payload: Dict[str, Any] = {
            "items": page_items,
            "nextCursor": next_cursor if next_cursor else None,
            "totalCount": total_count,
        }
        self._send_json(HTTPStatus.OK, payload, head_only=head_only, cacheable=True)

    def _handle_meta(self, item_id: str, head_only: bool) -> None:
        detail = self.server.library.items_by_id.get(item_id)
        if detail is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Requested media item does not exist.",
                details={"itemId": item_id},
                head_only=head_only,
            )
            return
        self._send_json(HTTPStatus.OK, detail, head_only=head_only, cacheable=True)

    def _handle_streams(self, playable_id: str, head_only: bool) -> None:
        playable = self.server.library.playables.get(playable_id)
        if playable is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Requested playable resource does not exist.",
                details={"playableId": playable_id},
                head_only=head_only,
            )
            return

        media_entry, is_safe = self.server.library.resolve_media_file(playable.media_id)
        if media_entry is None or not is_safe:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "No playable streams available.",
                details={"playableId": playable_id},
                head_only=head_only,
            )
            return

        try:
            size_bytes = os.path.getsize(os.path.realpath(media_entry.path))
        except OSError:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "No playable streams available.",
                details={"playableId": playable_id},
                head_only=head_only,
            )
            return

        base_url = self._base_url()
        auth_headers = self._auth_headers()

        stream_obj: Dict[str, Any] = {
            "id": f"stream-{playable.playable_id}",
            "label": playable.label,
            "url": f"{base_url}/media/{playable.media_id}",
            "container": playable.container,
            "sizeBytes": size_bytes,
        }
        if auth_headers is not None:
            stream_obj["headers"] = dict(auth_headers)

        if playable.subtitles:
            subtitles_list: List[Dict[str, Any]] = []
            for sub in playable.subtitles:
                sub_obj: Dict[str, Any] = {
                    "id": sub.sub_id,
                    "label": sub.label,
                    "format": sub.fmt,
                    "url": f"{base_url}/media/{sub.media_id}",
                }
                if sub.language:
                    sub_obj["language"] = sub.language
                if sub.forced:
                    sub_obj["forced"] = True
                if sub.default:
                    sub_obj["default"] = True
                if sub.hearing_impaired:
                    sub_obj["hearingImpaired"] = True
                if auth_headers is not None:
                    sub_obj["headers"] = dict(auth_headers)
                subtitles_list.append(sub_obj)
            stream_obj["subtitles"] = subtitles_list

        streams = [stream_obj]
        if not streams:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "No playable streams available.",
                details={"playableId": playable_id},
                head_only=head_only,
            )
            return

        self._send_json(HTTPStatus.OK, {"streams": streams}, head_only=head_only, cacheable=False)

    def _handle_media(self, media_id: str, head_only: bool) -> None:
        entry, is_safe = self.server.library.resolve_media_file(media_id)
        if entry is None:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Requested media resource does not exist.",
                details={"mediaId": media_id},
                head_only=head_only,
            )
            return

        if not is_safe:
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "FORBIDDEN",
                "Access outside the configured media directory is denied.",
                head_only=head_only,
            )
            return

        resolved_path = os.path.realpath(entry.path)
        try:
            file_size = os.path.getsize(resolved_path)
        except OSError:
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Requested media file is unavailable.",
                head_only=head_only,
            )
            return

        range_header = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

        if range_header is not None:
            parsed_range = parse_byte_range(range_header, file_size)
            if parsed_range is None:
                self._send_error_json(
                    HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE,
                    "BAD_REQUEST",
                    "Requested byte range cannot be satisfied.",
                    extra_headers={"Content-Range": f"bytes */{file_size}"},
                    head_only=head_only,
                )
                return
            start, end = parsed_range
            status = HTTPStatus.PARTIAL_CONTENT

        content_length = (end - start + 1) if file_size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", entry.content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        self.send_header("Cache-Control", "private, no-store")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        if head_only or content_length == 0:
            return

        try:
            with open(resolved_path, "rb") as fh:
                fh.seek(start)
                remaining = content_length
                while remaining > 0:
                    chunk = fh.read(min(STREAM_CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


def build_quick_connect_url(host: str, port: int, name: str, token: Optional[str]) -> str:
    display_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    base = f"http://{display_host}:{port}"
    params: List[Tuple[str, str]] = []
    if token is not None:
        params.append(("token", token))
    if name:
        params.append(("name", name))
    if not params:
        return base
    fragment = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    return f"{base}#{fragment}"


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reference BeamFeed v1 server for a local folder."
    )
    parser.add_argument(
        "--dir",
        required=True,
        dest="media_dir",
        help="Path to the local media directory to serve (read-only).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host interface to bind (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8787,
        help="TCP port to listen on (default: 8787).",
    )
    parser.add_argument(
        "--name",
        default="Local Media",
        help='Display name reported in /v1/manifest (default: "Local Media").',
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Bearer token for authentication (auto-generated when omitted).",
    )
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable authentication (intended for localhost testing only).",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    if args.no_auth and args.token is not None:
        sys.stderr.write("Error: --no-auth and --token cannot be used together.\n")
        return 2

    if args.no_auth:
        token: Optional[str] = None
    elif args.token is not None:
        token = args.token.strip()
        if not token or any(ch in token for ch in ("\r", "\n", "\x00")):
            sys.stderr.write("Error: --token must be non-empty and free of control characters.\n")
            return 2
    else:
        token = secrets.token_urlsafe(24)

    try:
        library = MediaLibrary(args.media_dir)
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    server = LocalProviderServer(
        (args.host, args.port),
        library=library,
        provider_name=args.name,
        token=token,
    )
    bound_host, bound_port = server.server_address[:2]
    quick_url = build_quick_connect_url(bound_host, bound_port, args.name, token)

    print("BeamFeed v1 Reference Server (Local Folder)", flush=True)
    print(f"  Media dir   : {library.root_real}", flush=True)
    print(
        f"  Indexed     : {len(library.summaries_movies)} movie(s), "
        f"{len(library.summaries_series)} series",
        flush=True,
    )
    print(f"  Listening   : http://{bound_host}:{bound_port}", flush=True)
    if token is None:
        print("  Auth        : none (--no-auth; use on localhost only)", flush=True)
    else:
        print("  Auth        : Bearer token", flush=True)
    print(f"  Quick URL   : {quick_url}", flush=True)
    if token is not None:
        print(
            "  Note        : The #token=... fragment is never sent over HTTP; "
            "store it only in your client's local credential store.",
            flush=True,
        )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
