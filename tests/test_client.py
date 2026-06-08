import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple

from tactasai import APIError, SEARCH_MODE_HYBRID, TactasAI


class RecordedRequest:
    def __init__(self, method: str, path: str, headers: Dict[str, str], body: bytes) -> None:
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body


class MockServer:
    def __init__(self) -> None:
        self.requests: List[RecordedRequest] = []
        self.responses: List[Tuple[int, Dict[str, str], bytes]] = []

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._handle()

            def do_POST(self) -> None:
                self._handle()

            def do_PATCH(self) -> None:
                self._handle()

            def do_DELETE(self) -> None:
                self._handle()

            def do_PUT(self) -> None:
                self._handle()

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length else b""
                outer.requests.append(
                    RecordedRequest(
                        self.command,
                        self.path,
                        {key: value for key, value in self.headers.items()},
                        body,
                    )
                )

                if outer.responses:
                    status, headers, payload = outer.responses.pop(0)
                else:
                    status, headers, payload = 200, {}, b"{}"

                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def enqueue(self, status: int, payload: Any, headers: Dict[str, str] | None = None) -> None:
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.responses.append((status, headers or {"Content-Type": "application/json"}, body))


class ClientTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = MockServer()
        self.server.start()

    def tearDown(self) -> None:
        self.server.stop()

    def client(self, **kwargs: Any) -> TactasAI:
        return TactasAI(api_key="test-key", base_url=self.server.url, retry_max=0, **kwargs)

    def test_submit_message_sets_headers_and_body(self) -> None:
        self.server.enqueue(
            202,
            {
                "message": {
                    "ID": "message-1",
                    "OrganizationID": "org-1",
                    "WorkspaceID": "workspace-1",
                    "SessionID": "session-1",
                    "Role": "user",
                },
                "run": {
                    "ID": "run-1",
                    "OrganizationID": "org-1",
                    "WorkspaceID": "workspace-1",
                    "SessionID": "session-1",
                    "Status": "queued",
                },
            },
        )

        response = self.client().submit_message(
            "workspace-1",
            "session-1",
            content_text="hello",
            idempotency_key="idem-1",
            headers={"X-Request-ID": "req-1"},
        )

        self.assertEqual(response["run"]["ID"], "run-1")
        request = self.server.requests[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.path, "/v1/workspaces/workspace-1/agent/sessions/session-1/messages")
        self.assertEqual(_header(request.headers, "Authorization"), "Bearer test-key")
        self.assertEqual(_header(request.headers, "Idempotency-Key"), "idem-1")
        self.assertEqual(_header(request.headers, "X-Request-ID"), "req-1")
        self.assertEqual(json.loads(request.body), {"content_text": "hello"})

    def test_search_knowledge(self) -> None:
        self.server.enqueue(
            200,
            {"results": [{"document_id": "doc-1", "title": "Roadmap", "score": 0.98, "snippet": "Launch plan"}]},
        )

        results = self.client().search_knowledge(
            "workspace-1",
            query="roadmap",
            mode=SEARCH_MODE_HYBRID,
            limit=5,
        )

        self.assertEqual(results[0]["document_id"], "doc-1")
        self.assertEqual(
            json.loads(self.server.requests[0].body),
            {"query": "roadmap", "mode": "hybrid", "limit": 5},
        )

    def test_api_error(self) -> None:
        self.server.enqueue(
            401,
            {"error": {"code": "unauthorized", "message": "missing API key"}},
            {"Content-Type": "application/json", "X-Request-ID": "req-err"},
        )

        with self.assertRaises(APIError) as raised:
            self.client().list_sessions("workspace-1")

        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.code, "unauthorized")
        self.assertEqual(raised.exception.request_id, "req-err")

    def test_retries_retryable_status(self) -> None:
        self.server.enqueue(429, {"error": {"code": "rate_limited", "message": "try again"}})
        self.server.enqueue(200, {"sessions": []})

        client = TactasAI(
            api_key="test-key",
            base_url=self.server.url,
            retry_max=1,
            retry_wait_min=0,
            retry_wait_max=0,
        )

        sessions = client.list_sessions("workspace-1")
        self.assertEqual(sessions, [])
        self.assertEqual(len(self.server.requests), 2)

    def test_raw_request(self) -> None:
        self.server.enqueue(200, {"ok": True})

        response = self.client().raw_request("GET", "/v1/new-endpoint", query={"cursor": "abc"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(self.server.requests[0].path, "/v1/new-endpoint?cursor=abc")

    def test_watch_run_events(self) -> None:
        self.server.enqueue(
            200,
            {
                "events": [
                    {
                        "ID": 1,
                        "OrganizationID": "org-1",
                        "WorkspaceID": "workspace-1",
                        "RunID": "run-1",
                        "Type": "started",
                        "Sequence": 1,
                    }
                ]
            },
        )
        self.server.enqueue(
            200,
            {
                "events": [
                    {
                        "ID": 2,
                        "OrganizationID": "org-1",
                        "WorkspaceID": "workspace-1",
                        "RunID": "run-1",
                        "Type": "completed",
                        "Sequence": 2,
                    }
                ]
            },
        )

        watcher = self.client().watch_run_events("workspace-1", "run-1", limit=2, poll_interval=0.001)
        first = next(watcher)
        second = next(watcher)

        self.assertEqual(first["Sequence"], 1)
        self.assertEqual(second["Sequence"], 2)
        self.assertIn("after_sequence=1", self.server.requests[1].path)

def _header(headers: Dict[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return ""


if __name__ == "__main__":
    unittest.main()
