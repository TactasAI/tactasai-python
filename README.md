# tactasai-python

[![Release](https://img.shields.io/github/v/release/TactasAI/tactasai-python?include_prereleases&sort=semver)](https://github.com/TactasAI/tactasai-python/releases)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

The official Python library for the TactasAI API.

## Links

- Website: [tactasai.com](https://tactasai.com/)
- Documentation: [docs.tactasai.com](https://docs.tactasai.com/)

## Installation

```sh
pip install "tactasai @ git+https://github.com/TactasAI/tactasai-python@v0.1.0"
```

Release wheels and source archives are also attached to GitHub Releases. PyPI publishing can be enabled once the TactasAI package owner token is configured.

## Quick Start

```python
import os

from tactasai import TactasAI

client = TactasAI(api_key=os.environ["TACTASAI_API_KEY"])
workspace_id = os.environ["TACTASAI_WORKSPACE_ID"]

session = client.create_session(workspace_id, title="Python SDK session")
response = client.submit_message(
    workspace_id,
    session["ID"],
    content_text="Summarize my workspace knowledge.",
    idempotency_key="message-001",
)

for event in client.watch_run_events(workspace_id, response["run"]["ID"]):
    print(event["Sequence"], event["Type"])
```

## Knowledge Search

```python
from tactasai import SEARCH_MODE_HYBRID

results = client.search_knowledge(
    workspace_id,
    query="latest roadmap",
    mode=SEARCH_MODE_HYBRID,
    limit=5,
)

for result in results:
    print(result["title"], result["score"])
```

## Configuration

The client reads these environment variables by default:

- `TACTASAI_API_KEY`
- `TACTASAI_BASE_URL`, defaulting to `https://api.tactas.ai`

You can also configure the client directly:

```python
client = TactasAI(
    api_key="tas_...",
    base_url="https://api.tactas.ai",
    retry_max=3,
)
```

The SDK retries retryable network failures plus HTTP `429`, `500`, `502`, `503`, and `504` responses with exponential backoff. Use `retry_max=0` to disable retries.

## Supported APIs

- Agent sessions, messages, runs, events, approvals, previews, and tool profiles.
- Knowledge sources, connector credentials, sync jobs, documents, and search.
- Organization OpenSearch route administration.

## Per-Request Headers

```python
session = client.create_session(
    workspace_id,
    title="Production triage",
    headers={"X-Request-ID": "req_123", "Idempotency-Key": "session_123"},
)
```

## Raw Requests

For newly released endpoints not yet wrapped by a typed helper:

```python
raw = client.raw_request("GET", "/v1/new-endpoint")
print(raw.status_code, raw.json())
```

## Error Handling

Non-2xx responses raise `tactasai.APIError`.

```python
from tactasai import APIError

try:
    client.list_sessions(workspace_id)
except APIError as exc:
    print(exc.status_code, exc.code, exc.message, exc.request_id)
```

## License

MIT
