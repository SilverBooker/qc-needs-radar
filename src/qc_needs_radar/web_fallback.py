"""On-demand localhost HTTP fallback workbench for WorkBuddy / CLI MCP hosts.

Serves the exact same single-file HTML bundle used by MCP Apps (`ui://`),
injecting a per-process CSRF token and routing `/api/tool/<name>` to an
explicitly allowlisted set of safe app handlers.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

from .config import get_static_html_path

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


class LocalWebFallback:
    """Thread-safe lazy localhost server for the identical single-file HTML workbench."""

    def __init__(self, tool_handlers: dict[str, ToolHandler]) -> None:
        self._tool_handlers = dict(tool_handlers)
        self._token = secrets.token_hex(24)
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None

    @property
    def url(self) -> str | None:
        return f"http://127.0.0.1:{self._port}/" if self._port else None

    def ensure_started(self) -> str:
        with self._lock:
            if self._server is not None and self._port is not None:
                return f"http://127.0.0.1:{self._port}/"

            token = self._token
            handlers = self._tool_handlers

            class _Handler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                    # Never pollute MCP stdio transport on stdout/stderr
                    return

                def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(raw)

                def do_GET(self) -> None:  # noqa: N802
                    parsed = urlparse(self.path)
                    if parsed.path in ("/", "/index.html"):
                        html_path = get_static_html_path()
                        if not html_path.is_file():
                            self._send_json(
                                HTTPStatus.INTERNAL_SERVER_ERROR,
                                {"ok": False, "error": f"UI 文件不存在: {html_path}"},
                            )
                            return
                        html = html_path.read_text(encoding="utf-8")
                        inject = (
                            "<script>window.__QC_WEB_BRIDGE__="
                            + json.dumps({"mode": "web", "token": token})
                            + ";</script>"
                        )
                        if "</head>" in html:
                            html = html.replace("</head>", inject + "</head>", 1)
                        else:
                            html = inject + html
                        body = html.encode("utf-8")
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(body)
                        return

                    if parsed.path == "/api/health":
                        self._send_json(HTTPStatus.OK, {"ok": True, "mode": "web"})
                        return

                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

                def do_POST(self) -> None:  # noqa: N802
                    parsed = urlparse(self.path)
                    if not parsed.path.startswith("/api/tool/"):
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
                        return

                    # Strict localhost Origin + per-process token verification
                    origin = self.headers.get("Origin")
                    if origin:
                        o_parsed = urlparse(origin)
                        if o_parsed.hostname not in ("127.0.0.1", "localhost"):
                            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden origin"})
                            return

                    req_token = self.headers.get("X-Workbench-Token", "")
                    if not hmac.compare_digest(req_token, token):
                        self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid workbench token"})
                        return

                    tool_name = parsed.path.removeprefix("/api/tool/").strip("/")
                    handler = handlers.get(tool_name)
                    if handler is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"ok": False, "error": f"Tool not allowed in web bridge: {tool_name}"},
                        )
                        return

                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                    except ValueError:
                        length = 0
                    raw_body = self.rfile.read(min(length, 2 * 1024 * 1024)) if length > 0 else b"{}"
                    try:
                        args = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                        if not isinstance(args, dict):
                            args = {}
                    except json.JSONDecodeError:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body"})
                        return

                    try:
                        result = handler(args)
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "structuredContent": result,
                                "isError": False,
                            },
                        )
                    except Exception as exc:  # noqa: BLE001
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {
                                "structuredContent": {"ok": False, "error": str(exc)},
                                "isError": True,
                            },
                        )

            srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            srv.daemon_threads = True
            self._port = int(srv.server_address[1])
            self._server = srv
            self._thread = threading.Thread(target=srv.serve_forever, name="qc-needs-radar-web", daemon=True)
            self._thread.start()
            return f"http://127.0.0.1:{self._port}/"

    def open_in_browser(self, *, launch_browser: bool = True) -> dict[str, Any]:
        url = self.ensure_started()
        opened = False
        if launch_browser:
            try:
                opened = bool(webbrowser.open(url))
            except Exception:  # noqa: BLE001
                opened = False
        return {"ok": True, "url": url, "browser_opened": opened}

    def shutdown(self) -> None:
        with self._lock:
            if self._server is not None:
                self._server.shutdown()
                self._server.server_close()
                self._server = None
                self._port = None
