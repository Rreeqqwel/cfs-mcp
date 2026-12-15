import http.client
import json
import os
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from cfs_mcp.adapters.opencode import Gateway, Handler
from cfs_mcp.vfs import Volume

PART = b'data: {"choices":[{"delta":{"content":"yes"},"finish_reason":null}]}\r\n\r\n'
END = b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
DONE = b"data: [DONE]\n\n"
BODY = dict(
    model="demo",
    messages=[dict(role="user", content="old"), dict(role="user", content="NEXT ask")],
    tools=[dict(type="function", function=dict(name="archive_cfs_view"))],
    stream=True,
)


class Backend(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        s = self.server
        s.received.append(
            (
                dict(self.headers),
                json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
            )
        )
        self.send_response(s.code)
        self.end_headers()
        self.wfile.write(s.data)


@unittest.skipUnless(os.name == "posix", "POSIX gateway")
class GatewayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.b = HTTPServer(("127.0.0.1", 0), Backend)
        self.b.code = 200
        self.b.data = PART + END + DONE
        self.b.received = []
        g = self.g = Gateway(("127.0.0.1", 0), Handler)
        g.volume = Volume(Path(temp.name) / "volume")
        g.volume.append(
            b'{"content":"MARKER"}\n',
            [dict(path="data", title="Test", description="Test", ranges=[[1, 1]])],
            1,
            boundary="NEXT ",
        )
        g.volume.operate("mount", ids=[1])
        g.policy = "scoped"
        g.budget = 100
        g.connect = lambda: http.client.HTTPConnection(
            "127.0.0.1", self.b.server_port, timeout=3
        )
        g.token = "client-only"
        g.key = "provider-only"
        g.model = "demo"
        g.remaining = 12
        g.endpoint = "/v1/chat/completions"
        for server in [self.b, g]:
            thread = threading.Thread(
                target=server.serve_forever, args=(0.01,), daemon=True
            )
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join, 2)
            self.addCleanup(server.shutdown)

    def send(self, body=BODY, token="client-only"):
        c = http.client.HTTPConnection("127.0.0.1", self.g.server_port, timeout=5)
        try:
            c.request(
                "POST",
                self.g.endpoint,
                json.dumps(body).encode(),
                {
                    "Authorization": "Bearer " + token,
                    "Cookie": "private",
                    "X-API-Key": "private",
                },
            )
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_auth(self):
        self.assertEqual(self.send(token="wrong")[0], 403)
        for arg in [
            dict(model="other"),
            dict(n=2),
            dict(metadata={"credential": self.g.token}),
            dict(previous_response_id="prior"),
            dict(store=True),
            dict(conversation="saved"),
            dict(messages=[]),
            dict(tools=[]),
        ]:
            self.assertEqual(self.send(dict(BODY, **arg))[0], 400)
        self.assertFalse(self.b.received)
        status, data = self.send()
        self.assertEqual(status, 200)
        self.assertTrue(data.endswith(DONE))
        headers, body = self.b.received[0]
        self.assertEqual(headers["Authorization"], "Bearer provider-only")
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("X-API-Key", headers)
        self.assertNotIn("client-only", str(self.b.received))
        self.assertNotIn("old", str(body["messages"]))
        self.assertIn("MARKER", body["messages"][-1]["content"])
        self.assertEqual(body["messages"][-1]["role"], "tool")
        self.assertEqual(self.g.volume.operate("status")["active"], [])
        self.send()
        self.assertNotIn("MARKER", str(self.b.received[-1]))
        self.g.remaining = 0
        self.assertEqual(self.send()[0], 429)

    def test_interrupted(self):
        for response in [
            PART,
            PART + END,
            PART + DONE,
            PART + END.replace(b"stop", b"error") + DONE,
            PART + END.replace(b"stop", b"unexpected") + DONE,
            PART + END + PART + DONE,
            PART + b'data: {"error":"private"}\n\n',
        ]:
            self.b.data = response
            status, data = self.send()
            self.assertEqual(status, 200)
            self.assertIn(b"interrupted", data)
            self.assertNotIn(b"private", data)
            self.assertNotIn(DONE, data)
            self.assertNotIn(b'"finish_reason":"stop"', data)
            self.assertEqual(self.g.volume.operate("status")["active"], [1])
        self.b.data = PART + END + DONE
        self.assertTrue(self.send()[1].endswith(DONE))
        self.assertFalse(self.g.volume.operate("status")["active"])

    def test_errors(self):
        self.b.data = b"provider-private"
        for code, expected in [
            (401, 401),
            (302, 502),
            (429, 429),
            (500, 502),
            (200, 502),
        ]:
            self.b.code = code
            status, data = self.send()
            self.assertEqual(status, expected)
            self.assertNotIn(b"provider-private", data)
        with patch("cfs_mcp.adapters.opencode.MAX_BODY", 10):
            self.assertEqual(self.send()[0], 413)
        self.b.data = PART + END + DONE
        with patch("cfs_mcp.adapters.opencode.MAX_RESPONSE", 10):
            self.assertEqual(self.send()[0], 502)
        self.assertEqual(self.g.volume.operate("status")["active"], [1])

    def test_false_success(self):
        self.b.data = b'{"choices":[{"finish_reason":"stop"}]}'
        self.assertEqual(self.send(dict(BODY, stream=False))[0], 502)
        self.assertEqual(self.g.volume.operate("status")["active"], [1])
        self.b.data = (
            PART + END + b'data: {"choices":[],"usage":{"prompt_tokens":12}}\n\n' + DONE
        )
        status, data = self.send()
        self.assertEqual(status, 200)
        self.assertIn(b"prompt_tokens", data)
        self.assertTrue(data.endswith(DONE))

    def test_bad_upstream(self):
        for url in ["", "http://localhost/v1", "https://localhost:0/v1"]:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "cfs_mcp.adapters.opencode",
                    str(self.g.volume.home),
                    "demo",
                    "--upstream",
                    url,
                ],
                capture_output=True,
                timeout=10,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(proc.stdout)
            self.assertIn(b"HTTPS URL", proc.stderr)

    def test_non_stream(self):
        self.b.data = (
            b'{"choices":[{"finish_reason":"stop","message":{"content":"ok"}}]}'
        )
        self.g.key = None
        self.assertEqual(self.send(dict(BODY, stream=False)), (200, self.b.data))
        self.assertNotIn("Authorization", self.b.received[0][0])


@unittest.skipUnless(
    sys.platform == "linux" and shutil.which("openssl"), "Linux HTTPS fixture"
)
class Provider(unittest.TestCase):
    def test_https_config_and_restart(self):
        with (
            tempfile.TemporaryDirectory() as d,
            HTTPServer(("127.0.0.1", 0), Backend) as backend,
        ):
            root = Path(d)
            cert = root / "localhost.crt"
            secret = root / "localhost.pem"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-x509",
                    "-days",
                    "1",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1",
                    "-keyout",
                    secret,
                    "-out",
                    cert,
                ],
                check=True,
                capture_output=True,
                timeout=10,
            )
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, secret)
            backend.socket = ctx.wrap_socket(backend.socket, server_side=True)
            backend.code = 200
            backend.received = []
            backend.data = PART + END + DONE
            thread = threading.Thread(
                target=backend.serve_forever, args=(0.01,), daemon=True
            )
            thread.start()
            config = root / "opencode.jsonc"
            key = root / "provider.key"
            key.write_text("test-upstream-secret")
            key.chmod(0o600)
            cmd = [
                sys.executable,
                "-I",
                "-m",
                "cfs_mcp.adapters.opencode",
                str(root / "volume"),
                "demo",
                "--upstream",
                f"https://127.0.0.1:{backend.server_port}/v1/chat/completions",
                "--key-file",
                str(key),
                "--config",
                str(config),
                "--limit",
                "1",
            ]
            env = dict(
                PATH=os.environ["PATH"], HOME=d, LANG="C.UTF-8", SSL_CERT_FILE=str(cert)
            )
            prior = None
            try:
                for stop in (signal.SIGINT, signal.SIGTERM):
                    p = subprocess.Popen(
                        cmd,
                        cwd=root,
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    try:
                        for _ in range(120):
                            if config.exists() or p.poll() is not None:
                                break
                            time.sleep(0.05)
                        self.assertTrue(config.exists())
                        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                        options = json.loads(config.read_bytes())["provider"][
                            "localcfs"
                        ]["options"]
                        self.assertNotIn(key.read_text(), config.read_text())
                        target = urlsplit(options["baseURL"])
                        self.assertEqual(target.hostname, "127.0.0.1")
                        self.assertNotEqual(prior, options["apiKey"])
                        prior = options["apiKey"]
                        for status in (200, 429):
                            c = http.client.HTTPConnection(
                                target.hostname, target.port, timeout=5
                            )
                            try:
                                c.request(
                                    "POST",
                                    target.path + "/chat/completions",
                                    json.dumps(BODY).encode(),
                                    {"Authorization": "Bearer " + prior},
                                )
                                r = c.getresponse()
                                self.assertEqual(r.status, status)
                                r.read()
                            finally:
                                c.close()
                        self.assertEqual(
                            backend.received[-1][0]["Authorization"],
                            "Bearer " + key.read_text(),
                        )
                        self.assertNotIn(prior, str(backend.received))
                    finally:
                        if p.poll() is None:
                            p.send_signal(stop)
                        try:
                            stdout, stderr = p.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            p.kill()
                            p.communicate()
                            raise
                        self.assertNotIn(key.read_bytes(), stdout + stderr)
                    self.assertEqual(p.returncode, 0)
                    self.assertFalse(config.exists())
            finally:
                backend.shutdown()
                thread.join(2)
            self.assertEqual(len(backend.received), 2)
