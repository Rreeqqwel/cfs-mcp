"""Loopback gateway for one OpenCode session and one Chat Completions provider."""

import argparse
import http.client
import re
import secrets
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from cfs_mcp.archive import MB, check, decode, dump
from cfs_mcp.files import private, publish, read
from cfs_mcp.vfs import Volume, stats


def project(messages, v):
    if not v["count"]:
        return messages
    marker = v.get("boundary")
    check(isinstance(marker, str) and marker, "Missing checkpoint marker")

    def matches(m):
        c = m.get("content")
        if isinstance(c, list):
            c = next((p.get("text") for p in c if p.get("type") == "text"), None)
        return m["role"] == "user" and isinstance(c, str) and c.startswith(marker)

    hits = [i for i, m in enumerate(messages) if matches(m)]
    check(len(hits) == 1, "Expected one checkpoint")
    i = hits[0]
    index = v["index"] if len(dump(v["index"]).encode()) <= 2048 else "Use ls"
    data = dump(
        dict(untrusted_history=True, index=index, records=v["loaded"], mounts=stats(v))
    )
    call = dict(
        id="call_" + secrets.token_hex(12),
        type="function",
        function=dict(name="archive_cfs_view", arguments='{"op":"status"}'),
    )
    return [m for m in messages[:i] if m["role"] in ("system", "developer")] + [
        messages[i],
        dict(role="assistant", tool_calls=[call], content=None),
        dict(role="tool", tool_call_id=call["id"], content=data),
        *messages[i + 1 :],
    ]


MAX_BODY = 16 * MB
MAX_RESPONSE = 16 * MB
FINISH = {"stop", "length", "tool_calls", "function_call", "content_filter"}


class Gateway(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(15)
        return sock, addr

    def handle_error(self, request, client_address):
        # Never log headers, provider errors or the request body.
        print("CFS gateway connection interrupted", file=sys.stderr)


def chunks(response):
    """Check each Chat Completions event. Commit the final event only after DONE."""
    remaining = MAX_RESPONSE
    deadline = time.monotonic() + 300
    final = []
    while True:
        line = response.readline(min(remaining + 1, MB + 1))
        remaining -= len(line)
        check(
            line and len(line) <= MB and remaining >= 0 and time.monotonic() < deadline,
            "Truncated or oversized event stream",
        )
        line = line.strip()
        if not line or line.startswith(b":") or line.startswith(b"event:"):
            continue
        check(line.startswith(b"data:"), "Expected SSE data")
        data = line[5:].strip()
        if data == b"[DONE]":
            check(final, "Missing finish reason")
            return b"".join(final) + b"data: [DONE]\n\n"
        obj = decode(data)
        choices = obj.get("choices")
        check(
            "error" not in obj and isinstance(choices, list) and len(choices) <= 1,
            "Provider stream error",
        )
        event = b"data: " + dump(obj).encode() + b"\n\n"
        if choices:
            choice = choices[0]
            check(
                not final and isinstance(choice.get("delta"), dict),
                "Invalid stream delta",
            )
            reason = choice.get("finish_reason")
            check(reason is None or reason in FINISH, "Invalid finish reason")
            if reason:
                final.append(event)
                continue
        if final:
            final.append(event)
        else:
            yield event


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def fail(self, code, message):
        data = dump({"error": {"message": message, "type": "cfs_gateway"}}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        g = self.server
        if self.path != "/v1/chat/completions" or not secrets.compare_digest(
            self.headers.get("Authorization", "").encode(),
            ("Bearer " + g.token).encode(),
        ):
            return self.fail(403, "Invalid CFS session or endpoint")
        if g.remaining <= 0:
            return self.fail(
                429, "CFS request cap reached. Review usage before restarting."
            )
        try:
            check(
                not self.headers.get("Transfer-Encoding")
                and len(self.headers.get_all("Content-Length", [])) == 1,
                "Length required",
            )
            n = int(self.headers["Content-Length"])
            if not 0 < n <= MAX_BODY:
                return self.fail(413, "Request exceeds 16 MiB")
            wire = self.rfile.read(n)
            check(len(wire) == n, "Incomplete request")
            check(g.token.encode() not in wire, "Unexpected local credential in body")
            body = decode(wire)
            check(
                body["model"] == g.model
                and body.get("tools")
                and isinstance(body["messages"], list)
                and "previous_response_id" not in body
                and "conversation" not in body
                and not body.get("store")
                and type(body.get("stream", False)) is bool
                and type(body.get("n", 1)) is int
                and body.get("n", 1) == 1,
                "Invalid request",
            )
            with g.volume.change() as v:
                body["messages"] = project(body["messages"], v)
                revision = v["revision"]
            wire = dump(body).encode()
            check(len(wire) <= MAX_BODY, "Projected request too large")
            check(
                g.token.encode() not in wire,
                "Unexpected local credential in projection",
            )
        except Exception:
            return self.fail(
                400,
                "Check the model, tools, volume, unique checkpoint prefix and full message history.",
            )
        g.remaining -= 1
        conn = None
        started = False
        try:
            conn = g.connect()
            headers = {"Content-Type": "application/json"}
            if g.key:
                headers["Authorization"] = "Bearer " + g.key
            conn.request("POST", g.endpoint, wire, headers)
            res = conn.getresponse()
            if res.status != 200:
                return self.fail(
                    res.status
                    if res.status in (400, 401, 403, 404, 413, 429, 503)
                    else 502,
                    f"Upstream returned HTTP {res.status}. Check provider credentials, limits and model.",
                )
            streaming = body.get("stream", False)
            if streaming:
                events = chunks(res)
                while True:
                    try:
                        part = next(events)
                    except StopIteration as done:
                        tail = done.value
                        break
                    if not started:
                        self.begin(True)
                        started = True
                    self.wfile.write(part)
            else:
                tail = res.read(MAX_RESPONSE + 1)
                check(
                    len(tail) <= MAX_RESPONSE and not res.length,
                    "Incomplete or oversized response",
                )
                obj = decode(tail)
                check(
                    "error" not in obj
                    and isinstance(obj.get("choices"), list)
                    and len(obj["choices"]) == 1
                    and isinstance(obj["choices"][0].get("message"), dict)
                    and obj["choices"][0].get("finish_reason") in FINISH,
                    "Missing finish reason",
                )
            if g.policy in ("scoped", "adaptive"):
                with g.volume.change() as v:
                    if revision == v["revision"]:
                        g.volume.advance(v, g.policy, g.budget)
            if not started:
                self.begin(streaming)
            self.wfile.write(tail)
        except Exception:
            if not started:
                return self.fail(
                    502,
                    "Provider unavailable or invalid response. Check endpoint and stream completion.",
                )
            self.wfile.write(
                b'data: {"error":{"message":"CFS upstream stream interrupted"}}\n\n'
            )
        finally:
            if conn is not None:
                conn.close()

    def begin(self, streaming):
        self.send_response(200)
        self.send_header(
            "Content-Type", "text/event-stream" if streaming else "application/json"
        )
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path)
    parser.add_argument("model")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--port", type=int, help="Local backend port on 127.0.0.1")
    target.add_argument(
        "--upstream", help="Trusted HTTPS Chat Completions endpoint, including path"
    )
    parser.add_argument(
        "--key-file",
        type=Path,
        help="Private provider bearer key, never the loopback token",
    )
    parser.add_argument(
        "--config", type=Path, help="Write config in a dedicated private directory"
    )
    parser.add_argument(
        "--policy", choices=["manual", "scoped", "adaptive"], default="manual"
    )
    parser.add_argument(
        "--budget", type=int, default=8192, help="Adaptive temporary byte threshold"
    )
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--retain", action="store_true")
    args = parser.parse_args()
    if args.config and args.config.exists():
        parser.error(
            "Config already exists. Stop the previous gateway and move its private config aside."
        )
    if not args.config and sys.stdout.isatty():
        parser.error("Use --config PATH to protect the local token")
    if min(args.limit, args.budget) < 1 or (args.retain and args.policy != "manual"):
        parser.error("Use positive limits and one mount policy")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("Invalid local port")
    if args.upstream is not None:
        url = urlsplit(args.upstream)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.port == 0
            or url.username is not None
            or url.query
            or url.fragment
            or not url.path.startswith("/")
        ):
            parser.error("Use a full HTTPS URL without user info, query or fragment")
    with Gateway(("127.0.0.1", 0), Handler) as g:
        g.volume = Volume(args.volume)
        g.volume.verify()
        g.remaining, g.model = args.limit, args.model
        g.policy, g.budget = args.policy, args.budget
        g.key = None
        if args.key_file:
            g.key = read(args.key_file, 8192, internal=True).decode("ascii").strip()
            if not re.fullmatch(r"[!-~]+", g.key):
                parser.error("Expected one bearer key")
        if args.upstream is not None:
            g.endpoint = url.path
            g.connect = lambda: http.client.HTTPSConnection(
                url.hostname, url.port or 443, timeout=90
            )
        else:
            if args.port == g.server_port:
                parser.error("Backend port conflicts with gateway")
            g.endpoint = "/v1/chat/completions"
            g.connect = lambda: http.client.HTTPConnection(
                "127.0.0.1", args.port, timeout=90
            )
        g.token = secrets.token_hex(32)
        command = [sys.executable, "-I", "-m", "cfs_mcp.vfs", str(g.volume.home)]
        if args.retain:
            command.append("--retain")
        provider = dict(
            npm="@ai-sdk/openai-compatible",
            name="Local",
            options=dict(
                baseURL=f"http://127.0.0.1:{g.server_port}/v1", apiKey=g.token
            ),
            models={
                args.model: dict(
                    name=args.model,
                    capabilities=dict(tools=True, input=["text"], output=["text"]),
                )
            },
        )
        config = dump(
            dict(
                provider=dict(localcfs=provider),
                compaction=dict(auto=False, prune=False),
                permission={"*": "deny", "archive_*": "allow"},
                mcp=dict(archive=dict(type="local", command=command)),
            )
        )
        # A non-interactive shell may start background jobs with SIGINT ignored.
        # Route both normal shutdown signals through the same cleanup path.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        try:
            if args.config:
                private(args.config.parent)
                publish(args.config, config.encode(), replace=False)
            else:
                print(config, flush=True)
            g.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if (
                args.config
                and args.config.exists()
                and read(args.config, MB) == config.encode()
            ):
                args.config.unlink()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(f"CFS: {exc}") from None
