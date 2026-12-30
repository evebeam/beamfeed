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
        (cls.media_dir / "Big Buck Bunny.zh-Hans.forced.srt").write_text(
            cls.srt_text, encoding="utf-8"
        )
        (cls.media_dir / "Big Buck Bunny.en.default.sdh.vtt").write_text(
            cls.vtt_text, encoding="utf-8"
        )
        (cls.media_dir / "Big Buck Bunny.ja.hi.ass").write_text(
            "[Script Info]\nTitle: Test\n", encoding="utf-8"
        )
        (cls.media_dir / "Big Buck Bunny.commentary.ssa").write_text(
            "[Script Info]\nTitle: Commentary\n", encoding="utf-8"
        )
        (cls.media_dir / "Big Buck Bunny.director_cut.srt").write_text(
            cls.srt_text, encoding="utf-8"
        )
        (cls.media_dir / "Sintel (2010).mp4").write_bytes(b"MP4-SINTEL-DATA-9876543210")
        (cls.media_dir / "C++ Talks (2024).mp4").write_bytes(b"MP4-CPP-DATA-00112233")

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

    def test_manifest_id_instance_uniqueness_and_stability(self) -> None:
        _, manifest_a = self._get_json("/v1/manifest")
        self.assertRegex(manifest_a["id"], r"^local-folder-[0-9a-f]{12}$")

        # Second server pointing to a distinct directory must produce a distinct manifest.id.
        with tempfile.TemporaryDirectory(prefix="beamfeed_instance_b_") as dir_b:
            (Path(dir_b) / "Sample.mp4").write_bytes(b"SAMPLE-BYTES")
            port_b = find_free_port()
            proc_b = subprocess.Popen(
                [
                    sys.executable,
                    str(SERVER_SCRIPT),
                    "--dir",
                    dir_b,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port_b),
                    "--no-auth",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                wait_for_server("127.0.0.1", port_b)
                status_b, _, body_b = http_request("127.0.0.1", port_b, "GET", "/v1/manifest")
                self.assertEqual(status_b, 200)
                manifest_b = json.loads(body_b.decode("utf-8"))
                self.assertRegex(manifest_b["id"], r"^local-folder-[0-9a-f]{12}$")
                self.assertNotEqual(manifest_a["id"], manifest_b["id"])
            finally:
                proc_b.terminate()
                try:
                    proc_b.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc_b.kill()
                    proc_b.wait(timeout=5)
                if proc_b.stdout:
                    proc_b.stdout.close()
                if proc_b.stderr:
                    proc_b.stderr.close()

    def test_401_bootstrap_details_auth(self) -> None:
        for req_headers in ({}, {"Authorization": "Bearer wrong-token"}):
            status, payload = self._get_json("/v1/manifest", headers=req_headers)
            self.assertEqual(status, 401)
            self.assertEqual(payload["error"]["code"], "UNAUTHORIZED")
            details = payload["error"].get("details")
            self.assertIsInstance(details, dict)
            self.assertEqual(details.get("auth"), {"type": "bearer"})

    def test_etag_conditional_304_and_streams_no_store(self) -> None:
        _, movie_res = self._get_json("/v1/catalog/movies?q=Inception")
        movie_item = movie_res["items"][0]
        cacheable_paths = [
            "/v1/manifest",
            "/v1/catalog/all?limit=2",
            f"/v1/meta/{movie_item['id']}",
        ]
        for path in cacheable_paths:
            status, headers, body = http_request(
                self.host, self.port, "GET", path, headers=self._auth_headers()
            )
            self.assertEqual(status, 200, f"Expected 200 for {path}")
            self.assertTrue(body)
            etag = headers.get("etag", "")
            self.assertTrue(etag.startswith('W/"') and etag.endswith('"'), f"Expected weak ETag on {path}")
            self.assertEqual(headers.get("vary"), "Accept-Language")

            cond_headers = dict(self._auth_headers())
            cond_headers["If-None-Match"] = etag
            status_304, headers_304, body_304 = http_request(
                self.host, self.port, "GET", path, headers=cond_headers
            )
            self.assertEqual(status_304, 304, f"Expected 304 for matching ETag on {path}")
            self.assertEqual(body_304, b"")
            self.assertEqual(headers_304.get("etag"), etag)

            mismatch_headers = dict(self._auth_headers())
            mismatch_headers["If-None-Match"] = 'W/"0000000000000000"'
            status_200, _, body_200 = http_request(
                self.host, self.port, "GET", path, headers=mismatch_headers
            )
            self.assertEqual(status_200, 200)
            self.assertTrue(body_200)

        # /v1/streams MUST return Cache-Control: no-store and no ETag.
        stream_path = f"/v1/streams/{movie_item['playableId']}"
        status_s, headers_s, _ = http_request(
            self.host, self.port, "GET", stream_path, headers=self._auth_headers()
        )
        self.assertEqual(status_s, 200)
        self.assertIn("no-store", headers_s.get("cache-control", "").lower())
        self.assertNotIn("etag", headers_s)

        # When underlying media file disappears after scan, /v1/streams returns 404 (never empty streams list).
        with tempfile.TemporaryDirectory(prefix="beamfeed_vanish_") as vanish_dir:
            vanish_file = Path(vanish_dir) / "Vanish.mp4"
            vanish_file.write_bytes(b"VANISH-DATA")
            port_v = find_free_port()
            proc_v = subprocess.Popen(
                [
                    sys.executable,
                    str(SERVER_SCRIPT),
                    "--dir",
                    vanish_dir,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port_v),
                    "--no-auth",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                wait_for_server("127.0.0.1", port_v)
                _, _, cat_body = http_request("127.0.0.1", port_v, "GET", "/v1/catalog/movies")
                playable_id = json.loads(cat_body.decode("utf-8"))["items"][0]["playableId"]
                vanish_file.unlink()
                status_gone, _, gone_body = http_request(
                    "127.0.0.1", port_v, "GET", f"/v1/streams/{playable_id}"
                )
                self.assertEqual(status_gone, 404)
                self.assertEqual(json.loads(gone_body.decode("utf-8"))["error"]["code"], "NOT_FOUND")
            finally:
                proc_v.terminate()
                try:
                    proc_v.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc_v.kill()
                    proc_v.wait(timeout=5)
                if proc_v.stdout:
                    proc_v.stdout.close()
                if proc_v.stderr:
                    proc_v.stderr.close()

    def test_subtitle_bcp47_and_flags_parsing(self) -> None:
        _, search_res = self._get_json("/v1/catalog/movies?q=Big%20Buck")
        self.assertEqual(search_res["totalCount"], 1)
        playable_id = search_res["items"][0]["playableId"]
        status, stream_res = self._get_json(f"/v1/streams/{playable_id}")
        self.assertEqual(status, 200)
        subs = stream_res["streams"][0].get("subtitles", [])
        self.assertEqual(len(subs), 5)

        by_label = {sub["label"]: sub for sub in subs}

        zh_forced = by_label["zh-Hans.forced (SRT)"]
        self.assertEqual(zh_forced.get("language"), "zh-Hans")
        self.assertIs(zh_forced.get("forced"), True)
        self.assertFalse(zh_forced.get("default"))
        self.assertFalse(zh_forced.get("hearingImpaired"))

        en_def_sdh = by_label["en.default.sdh (VTT)"]
        self.assertEqual(en_def_sdh.get("language"), "en")
        self.assertIs(en_def_sdh.get("default"), True)
        self.assertIs(en_def_sdh.get("hearingImpaired"), True)
        self.assertFalse(en_def_sdh.get("forced"))

        ja_hi = by_label["ja.hi (ASS)"]
        self.assertEqual(ja_hi.get("language"), "ja")
        self.assertIs(ja_hi.get("hearingImpaired"), True)

        # Negative cases: non-BCP-47 suffixes must not populate language.
        commentary = by_label["commentary (SSA)"]
        self.assertNotIn("language", commentary)
        self.assertFalse(commentary.get("forced"))

        director_cut = by_label["director_cut (SRT)"]
        self.assertNotIn("language", director_cut)

    def test_whitespace_tokenized_search_and_rfc3986_encoding(self) -> None:
        # Multi-token case-insensitive AND search across title and episode titles.
        status, hit = self._get_json("/v1/catalog/_search?q=planet%20POLE")
        self.assertEqual(status, 200)
        self.assertEqual(hit["totalCount"], 1)
        self.assertEqual(hit["items"][0]["title"], "Planet Earth")

        # Non-matching second token must return empty results.
        status, miss = self._get_json("/v1/catalog/_search?q=planet%202010")
        self.assertEqual(status, 200)
        self.assertEqual(miss["totalCount"], 0)
        self.assertEqual(miss["items"], [])
        self.assertIsNone(miss.get("nextCursor"))

        # RFC 3986: literal '+' and '%2B' stay '+', not decoded to space.
        for encoded_q in ("C++%20Talks", "C%2B%2B%20Talks"):
            status, cpp_res = self._get_json(f"/v1/catalog/_search?q={encoded_q}")
            self.assertEqual(status, 200)
            self.assertEqual(cpp_res["totalCount"], 1)
            self.assertEqual(cpp_res["items"][0]["title"], "C++ Talks")

    def test_p1_metadata_fields_and_cursor_boundaries(self) -> None:
        iso_utc_re = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
        status, page = self._get_json("/v1/catalog/movies?limit=100")
        self.assertEqual(status, 200)
        # Final page must never emit an empty string nextCursor.
        self.assertNotEqual(page.get("nextCursor"), "")
        self.assertIsNone(page.get("nextCursor"))

        inception = next(item for item in page["items"] if item["title"] == "Inception")
        self.assertEqual(inception.get("posterAspect"), "poster")
        self.assertRegex(inception.get("updatedAt", ""), iso_utc_re)

        _, meta = self._get_json(f"/v1/meta/{inception['id']}")
        self.assertEqual(meta.get("posterAspect"), "poster")
        self.assertRegex(meta.get("updatedAt", ""), iso_utc_re)

        _, stream_res = self._get_json(f"/v1/streams/{meta['playableId']}")
        stream = stream_res["streams"][0]
        self.assertEqual(stream.get("sizeBytes"), len(self.movie_bytes))

        # Invalid cursor returns 400 with machine-readable details.reason.
        status_bad, err_bad = self._get_json("/v1/catalog/all?cursor=!!!invalid!!!")
        self.assertEqual(status_bad, 400)
        self.assertEqual(err_bad["error"].get("details", {}).get("reason"), "INVALID_CURSOR")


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
            "ExternalIds",
            "PosterAspect",
            "DynamicRange",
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
            "externalIds",
            "updatedAt",
            "addedAt",
            "posterAspect",
            "airDate",
            "sizeBytes",
            "dynamicRange",
            "fps",
            "forced",
            "default",
            "hearingImpaired",
        ]
        for field in required_fields:
            pattern = rf"(?m)^\s+{re.escape(field)}:\s*"
            self.assertRegex(raw, pattern, f"Missing OpenAPI field: {field}")

        # Verify P0/P1 OpenAPI 3.1 contract constraints directly in raw YAML.
        self.assertRegex(raw, r"(?m)^\s+minItems:\s*1\s*$")
        self.assertRegex(raw, r"(?m)^\s+minimum:\s*0\s*$")
        self.assertRegex(raw, r"(?m)^\s+maximum:\s*10\s*$")
        self.assertGreaterEqual(len(re.findall(r'(?m)^\s+"4XX":\s*$', raw)), 4)
        self.assertGreaterEqual(len(re.findall(r'(?m)^\s+"5XX":\s*$', raw)), 4)
        self.assertIn("Non-Goals", raw)

        # If PyYAML is installed in the test environment, perform full YAML parsing as well.
        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None
        if yaml is not None:
            doc = yaml.safe_load(raw)
            self.assertEqual(doc["openapi"], "3.1.0")
            self.assertEqual(set(doc["paths"].keys()), set(required_paths))

            for route in required_paths:
                responses = doc["paths"][route]["get"]["responses"]
                self.assertIn("4XX", responses, f"{route} missing 4XX response")
                self.assertIn("5XX", responses, f"{route} missing 5XX response")

            schemas = doc["components"]["schemas"]
            self.assertEqual(schemas["StreamListResponse"]["properties"]["streams"]["minItems"], 1)
            for media_schema in ("MediaSummary", "MediaDetail"):
                rating_prop = schemas[media_schema]["properties"]["rating"]
                self.assertEqual(rating_prop["minimum"], 0)
                self.assertEqual(rating_prop["maximum"], 10)
                self.assertIn("externalIds", schemas[media_schema]["properties"])
                self.assertIn("updatedAt", schemas[media_schema]["properties"])
                self.assertIn("addedAt", schemas[media_schema]["properties"])
                self.assertIn("posterAspect", schemas[media_schema]["properties"])

            self.assertEqual(
                set(schemas["ExternalIds"]["properties"].keys()),
                {"tmdb", "imdb", "tvdb", "douban", "bgm"},
            )
            self.assertEqual(
                set(schemas["DynamicRange"]["enum"]),
                {"sdr", "hdr10", "hdr10plus", "dovi", "hlg"},
            )
            self.assertEqual(
                set(schemas["PosterAspect"]["enum"]),
                {"poster", "landscape", "square"},
            )
            self.assertIn("airDate", schemas["Episode"]["properties"])
            stream_props = schemas["StreamOption"]["properties"]
            self.assertEqual(stream_props["sizeBytes"]["minimum"], 0)
            self.assertIn("dynamicRange", stream_props)
            self.assertEqual(stream_props["fps"]["exclusiveMinimum"], 0)
            sub_props = schemas["SubtitleTrack"]["properties"]
            for flag in ("forced", "default", "hearingImpaired"):
                self.assertEqual(sub_props[flag]["type"], "boolean")


if __name__ == "__main__":
    unittest.main()
