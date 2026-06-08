# Contributing

Thanks for helping improve `tactasai-python`.

## Development

```sh
python -m unittest discover -s tests
```

Keep the SDK dependency-light and prefer typed helpers for stable TactasAI v1 endpoints. Use `raw_request` for experimental endpoints until the public contract is ready.

## Pull Requests

- Add tests for new client behavior.
- Update `README.md` when adding user-facing APIs.
- Keep method signatures backwards-compatible whenever possible.
