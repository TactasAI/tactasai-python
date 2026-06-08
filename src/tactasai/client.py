from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Generator, Iterable, Mapping, Optional, Sequence

DEFAULT_BASE_URL = "https://api.tactas.ai"
DEFAULT_USER_AGENT = "tactasai-python/0.1.0"

JSON = Dict[str, Any]


@dataclass(frozen=True)
class RawResponse:
    """Raw response returned by raw_request."""

    status_code: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class APIError(Exception):
    """Raised when TactasAI returns a non-success status code."""

    def __init__(
        self,
        status_code: int,
        *,
        code: str = "",
        message: str = "",
        body: bytes = b"",
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.body = body
        self.headers = dict(headers or {})
        self.request_id = self.headers.get("X-Request-ID", "")

        label = f"{code}: {message}" if code and message else message or f"HTTP {status_code}"
        super().__init__(f"tactasai: {label}")


class TactasAIClient:
    """Synchronous client for the TactasAI API."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        user_agent: str = DEFAULT_USER_AGENT,
        retry_max: int = 2,
        retry_wait_min: float = 0.5,
        retry_wait_max: float = 8.0,
        opener: Optional[urllib.request.OpenerDirector] = None,
    ) -> None:
        if retry_max < 0:
            raise ValueError("retry_max cannot be negative")
        if retry_wait_min < 0 or retry_wait_max < 0:
            raise ValueError("retry wait values cannot be negative")
        if retry_wait_max and retry_wait_min > retry_wait_max:
            raise ValueError("retry_wait_min cannot exceed retry_wait_max")

        self.api_key = api_key if api_key is not None else os.getenv("TACTASAI_API_KEY", "")
        self.base_url = (base_url or os.getenv("TACTASAI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent
        self.retry_max = retry_max
        self.retry_wait_min = retry_wait_min
        self.retry_wait_max = retry_wait_max
        self.retry_statuses = {429, 500, 502, 503, 504}
        self._opener = opener or urllib.request.build_opener()

    def raw_request(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        expected_status: Optional[Sequence[int]] = None,
    ) -> RawResponse:
        """Send a request and return raw response bytes."""

        return self._request(
            method,
            path,
            query=query,
            json_body=json_body,
            headers=headers,
            expected_status=expected_status,
            raw=True,
        )

    def create_session(
        self,
        workspace_id: str,
        *,
        title: str = "",
        model_profile_id: str = "",
        tool_profile_id: str = "",
        retention_policy: str = "",
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        body = _clean(
            {
                "title": title,
                "model_profile_id": model_profile_id,
                "tool_profile_id": tool_profile_id,
                "retention_policy": retention_policy,
            }
        )
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/sessions",
            json_body=body,
            headers=headers,
            expected_status=(201,),
        )

    def list_sessions(self, workspace_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/sessions",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("sessions", [])

    def get_session(self, workspace_id: str, session_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/sessions/{_escape(session_id)}",
            headers=headers,
            expected_status=(200,),
        )

    def submit_message(
        self,
        workspace_id: str,
        session_id: str,
        *,
        content_text: str = "",
        content: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotency_key: str = "",
    ) -> JSON:
        request_headers = dict(headers or {})
        if idempotency_key:
            request_headers["Idempotency-Key"] = idempotency_key

        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/sessions/{_escape(session_id)}/messages",
            json_body=_clean({"content_text": content_text, "content": dict(content or {}) or None}),
            headers=request_headers,
            expected_status=(202,),
        )

    def list_run_events(
        self,
        workspace_id: str,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 100,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Sequence[JSON]:
        query = _clean({"after_sequence": after_sequence if after_sequence > 0 else None, "limit": limit if limit > 0 else None})
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/runs/{_escape(run_id)}/events",
            query=query,
            headers=headers,
            expected_status=(200,),
        )
        return response.get("events", [])

    def watch_run_events(
        self,
        workspace_id: str,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 100,
        poll_interval: float = 2.0,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Generator[JSON, None, None]:
        """Poll a run and yield newly observed events."""

        cursor = after_sequence
        while True:
            events = self.list_run_events(
                workspace_id,
                run_id,
                after_sequence=cursor,
                limit=limit,
                headers=headers,
            )
            for event in events:
                sequence = int(event.get("Sequence") or event.get("sequence") or 0)
                if sequence > cursor:
                    cursor = sequence
                yield event
            time.sleep(poll_interval)

    def cancel_run(self, workspace_id: str, run_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/runs/{_escape(run_id)}/cancel",
            headers=headers,
            expected_status=(200,),
        )

    def decide_approval(
        self,
        workspace_id: str,
        approval_id: str,
        *,
        status: str,
        reason: str = "",
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/approvals/{_escape(approval_id)}/decision",
            json_body=_clean({"status": status, "reason": reason}),
            headers=headers,
            expected_status=(200,),
        )

    def list_previews(self, workspace_id: str, run_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/runs/{_escape(run_id)}/previews",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("previews", [])

    def update_preview_visibility(
        self,
        workspace_id: str,
        run_id: str,
        preview_id: str,
        *,
        visibility: str,
        confirm_public: bool = False,
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "PATCH",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/runs/{_escape(run_id)}/previews/{_escape(preview_id)}",
            json_body={"visibility": visibility, "confirm_public": confirm_public},
            headers=headers,
            expected_status=(200,),
        )

    def revoke_preview(self, workspace_id: str, run_id: str, preview_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/runs/{_escape(run_id)}/previews/{_escape(preview_id)}/revoke",
            headers=headers,
            expected_status=(200,),
        )

    def list_tool_profiles(self, workspace_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/tool-profiles",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("tool_profiles", [])

    def create_tool_profile(
        self,
        workspace_id: str,
        *,
        name: str,
        allowed_tools: Optional[Sequence[Any]] = None,
        denied_tools: Optional[Sequence[Any]] = None,
        mcp_servers: Optional[Sequence[Any]] = None,
        approval_rules: Optional[Sequence[Any]] = None,
        sandbox_policy: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/tool-profiles",
            json_body=_clean(
                {
                    "name": name,
                    "allowed_tools": allowed_tools,
                    "denied_tools": denied_tools,
                    "mcp_servers": mcp_servers,
                    "approval_rules": approval_rules,
                    "sandbox_policy": dict(sandbox_policy or {}) or None,
                }
            ),
            headers=headers,
            expected_status=(201,),
        )

    def get_tool_profile(self, workspace_id: str, profile_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/tool-profiles/{_escape(profile_id)}",
            headers=headers,
            expected_status=(200,),
        )

    def update_tool_profile(self, workspace_id: str, profile_id: str, *, headers: Optional[Mapping[str, str]] = None, **fields: Any) -> JSON:
        return self._request_json(
            "PATCH",
            f"/v1/workspaces/{_escape(workspace_id)}/agent/tool-profiles/{_escape(profile_id)}",
            json_body=_clean(fields),
            headers=headers,
            expected_status=(200,),
        )

    def create_source(
        self,
        workspace_id: str,
        *,
        provider: str,
        name: str,
        sync_mode: str = "",
        schedule: str = "",
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources",
            json_body=_clean({"provider": provider, "name": name, "sync_mode": sync_mode, "schedule": schedule}),
            headers=headers,
            expected_status=(201,),
        )

    def list_sources(self, workspace_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("sources", [])

    def get_source(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}",
            headers=headers,
            expected_status=(200,),
        )

    def update_source(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None, **fields: Any) -> JSON:
        return self._request_json(
            "PATCH",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}",
            json_body=_clean(fields),
            headers=headers,
            expected_status=(200,),
        )

    def delete_source(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> None:
        self._request_json(
            "DELETE",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}",
            headers=headers,
            expected_status=(204,),
        )

    def start_source_oauth(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}/oauth/start",
            headers=headers,
            expected_status=(200,),
        )

    def complete_source_oauth(
        self,
        workspace_id: str,
        source_id: str,
        *,
        code: str,
        state: str,
        redirect_uri: str = "",
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}/oauth/callback",
            json_body=_clean({"code": code, "state": state, "redirect_uri": redirect_uri}),
            headers=headers,
            expected_status=(200,),
        )

    def list_credentials(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}/credentials",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("credentials", [])

    def revoke_credentials(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}/credentials/revoke",
            headers=headers,
            expected_status=(200,),
        )

    def sync_source(self, workspace_id: str, source_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/sources/{_escape(source_id)}/sync",
            headers=headers,
            expected_status=(202,),
        )

    def list_ingest_jobs(self, workspace_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/ingest-jobs",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("ingest_jobs", [])

    def list_documents(self, workspace_id: str, *, headers: Optional[Mapping[str, str]] = None) -> Sequence[JSON]:
        response = self._request_json(
            "GET",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/documents",
            headers=headers,
            expected_status=(200,),
        )
        return response.get("documents", [])

    def delete_document(self, workspace_id: str, document_id: str, *, headers: Optional[Mapping[str, str]] = None) -> None:
        self._request_json(
            "DELETE",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/documents/{_escape(document_id)}",
            headers=headers,
            expected_status=(204,),
        )

    def search_knowledge(
        self,
        workspace_id: str,
        *,
        query: str,
        mode: str = "",
        limit: int = 0,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Sequence[JSON]:
        response = self._request_json(
            "POST",
            f"/v1/workspaces/{_escape(workspace_id)}/knowledge/search",
            json_body=_clean({"query": query, "mode": mode, "limit": limit if limit > 0 else None}),
            headers=headers,
            expected_status=(200,),
        )
        return response.get("results", [])

    def get_opensearch_route(self, organization_id: str, *, headers: Optional[Mapping[str, str]] = None) -> JSON:
        return self._request_json(
            "GET",
            f"/v1/admin/organizations/{_escape(organization_id)}/knowledge/opensearch-route",
            headers=headers,
            expected_status=(200,),
        )

    def upsert_opensearch_route(
        self,
        organization_id: str,
        *,
        cluster_id: str,
        region: str,
        base_url: str,
        username: str = "",
        password: str = "",
        active: Optional[bool] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> JSON:
        return self._request_json(
            "PUT",
            f"/v1/admin/organizations/{_escape(organization_id)}/knowledge/opensearch-route",
            json_body=_clean(
                {
                    "cluster_id": cluster_id,
                    "region": region,
                    "base_url": base_url,
                    "username": username,
                    "password": password,
                    "active": active,
                }
            ),
            headers=headers,
            expected_status=(200,),
        )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        expected_status: Optional[Sequence[int]] = None,
    ) -> Any:
        response = self._request(
            method,
            path,
            query=query,
            json_body=json_body,
            headers=headers,
            expected_status=expected_status,
            raw=False,
        )
        return response

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]],
        json_body: Any,
        headers: Optional[Mapping[str, str]],
        expected_status: Optional[Sequence[int]],
        raw: bool,
    ) -> Any:
        body_bytes = None
        if json_body is not None:
            body_bytes = json.dumps(json_body, separators=(",", ":")).encode("utf-8")

        last_error: Optional[Exception] = None
        for attempt in range(self.retry_max + 1):
            try:
                response = self._send(method, path, query=query, body=body_bytes, headers=headers)
            except urllib.error.HTTPError as exc:
                response = _response_from_http_error(exc)
            except urllib.error.URLError as exc:
                last_error = exc
                if attempt < self.retry_max:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise

            expected = tuple(expected_status or ())
            if expected and response.status_code not in expected:
                error = _api_error_from_response(response)
                last_error = error
                if attempt < self.retry_max and response.status_code in self.retry_statuses:
                    time.sleep(self._retry_delay(attempt, response))
                    continue
                raise error
            if not expected and not (200 <= response.status_code < 300):
                error = _api_error_from_response(response)
                last_error = error
                if attempt < self.retry_max and response.status_code in self.retry_statuses:
                    time.sleep(self._retry_delay(attempt, response))
                    continue
                raise error

            if raw:
                return response
            if not response.body:
                return None
            return json.loads(response.body.decode("utf-8"))

        if last_error is not None:
            raise last_error
        raise RuntimeError("request failed without an error")

    def _send(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]],
        body: Optional[bytes],
        headers: Optional[Mapping[str, str]],
    ) -> RawResponse:
        url = self._url(path, query)
        request_headers = self._headers(headers, has_body=body is not None)
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method.upper())
        with self._opener.open(request, timeout=self.timeout) as response:
            return RawResponse(
                status_code=response.status,
                headers=dict(response.headers.items()),
                body=response.read(),
            )

    def _headers(self, headers: Optional[Mapping[str, str]], *, has_body: bool) -> Dict[str, str]:
        request_headers = {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        if has_body:
            request_headers["Content-Type"] = "application/json"
        if self.api_key:
            request_headers["Authorization"] = f"Bearer {self.api_key}"
        request_headers.update(headers or {})
        return request_headers

    def _url(self, path: str, query: Optional[Mapping[str, Any]]) -> str:
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        return url

    def _retry_delay(self, attempt: int, response: Optional[RawResponse]) -> float:
        if response is not None:
            retry_after = _parse_retry_after(response.headers.get("Retry-After", ""))
            if retry_after > 0:
                return retry_after

        delay = self.retry_wait_min * (2**attempt)
        if self.retry_wait_max > 0:
            return min(delay, self.retry_wait_max)
        return delay


TactasAI = TactasAIClient


def _escape(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _clean(values: Mapping[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in values.items() if value not in ("", None)}


def _response_from_http_error(exc: urllib.error.HTTPError) -> RawResponse:
    return RawResponse(status_code=exc.code, headers=dict(exc.headers.items()), body=exc.read())


def _api_error_from_response(response: RawResponse) -> APIError:
    code = ""
    message = ""
    try:
        payload = json.loads(response.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "")
            message = str(error.get("message") or "")
    if not message:
        message = response.body.decode("utf-8", errors="replace").strip()
    return APIError(response.status_code, code=code, message=message, body=response.body, headers=response.headers)


def _parse_retry_after(value: str) -> float:
    if not value:
        return 0
    try:
        return float(value)
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return 0
