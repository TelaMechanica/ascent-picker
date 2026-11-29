"""Loopback contract for the standalone Picker widget server.

Starts the real server on an ephemeral port in a child process and exercises the
cross-origin guards, the offline reads, and the receiver-gated writes. No
hardware, no third-party imports.
"""
from http.client import HTTPConnection
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WidgetServerContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._data = tempfile.TemporaryDirectory(prefix="picker-server-")
        cls.proc = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "host" / "widget_server.py"),
             "--port", "0", "--data-dir", cls._data.name],
            stdout=subprocess.PIPE, text=True)
        line = cls.proc.stdout.readline().strip()
        assert line.startswith("http://127.0.0.1:"), line
        cls.port = int(line.rsplit(":", 1)[1].rstrip("/"))
        cls.authority = f"127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls._data.cleanup()

    def _get(self, path, host=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": self.authority if host is None else host}
        conn.request("GET", path, headers=headers)
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, body

    def _post(self, path, payload, *, origin=None, host=None, ctype="application/json"):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": self.authority if host is None else host,
                   "Content-Type": ctype}
        if origin is not None:
            headers["Origin"] = origin
        conn.request("POST", path, body=json.dumps(payload).encode(), headers=headers)
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, body

    def test_index_and_assets_are_served(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"ASCENT Picker", body)
        self.assertEqual(self._get("/picker.js")[0], 200)
        self.assertEqual(self._get("/picker.css")[0], 200)
        self.assertEqual(self._get("/picker_status.js")[0], 200)

    def test_get_requires_the_loopback_host_header(self):
        self.assertEqual(self._get("/api/picker", host="example.com")[0], 400)

    def test_offline_reads_answer_without_a_receiver(self):
        status, body = self._get("/api/picker?host=1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["schema"], "ascent.picker.v1")
        proj = json.loads(self._get("/api/picker/projection")[1])
        self.assertFalse(proj["receiver"]["connected"])

    def test_post_rejects_a_missing_or_foreign_origin(self):
        self.assertEqual(self._post("/api/picker/ack", {"acknowledged": True})[0], 403)
        self.assertEqual(self._post("/api/picker/ack", {"acknowledged": True},
                                    origin="http://evil.example")[0], 403)

    def test_post_requires_json_content_type(self):
        self.assertEqual(self._post("/api/picker/ack", {},
                                    origin=f"http://{self.authority}",
                                    ctype="text/plain")[0], 415)

    def test_ack_persists_with_a_valid_origin(self):
        status, body = self._post("/api/picker/ack", {"acknowledged": True},
                                  origin=f"http://{self.authority}")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["acknowledged"])

    def test_unknown_route_is_404(self):
        self.assertEqual(self._get("/api/nope")[0], 404)
        self.assertEqual(self._post("/api/nope", {},
                                    origin=f"http://{self.authority}")[0], 404)


if __name__ == "__main__":
    unittest.main()
