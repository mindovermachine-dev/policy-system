"""A stateful stand-in for Authentik's admin API, served over loopback HTTP."""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

from ps_service.invitations.owner_enrolment import ADMIN_GROUP_NAME, BLUEPRINT_NAME

if TYPE_CHECKING:
    from collections.abc import Generator

TOKEN = "test-service-token"
GROUP_PK = "group-uuid"


@dataclass
class FakeAuthentik:
    """Authentik's state, and what it was asked.

    Attributes:
        users: Accounts by primary key.
        devices: Number of authenticators by user primary key.
        blueprint_statuses: Statuses reported in turn; the last one repeats.
        has_admin_group: Whether the administrator group exists.
        fail: HTTP status to answer, by `"METHOD path-suffix"`.
        requests: Every request as `"METHOD path"`, without the query.
        link_queries: The query of each recovery request.
    """

    users: dict[int, dict[str, object]] = field(default_factory=dict)
    devices: dict[int, int] = field(default_factory=dict)
    blueprint_statuses: list[str] = field(default_factory=lambda: ["successful"])
    has_admin_group: bool = True
    fail: dict[str, int] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    link_queries: list[str] = field(default_factory=list)
    base_url: str = ""

    def writes(self) -> list[str]:
        """The requests that change something."""
        return [request for request in self.requests if not request.startswith("GET ")]

    def answer(self, method: str, target: str, token: str, body: bytes) -> tuple[int, object]:
        """Answer one request with a status and a JSON payload (`None` for an empty body)."""
        parts = urlsplit(target)
        path = parts.path.removeprefix("/auth/api/v3")
        query = parse_qs(parts.query)
        self.requests.append(f"{method} {path}")
        if token != f"Bearer {TOKEN}":
            return 403, {"detail": "Token invalid/expired"}
        for key, status in self.fail.items():
            verb, suffix = key.split(" ")
            if verb == method and path.endswith(suffix):
                return status, {"detail": "secret upstream detail"}
        if method == "GET":
            return self._read(path, query)
        return self._write(method, path, parts.query, body)

    def _read(self, path: str, query: dict[str, list[str]]) -> tuple[int, object]:
        rows: list[dict[str, object]] = []
        if path == "/core/users/me/":
            return 200, {"user": {"pk": 1}}
        if path == "/managed/blueprints/":
            assert query["name"] == [BLUEPRINT_NAME]
            statuses = self.blueprint_statuses
            status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            rows = [{"name": BLUEPRINT_NAME, "pk": "bp-uuid", "status": status}]
        elif path == "/core/users/":
            # Every account is returned, so a caller that trusts the filter picks the wrong one.
            rows = [{"pk": pk, **user} for pk, user in self.users.items()]
        elif path == "/core/groups/" and self.has_admin_group:
            rows = [{"name": ADMIN_GROUP_NAME, "pk": GROUP_PK}]
        elif path == "/authenticators/admin/all/":
            return 200, [{"pk": n} for n in range(self.devices.get(int(query["user"][0]), 0))]
        return 200, {"results": rows}

    def _write(self, method: str, path: str, query: str, body: bytes) -> tuple[int, object]:
        if path.endswith("/apply/"):
            return 200, {}
        if path == "/core/users/":
            pk = max(self.users, default=10) + 1
            self.users[pk] = json.loads(body)
            return 201, {"pk": pk}
        user_pk = int(path.split("/")[3])
        if method == "DELETE":
            del self.users[user_pk]
            return 204, None
        self.link_queries.append(query)
        return 200, {
            "link": f"{self.base_url}/if/flow/ps-passkey-recovery/?flow_token=SECRET-{user_pk}"
        }


@contextmanager
def serve(fake: FakeAuthentik) -> Generator[FakeAuthentik]:
    """Serve `fake` under the `/auth` prefix on a free loopback port."""

    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, payload = fake.answer(
                self.command, self.path, self.headers.get("Authorization", ""), body
            )
            raw = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = _handle  # noqa: N815 - name fixed by BaseHTTPRequestHandler
        do_POST = _handle  # noqa: N815 - name fixed by BaseHTTPRequestHandler
        do_DELETE = _handle  # noqa: N815 - name fixed by BaseHTTPRequestHandler

        def log_message(self, format: str, *args: object) -> None:
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fake.base_url = f"http://127.0.0.1:{server.server_port}/auth"
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
