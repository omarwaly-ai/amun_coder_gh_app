from __future__ import annotations

import json
import re
import ssl
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


class _Handler(BaseHTTPRequestHandler):
    server: "RecordingHTTPServer"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode("utf-8", errors="replace")
        self.server.requests.append({
            "method": self.command,
            "path": self.path,
            "headers": dict(self.headers.items()),
            "body": body,
        })

    def _json(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(raw)

    def _special_route(self) -> bool:
        from urllib.parse import parse_qs, urlsplit

        path = urlsplit(self.path).path
        token_match = re.fullmatch(r"/app/installations/(\d+)/access_tokens", path)
        if self.command == "POST" and token_match:
            import jwt

            authorization = self.headers.get("Authorization", "")
            app_jwt = authorization.removeprefix("Bearer ")
            jwt.decode(app_jwt, self.server.app_public_key, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
            self.server.token_counter += 1
            token = f"ghs_token{self.server.token_counter}_abcdefghijklmnopqrstuvwxyz"
            self._json(201, {"token": token, "expires_at": "2026-12-07T12:00:00Z", "permissions": {"contents": "write"}})
            return True
        if path == "/empty":
            self.send_response(204)
            self.end_headers()
            return True
        if path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "https://example.com/credential-leak")
            self.end_headers()
            return True
        if path == "/repos/example/repo/actions/jobs/1/logs":
            self.send_response(302)
            self.send_header("Location", f"https://localhost:{self.server.server_port}/temporary-log-download")
            self.end_headers()
            return True
        if path == "/temporary-log-download":
            raw = b"step 1\nfailure: test did not pass\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return True
        if path == "/error":
            self._json(
                403,
                {"message": "Resource not accessible by integration", "documentation_url": "https://docs.github.com", "token": "ghs_leaked_abcdefghijklmnop"},
                {
                    "Retry-After": "120",
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "1893456000",
                },
            )
            return True
        if path == "/large":
            self._json(200, {"body": "x" * 4096})
            return True
        if path == "/large-error":
            self._json(422, {"message": "denied", "errors": [{"description": "x" * 30_000}]})
            return True
        if path == "/installation/repositories" and self.command == "GET":
            self._json(200, {
                "total_count": 1,
                "repositories": [{
                    "full_name": "example/repo",
                    "id": 99,
                    "node_id": "drop this",
                }],
            })
            return True
        if path == "/repos/example/repo/issues/42/comments" and self.command == "GET":
            self._json(200, [{
                "id": 88,
                "user": {"login": "reviewer", "avatar_url": "drop this"},
                "body": "Discussion",
                "created_at": "2026-01-01T00:00:00Z",
                "html_url": "drop this",
                "node_id": "drop this",
            }])
            return True
        if path == "/repos/example/repo/issues/42/comments" and self.command == "POST":
            self._json(201, {
                "id": 89,
                "html_url": "https://example/repo/issues/42#issuecomment-89",
                "user": {"login": "my-app[bot]", "avatar_url": "drop this"},
                "body": self.server.requests[-1]["body"]["body"],
                "node_id": "drop this",
            })
            return True
        if path == "/repos/example/repo/pulls" and self.command == "GET":
            self._json(200, [{
                "number": 8,
                "title": "Add feature",
                "head": {"ref": "feature", "sha": "a" * 40},
                "base": {"ref": "main", "sha": "b" * 40},
                "node_id": "drop this",
            }])
            return True
        if path == "/repos/example/repo/pulls" and self.command == "POST":
            self._json(201, {
                "id": 900,
                "number": 9,
                "html_url": "https://example/repo/pull/9",
                "state": "open",
                "node_id": "drop this",
            })
            return True
        if path == "/repos/example/repo/pulls/8" and self.command == "GET":
            self._json(200, {"head": {"sha": self.server.pull_head_sha}, "node_id": "drop this"})
            return True
        if path == "/repos/example/repo/pulls/8/reviews" and self.command == "POST":
            self._json(200, {
                "id": 77,
                "state": "APPROVED",
                "html_url": "https://example/repo/pull/8#review-77",
                "body": "drop this",
                "node_id": "drop this",
            })
            return True
        if path == "/repos/example/repo/pulls/8/merge" and self.command == "PUT":
            self._json(200, {
                "merged": True,
                "message": "Merged",
                "sha": self.server.requests[-1]["body"]["sha"],
                "html_url": "https://example/repo/pull/8",
                "node_id": "drop this",
            })
            return True
        if path == "/repos/example/repo/issues" and self.command == "POST":
            self._json(201, {
                "number": 7,
                "html_url": "https://example/repo/issues/7",
                "state": "open",
                "title": self.server.requests[-1]["body"]["title"],
                "body": "drop this raw field",
                "node_id": "drop this too",
            })
            return True
        if path == "/repos/example/repo/issues" and self.command == "GET":
            page = parse_qs(urlsplit(self.path).query).get("page", ["1"])[0]
            state = parse_qs(urlsplit(self.path).query).get("state", ["open"])[0]
            if page == "1" and state == "closed":
                self._json(200, [{
                    "number": 2,
                    "title": "Closed issue",
                    "state": "closed",
                    "user": {"login": "alice", "avatar_url": "drop this"},
                    "labels": [{"name": "bug", "url": "drop this"}],
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-02T00:00:00Z",
                    "pull_request": {"html_url": "https://example/repo/pull/2"},
                    "node_id": "drop this",
                }])
                return True
            if page == "1":
                base = f"https://localhost:{self.server.server_port}"
                self._json(
                    200,
                    [{"number": 1, "title": "first"}],
                    {"Link": f'<{base}/repos/example/repo/issues?page=2&per_page=15>; rel="next"'},
                )
            else:
                self._json(200, [{"number": 2, "title": "second"}])
            return True
        if path == "/repos/example/repo/issues/42" and self.command == "GET":
            self._json(200, {
                "number": 42,
                "title": "Filtered issue",
                "body": "useful",
                "user": {"login": "omar", "avatar_url": "https://example/avatar"},
                "node_id": "drop-me",
            })
            return True
        if path == "/repos/example/repo" and self.command == "GET":
            self._json(
                200,
                {"full_name": "example/repo", "private": False},
                {"X-RateLimit-Remaining": "4999", "X-RateLimit-Reset": "1893456000"},
            )
            return True
        if path == "/app" and self.command == "GET":
            self._json(200, {"slug": "my-app"})
            return True
        if path == "/users/my-app%5Bbot%5D" and self.command == "GET":
            self._json(200, {"id": 456, "login": "my-app[bot]"})
            return True
        return False

    def do_GET(self) -> None:
        self._record()
        if not self._special_route():
            self._json(200, {"method": "GET", "path": self.path})

    def _echo(self) -> None:
        self._record()
        if not self._special_route():
            self._json(200, {"method": self.command, "path": self.path, "body": self.server.requests[-1]["body"]})

    do_POST = _echo
    do_PUT = _echo
    do_PATCH = _echo
    do_DELETE = _echo


class RecordingHTTPServer(ThreadingHTTPServer):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.requests: list[dict[str, Any]] = []
        self.token_counter = 0
        self.app_public_key: Any = None
        self.pull_head_sha = "a" * 40


class LocalHTTPSServer:
    def __init__(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256())
        )
        self.key_path = root / "server-key.pem"
        self.cert_path = root / "server-cert.pem"
        self.key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        self.cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        self.server = RecordingHTTPServer(("localhost", 0), _Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert_path, self.key_path)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "LocalHTTPSServer":
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tempdir.cleanup()

    @property
    def api_base(self) -> str:
        return f"https://localhost:{self.server.server_port}"

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.server.requests

    def client_context(self) -> ssl.SSLContext:
        return ssl.create_default_context(cafile=str(self.cert_path))
