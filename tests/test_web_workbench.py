"""Regression checks for the single-user workbench and static demo."""
import base64
import io
import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from zipfile import ZipFile

import web


class WebTests(unittest.TestCase):
    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Workbench)
        self.httpd.key = "test-key"
        self.httpd.document = b"sample"
        self.host = "127.0.0.1:%d" % self.httpd.server_port
        self.startup = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self.startup.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path, files=None, **headers):
        conn = HTTPConnection(self.host, timeout=30)
        self.addCleanup(conn.close)
        if files is not None:
            headers.setdefault("Origin", "http://" + self.host)
            headers.setdefault("X-KB-Key", self.httpd.key)
            conn.request("POST", path, json.dumps(files), headers)
        else:
            conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        return response.status, response.read()

    def test_read_only_demo(self):
        self.httpd.key = ""
        self.httpd.document = web.page()
        status, body = self.request("/", Host="demo.example")
        self.assertEqual(status, 200)
        self.assertIn(b'"bundle":', body)
        self.assertNotIn(b'"files":', body)
        self.assertNotIn(b"kb-web-", body)
        self.assertEqual(self.request("/.env")[0], 404)
        for route in ("/preview", "/pack"):
            self.assertEqual(self.request(route, [])[0], 403)

    def test_local_origin_and_key(self):
        self.assertEqual(self.request("/", Host="demo.example")[0], 404)
        self.assertEqual(self.request("/preview", [], Origin="https://demo.example")[0], 403)
        self.assertEqual(self.request("/pack", [], **{"X-KB-Key": "wrong"})[0], 403)

    def test_invalid_file_names(self):
        for names in (["../test.txt"], ["bad.exe"], ["a.txt", "A.txt"]):
            payload = [{"name": n, "data": "YQ=="} for n in names]
            self.assertEqual(self.request("/preview", payload)[0], 400)

    def test_private_batch(self):
        items = [{"name": "笔记.md", "data": web.encoded(b"sample text")}]
        status, body = self.request("/preview", items)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)[0]["text"], "sample text")
        status, body = self.request("/pack", items)
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual([r["source"] for r in result["rows"]], ["笔记.md"])
        with ZipFile(io.BytesIO(base64.b64decode(result["zip"]))) as archive:
            self.assertIn("manifest.jsonl", archive.namelist())
            self.assertEqual(len(archive.namelist()), 2)
            self.assertIsNone(archive.testzip())
