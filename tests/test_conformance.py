"""Conformance test suite for BeamFeed v1.

Zero external dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = REPO_ROOT / "examples" / "local-folder-provider" / "server.py"
OPENAPI_SPEC = REPO_ROOT / "spec" / "openapi-v1.yaml"


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_server(host: str, port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Server on {host}:{port} did not become ready within {timeout}s")


def http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, body
    finally:
        conn.close()


class LocalProviderConformanceTests(unittest.TestCase):
    temp_root: tempfile.TemporaryDirectory[str]
    media_dir: Path
    outside_dir: Path
    proc: subprocess.Popen[str]
    host: str
    port: int
    token: str
    movie_bytes: bytes
    srt_text: str
    vtt_text: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_root = tempfile.TemporaryDirectory(prefix="beamfeed_conformance_")
        base = Path(cls.temp_root.name)
        cls.media_dir = base / "media"
        cls.outside_dir = base / "outside"
        cls.media_dir.mkdir()
        cls.outside_dir.mkdir()

        # Synthetic movie and subtitle fixtures.
        cls.movie_bytes = b"FTYPMP4-TEST-STREAM-PAYLOAD-" + bytes(range(256))
        cls.srt_text = (
            "1\n"
            "00:00:01,000 --> 00:00:03,000\n"
            "Hello from conformance SRT.\n"
        )
        cls.vtt_text = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:03.000\n"
            "Conformance VTT subtitle.\n"
        )

        (cls.media_dir / "Inception (2010).mp4").write_bytes(cls.movie_bytes)
        (cls.media_dir / "Inception (2010).en.srt").write_text(cls.srt_text, encoding="utf-8")
        (cls.media_dir / "Inception (2010).zh-Hans.vtt").write_text(cls.vtt_text, encoding="utf-8")
        (cls.media_dir / "Big Buck Bunny.mkv").write_bytes(b"MKV-PLACEHOLDER-DATA-0123456789")
        (cls.media_dir / "Sintel (2010).mp4").write_bytes(b"MP4-SINTEL-DATA-9876543210")

        # Synthetic series fixture.
        series_season = cls.media_dir / "Planet Earth" / "Season 1"
        series_season.mkdir(parents=True)
        (series_season / "Planet Earth S01E01 From Pole to Pole.mp4").write_bytes(
            b"EPISODE-01-BYTES-ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        )
        (series_season / "Planet Earth S01E01 From Pole to Pole.srt").write_text(
            "1\n00:00:00,500 --> 00:00:02,000\nEpisode one caption.\n",
            encoding="utf-8",
        )
        (series_season / "Planet Earth S01E02 Mountains.mp4").write_bytes(
            b"EPISODE-02-BYTES-0123456789"
        )

        # File that will be swapped to an escaping symlink in a dedicated test.
        (cls.media_dir / "SwapTarget.mp4").write_bytes(b"SAFE-INITIAL-CONTENT")

        # Outside files + escaping symlinks inside media_dir.
        secret_video = cls.outside_dir / "secret.mp4"
        secret_sub = cls.outside_dir / "secret.srt"
        secret_video.write_bytes(b"OUTSIDE-SECRET-VIDEO-DO-NOT-SERVE")
        secret_sub.write_text("OUTSIDE-SECRET-SUBTITLE", encoding="utf-8")

        os.symlink(secret_video, cls.media_dir / "escape.mp4")
        os.symlink(secret_sub, cls.media_dir / "Inception (2010).leak.srt")
        os.symlink(cls.outside_dir, cls.media_dir / "EscapeSeries")

        cls.host = "127.0.0.1"
        cls.port = find_free_port()
        cls.token = "test-conformance-token-value"

        cls.proc = subprocess.Popen(
            [
                sys.executable,
                str(SERVER_SCRIPT),
                "--dir",
                str(cls.media_dir),
                "--host",
                cls.host,
                "--port",
                str(cls.port),
                "--name",
                "Test Media Library",
                "--token",
                cls.token,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        wait_for_server(cls.host, cls.port)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "proc", None) is not None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
            if cls.proc.stdout:
                cls.proc.stdout.close()
            if cls.proc.stderr:
                cls.proc.stderr.close()
        if getattr(cls, "temp_root", None) is not None:
            cls.temp_root.cleanup()

    def _auth_headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def _get_json(
        self, path: str, headers: Optional[Dict[str, str]] = None
    ) -> Tuple[int, Dict[str, Any]]:
        req_headers = self._auth_headers() if headers is None else headers
        status, resp_headers, body = http_request(self.host, self.port, "GET", path, req_headers)
        self.assertIn("application/json", resp_headers.get("content-type", ""))
        return status, json.loads(body.decode("utf-8"))

    def test_unauthorized_requests_return_401(self) -> None:
        endpoints = [
            "/v1/manifest",
            "/v1/catalog/all",
            "/v1/catalog/_search?q=Inception",
            "/v1/meta/movie-nonexistent",
            "/v1/streams/play-nonexistent",
            "/media/v-nonexistent",
        ]
        for path in endpoints:
            status, payload = self._get_json(path, headers={})
            self.assertEqual(status, 401, f"Expected 401 for unauthenticated {path}")
            self.assertEqual(payload["error"]["code"], "UNAUTHORIZED")

            status_bad, payload_bad = self._get_json(
                path, headers={"Authorization": "Bearer wrong-token"}
            )
            self.assertEqual(status_bad, 401, f"Expected 401 for wrong token on {path}")
            self.assertEqual(payload_bad["error"]["code"], "UNAUTHORIZED")

    def test_manifest_contract(self) -> None:
        status, manifest = self._get_json("/v1/manifest")
        self.assertEqual(status, 200)
        self.assertEqual(manifest["apiVersion"], "1")
        self.assertEqual(manifest["name"], "Test Media Library")
        self.assertEqual(manifest["auth"]["type"], "bearer")
        self.assertEqual(manifest["searchCatalogId"], "_search")
        self.assertIsInstance(manifest["catalogs"], list)
        self.assertGreaterEqual(len(manifest["catalogs"]), 1)

        catalog_ids = {c["id"] for c in manifest["catalogs"]}
        self.assertTrue({"all", "movies", "series"}.issubset(catalog_ids))
        for catalog in manifest["catalogs"]:
            self.assertIn(catalog["kind"], {"movie", "series", "video", "mixed"})
            self.assertTrue(catalog["name"])

    def test_catalog_pagination_and_search(self) -> None:
        # Paginate across all items with limit=2.
        collected = []
        cursor: Optional[str] = None
        pages = 0
        total_count: Optional[int] = None

        while True:
            path = "/v1/catalog/all?limit=2"
            if cursor:
                path += "&cursor=" + urllib.parse.quote(cursor)
            status, page = self._get_json(path)
            self.assertEqual(status, 200)
            pages += 1
            if total_count is None:
                total_count = page["totalCount"]
            else:
                self.assertEqual(page["totalCount"], total_count)
            self.assertLessEqual(len(page["items"]), 2)
            collected.extend(page["items"])
            cursor = page.get("nextCursor")
            if cursor is None:
                break
            self.assertLess(pages, 20, "Pagination loop guard triggered")

        self.assertGreaterEqual(pages, 2)
        self.assertEqual(len(collected), total_count)
        item_ids = [item["id"] for item in collected]
        self.assertEqual(len(item_ids), len(set(item_ids)))

        titles = {item["title"] for item in collected}
        self.assertIn("Inception", titles)
        self.assertIn("Planet Earth", titles)
        self.assertIn("Big Buck Bunny", titles)

        # Aggregated search via _search.
        status, search_res = self._get_json("/v1/catalog/_search?q=Planet")
        self.assertEqual(status, 200)
        self.assertEqual(search_res["totalCount"], 1)
        self.assertEqual(search_res["items"][0]["title"], "Planet Earth")
        self.assertEqual(search_res["items"][0]["kind"], "series")

        # Catalog-specific search.
        status, movie_search = self._get_json("/v1/catalog/movies?q=Inception")
        self.assertEqual(status, 200)
        self.assertEqual(movie_search["totalCount"], 1)
        self.assertEqual(movie_search["items"][0]["kind"], "movie")

        # Invalid query parameters and unknown catalog.
        for bad_path in (
            "/v1/catalog/all?limit=0",
            "/v1/catalog/all?limit=101",
            "/v1/catalog/all?limit=notanint",
            "/v1/catalog/all?cursor=!!!invalid!!!",
        ):
            status_bad, err = self._get_json(bad_path)
            self.assertEqual(status_bad, 400, f"Expected 400 for {bad_path}")
            self.assertEqual(err["error"]["code"], "BAD_REQUEST")

        status_404, err_404 = self._get_json("/v1/catalog/does-not-exist")
        self.assertEqual(status_404, 404)
        self.assertEqual(err_404["error"]["code"], "NOT_FOUND")

    def test_meta_and_streams_with_subtitles_and_range(self) -> None:
        # 1. Movie meta + stream + subtitles + Range 206.
        _, movie_res = self._get_json("/v1/catalog/movies?q=Inception")
        movie_summary = movie_res["items"][0]
        status, movie_meta = self._get_json(f"/v1/meta/{movie_summary['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(movie_meta["kind"], "movie")
        self.assertEqual(movie_meta["year"], 2010)
        self.assertTrue(movie_meta["playableId"])

        status, stream_res = self._get_json(f"/v1/streams/{movie_meta['playableId']}")
        self.assertEqual(status, 200)
        self.assertEqual(len(stream_res["streams"]), 1)
        stream = stream_res["streams"][0]
        self.assertEqual(stream["container"], "mp4")
        self.assertEqual(stream["headers"]["Authorization"], f"Bearer {self.token}")

        # Verify external subtitles and subtitle headers.
        subtitles = stream.get("subtitles", [])
        self.assertEqual(len(subtitles), 2)
        subs_by_fmt = {sub["format"]: sub for sub in subtitles}
        self.assertEqual(set(subs_by_fmt.keys()), {"srt", "vtt"})
        for sub in subtitles:
            self.assertEqual(sub["headers"]["Authorization"], f"Bearer {self.token}")

        # Unauthenticated subtitle fetch must be 401.
        srt_parsed = urllib.parse.urlsplit(subs_by_fmt["srt"]["url"])
        status_unauth, _, _ = http_request(self.host, self.port, "GET", srt_parsed.path, headers={})
        self.assertEqual(status_unauth, 401)

        # Authenticated subtitle fetch must return exact SRT content.
        status_srt, _, srt_body = http_request(
            self.host,
            self.port,
            "GET",
            srt_parsed.path,
            headers=subs_by_fmt["srt"]["headers"],
        )
        self.assertEqual(status_srt, 200)
        self.assertEqual(srt_body.decode("utf-8"), self.srt_text)

        # Stream HTTP Range 206 checks.
        stream_parsed = urllib.parse.urlsplit(stream["url"])
        status_stream_unauth, _, _ = http_request(
            self.host, self.port, "GET", stream_parsed.path, headers={}
        )
        self.assertEqual(status_stream_unauth, 401)

        range_headers = dict(stream["headers"])
        range_headers["Range"] = "bytes=0-15"
        status_206, resp_headers, partial_body = http_request(
            self.host, self.port, "GET", stream_parsed.path, headers=range_headers
        )
        self.assertEqual(status_206, 206)
        self.assertEqual(resp_headers.get("accept-ranges"), "bytes")
        self.assertEqual(
            resp_headers.get("content-range"), f"bytes 0-15/{len(self.movie_bytes)}"
        )
        self.assertEqual(partial_body, self.movie_bytes[:16])

        # Suffix range check.
        suffix_headers = dict(stream["headers"])
        suffix_headers["Range"] = "bytes=-12"
        status_suffix, suffix_resp_headers, suffix_body = http_request(
            self.host, self.port, "GET", stream_parsed.path, headers=suffix_headers
        )
        self.assertEqual(status_suffix, 206)
        self.assertEqual(suffix_body, self.movie_bytes[-12:])
        self.assertEqual(
            suffix_resp_headers.get("content-range"),
            f"bytes {len(self.movie_bytes) - 12}-{len(self.movie_bytes) - 1}/{len(self.movie_bytes)}",
        )

        # Unsatisfiable range returns 416.
        bad_range_headers = dict(stream["headers"])
        bad_range_headers["Range"] = f"bytes={len(self.movie_bytes) + 10}-"
        status_416, _, _ = http_request(
            self.host, self.port, "GET", stream_parsed.path, headers=bad_range_headers
        )
        self.assertEqual(status_416, 416)

        # 2. Series meta + episode stream.
        _, series_res = self._get_json("/v1/catalog/series?q=Planet")
        series_summary = series_res["items"][0]
        status, series_meta = self._get_json(f"/v1/meta/{series_summary['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(series_meta["kind"], "series")
        self.assertEqual(len(series_meta["seasons"]), 1)
        season1 = series_meta["seasons"][0]
        self.assertEqual(season1["number"], 1)
        self.assertEqual(len(season1["episodes"]), 2)
        ep1 = season1["episodes"][0]
        self.assertEqual(ep1["seasonNumber"], 1)
        self.assertEqual(ep1["episodeNumber"], 1)

        status, ep_streams = self._get_json(f"/v1/streams/{ep1['playableId']}")
        self.assertEqual(status, 200)
        self.assertEqual(len(ep_streams["streams"]), 1)
        self.assertEqual(len(ep_streams["streams"][0].get("subtitles", [])), 1)

    def test_path_traversal_and_symlink_escape_blocked(self) -> None:
        traversal_paths = [
            "/media/../../etc/passwd",
            "/media/%2e%2e/%2e%2e/etc/passwd",
            "/media/..%2f..%2foutside/secret.mp4",
            "/media/..%5c..%5coutside%5csecret.mp4",
            "/v1/meta/../../etc/passwd",
            "/v1/streams/%2e%2e/secret",
        ]
        for bad_path in traversal_paths:
            status, _, body = http_request(
                self.host, self.port, "GET", bad_path, headers=self._auth_headers()
            )
            self.assertIn(
                status,
                (400, 403, 404),
                f"Expected 400/403/404 for traversal path {bad_path}, got {status}",
            )
            self.assertNotIn(b"OUTSIDE-SECRET", body)

        # Outside symlinks must never be indexed.
        _, all_items = self._get_json("/v1/catalog/all?limit=100")
        titles = {item["title"].lower() for item in all_items["items"]}
        self.assertNotIn("escape", titles)
        self.assertNotIn("escapeseries", titles)

        # Verify runtime symlink swap after indexing is rejected with 403.
        _, swap_search = self._get_json("/v1/catalog/movies?q=SwapTarget")
        self.assertEqual(swap_search["totalCount"], 1)
        swap_playable_id = swap_search["items"][0]["playableId"]
        _, swap_streams = self._get_json(f"/v1/streams/{swap_playable_id}")
        swap_url_path = urllib.parse.urlsplit(swap_streams["streams"][0]["url"]).path

        swap_file = self.media_dir / "SwapTarget.mp4"
        swap_file.unlink()
        os.symlink(self.outside_dir / "secret.mp4", swap_file)

        status_swap, _, swap_body = http_request(
            self.host, self.port, "GET", swap_url_path, headers=self._auth_headers()
        )
        self.assertEqual(status_swap, 403)
        self.assertNotIn(b"OUTSIDE-SECRET", swap_body)

    def test_write_methods_rejected(self) -> None:
        status, _, body = http_request(
            self.host, self.port, "POST", "/v1/manifest", headers=self._auth_headers()
        )
        self.assertEqual(status, 405)
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(payload["error"]["code"], "METHOD_NOT_ALLOWED")

    def test_no_auth_mode_for_localhost(self) -> None:
        port = find_free_port()
        proc = subprocess.Popen(
            [
                sys.executable,
                str(SERVER_SCRIPT),
                "--dir",
                str(self.media_dir),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--no-auth",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_for_server("127.0.0.1", port)
            status, _, body = http_request("127.0.0.1", port, "GET", "/v1/manifest")
            self.assertEqual(status, 200)
            manifest = json.loads(body.decode("utf-8"))
            self.assertEqual(manifest["auth"]["type"], "none")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()


class OpenAPISpecValidationTests(unittest.TestCase):
    def test_openapi_v1_contains_required_routes_and_schemas(self) -> None:
        self.assertTrue(OPENAPI_SPEC.is_file(), "spec/openapi-v1.yaml must exist")
        raw = OPENAPI_SPEC.read_text(encoding="utf-8")
        self.assertNotIn("\t", raw, "YAML must not contain tab indentation")
        self.assertRegex(raw, r"(?m)^openapi:\s*3\.1\.0\s*$")
        self.assertRegex(raw, r"(?m)^  title:\s*BeamFeed v1\s*$")
        self.assertTrue((REPO_ROOT / "spec" / "beamfeed-v1.md").is_file())
        self.assertTrue((REPO_ROOT / "spec" / "beamfeed-v1.en.md").is_file())

        required_paths = [
            "/v1/manifest",
            "/v1/catalog/{catalogId}",
            "/v1/meta/{itemId}",
            "/v1/streams/{playableId}",
        ]
        for route in required_paths:
            pattern = rf"(?m)^  {re.escape(route)}:\s*$"
            self.assertRegex(raw, pattern, f"Missing OpenAPI path: {route}")

        required_schemas = [
            "ProviderManifest",
            "CatalogPage",
            "MediaSummary",
            "MediaDetail",
            "Season",
            "Episode",
            "StreamListResponse",
            "StreamOption",
            "SubtitleTrack",
            "TimeRange",
            "ErrorEnvelope",
        ]
        for schema in required_schemas:
            pattern = rf"(?m)^    {re.escape(schema)}:\s*$"
            self.assertRegex(raw, pattern, f"Missing OpenAPI schema: {schema}")

        required_fields = [
            "searchCatalogId",
            "expiresAt",
            "headers",
            "subtitles",
            "intro",
            "outro",
            "playableId",
            "apiVersion",
        ]
        for field in required_fields:
            pattern = rf"(?m)^\s+{re.escape(field)}:\s*"
            self.assertRegex(raw, pattern, f"Missing OpenAPI field: {field}")

        # If PyYAML is installed in the test environment, perform full YAML parsing as well.
        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None
        if yaml is not None:
            doc = yaml.safe_load(raw)
            self.assertEqual(doc["openapi"], "3.1.0")
            self.assertEqual(set(doc["paths"].keys()), set(required_paths))


if __name__ == "__main__":
    unittest.main()
