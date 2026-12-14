# -*- coding: utf-8 -*-
"""Security & hardening tests for Issue #1: HTTP auth, anti-CSRF, DNS rebinding, payload limit, path containment & missing routes."""
from __future__ import annotations

import http.client
import json
import pathlib
import tempfile
import threading
import unittest

from win_gui_agent.daemon import SessionManager
from win_gui_agent.errors import ErrorCode
from win_gui_agent.http_server import create_http_server


def _raw_req(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = dict(headers or {})
        if body and "Content-Length" not in hdrs:
            hdrs["Content-Length"] = str(len(body))
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


class HttpSecurityHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self._td.name)
        self.mgr = SessionManager(base_out_dir=self.base / "out")
        self.token = "secret-bearer-token-42"
        self.server = create_http_server(
            self.mgr,
            host="127.0.0.1",
            port=0,
            auth_token=self.token,
            max_body_bytes=2048,
            enforce_write_containment=True,
        )
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        self.mgr.cleanup_all(close_workers=True)
        self._td.cleanup()

    def _auth(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}"}
        if extra:
            h.update(extra)
        return h

    def test_auth_required_blocks_unauthenticated_and_allows_bearer(self) -> None:
        st, hdrs, raw = _raw_req(self.port, "GET", "/health")
        self.assertEqual(st, 401)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.UNAUTHORIZED))
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")

        st2, _, raw2 = _raw_req(self.port, "GET", "/health", headers=self._auth())
        self.assertEqual(st2, 200)
        self.assertTrue(json.loads(raw2)["ok"])

    def test_csrf_protection_rejects_text_plain_and_external_origin_and_bad_host(self) -> None:
        # 1. text/plain no-cors CSRF attempt -> 415
        st, _, raw = _raw_req(
            self.port,
            "POST",
            "/sessions",
            body=b'{"x":1}',
            headers=self._auth({"Content-Type": "text/plain"}),
        )
        self.assertEqual(st, 415)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.UNSUPPORTED_MEDIA_TYPE))

        # 2. External Origin header -> 403
        st, _, raw = _raw_req(
            self.port,
            "POST",
            "/sessions",
            body=b"{}",
            headers=self._auth({"Content-Type": "application/json", "Origin": "https://evil.example"}),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.POLICY_DENIED))

        # 3. DNS rebinding external Host header -> 403
        st, _, raw = _raw_req(
            self.port,
            "GET",
            "/health",
            headers=self._auth({"Host": "evil.example:18765"}),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.POLICY_DENIED))

    def test_payload_size_limit_and_malformed_json(self) -> None:
        st, _, raw = _raw_req(
            self.port,
            "POST",
            "/sessions",
            body=b'{"a":"' + (b"x" * 3000) + b'"}',
            headers=self._auth({"Content-Type": "application/json"}),
        )
        self.assertEqual(st, 413)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.PAYLOAD_TOO_LARGE))

        st2, _, raw2 = _raw_req(
            self.port,
            "POST",
            "/sessions",
            body=b"{not valid json",
            headers=self._auth({"Content-Type": "application/json"}),
        )
        self.assertEqual(st2, 400)
        self.assertEqual(json.loads(raw2)["error_code"], str(ErrorCode.INVALID_ARGUMENT))

    def test_path_containment_blocks_escape_and_get_video_works(self) -> None:
        outside = str(self.base / "escaped.png")
        st, _, raw = _raw_req(
            self.port,
            "POST",
            "/approve-baseline",
            body=json.dumps({"baseline": outside}).encode("utf-8"),
            headers=self._auth({"Content-Type": "application/json"}),
        )
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.PATH_NOT_ALLOWED))

        # Traversal on /video/ blocked
        st_tr, _, _ = _raw_req(self.port, "GET", "/video/..%2Fsecret.gif", headers=self._auth())
        self.assertEqual(st_tr, 403)

        # Legitimate video file inside out_dir served cleanly
        gif_file = self.mgr.get("default").out_dir / "session.gif"
        gif_file.write_bytes(b"GIF89a\x01\x00\x01\x00")
        st_v, hdrs_v, body_v = _raw_req(self.port, "GET", "/video/session.gif", headers=self._auth())
        self.assertEqual(st_v, 200)
        self.assertEqual(hdrs_v.get("content-type"), "image/gif")
        self.assertTrue(body_v.startswith(b"GIF89a"))

    def test_get_does_not_create_phantom_sessions_and_delete_closes_session(self) -> None:
        st, _, raw = _raw_req(self.port, "GET", "/health?session=phantom_xyz", headers=self._auth())
        self.assertEqual(st, 404)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.SESSION_NOT_FOUND))
        self.assertFalse(self.mgr.has("phantom_xyz"))

        # Explicitly allocate a session and delete it via DELETE /sessions/<name>
        c = self.mgr.get("ephem")
        self.assertTrue(self.mgr.has("ephem"))
        st_d, _, raw_d = _raw_req(self.port, "DELETE", "/sessions/ephem", headers=self._auth())
        self.assertEqual(st_d, 200)
        self.assertTrue(json.loads(raw_d)["closed"])
        self.assertFalse(self.mgr.has("ephem"))
        self.assertTrue(c.worker.closed)

    def test_compare_builds_route_validates_required_params(self) -> None:
        st, _, raw = _raw_req(
            self.port,
            "POST",
            "/compare-builds",
            body=b"{}",
            headers=self._auth({"Content-Type": "application/json"}),
        )
        self.assertEqual(st, 400)
        self.assertEqual(json.loads(raw)["error_code"], str(ErrorCode.INVALID_ARGUMENT))


if __name__ == "__main__":
    unittest.main()
