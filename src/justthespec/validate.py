"""Validate a generated spec and optionally probe a vendor sandbox."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx
from openapi_spec_validator import OpenAPIV30SpecValidator, OpenAPIV31SpecValidator

SAFE_METHODS = ("get", "head")


@dataclass
class ProbeResult:
    endpoint: str
    status: int | None
    verdict: str


def validate_spec(spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). Errors mean the spec is not valid OpenAPI."""
    version = str(spec.get("openapi", ""))
    validator_cls = (
        OpenAPIV31SpecValidator if version.startswith("3.1") else OpenAPIV30SpecValidator
    )
    errors = []
    try:
        for err in validator_cls(spec).iter_errors():
            where = "/".join(str(p) for p in err.absolute_path) or "(root)"
            errors.append(f"{where}: {err.message}")
    except Exception as exc:  # noqa: BLE001 - the validator raises on some malformed documents
        errors.append(f"(root): document is too malformed to check fully ({exc!r})")

    warnings = []
    inferred = []
    for path, method, op in _operations(spec):
        key = f"{method.upper()} {path}"
        if op.get("x-inferred-responses"):
            inferred.append(key)
        if method in ("post", "put", "patch") and "requestBody" not in op:
            warnings.append(f"{key}: no request body documented")
    if len(inferred) > 3:
        warnings.append(
            f"{len(inferred)} endpoints have no status codes in the docs; assumed 200 "
            f"(e.g. {inferred[0]})"
        )
    else:
        warnings += [f"{key}: no status codes in the docs; assumed 200" for key in inferred]
    return errors, warnings


def probe(
    spec: dict[str, Any],
    base_url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 15,
    transport: httpx.BaseTransport | None = None,
) -> list[ProbeResult]:
    """Call read-only endpoints that need no inputs, to check the docs match reality."""
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"base URL must start with http:// or https://, got {base_url!r}")
    try:
        parsed.port  # noqa: B018 - raises on a port that is not a number in range
    except ValueError as exc:
        raise ValueError(f"invalid base URL {base_url!r}: {exc}") from exc
    results = []
    try:
        client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers or {},
            timeout=timeout,
            transport=transport,
        )
    except httpx.InvalidURL as exc:
        raise ValueError(f"invalid base URL {base_url!r}: {exc}") from exc
    with client:
        for path, method, op in _operations(spec):
            if method not in SAFE_METHODS:
                continue
            key = f"{method.upper()} {path}"
            if not _is_relative_path(path):
                results.append(ProbeResult(key, None, "skipped (path is not relative to base URL)"))
                continue
            given = {k for k, _ in parse_qsl(urlparse(path).query)}
            params = op.get("parameters")
            needs_input = "{" in path or any(
                p.get("required")
                for p in (params if isinstance(params, list) else [])
                if isinstance(p, dict)
                and p.get("in") not in ("header", "cookie")
                and not (p.get("in") == "query" and p.get("name") in given)
            )
            if needs_input:
                results.append(ProbeResult(key, None, "skipped (needs path or query values)"))
                continue
            try:
                resp = client.request(method.upper(), path)
            except httpx.HTTPError as exc:
                results.append(ProbeResult(key, None, f"error: {exc}"))
                continue
            results.append(ProbeResult(key, resp.status_code, _verdict(resp.status_code, op)))
    return results


def _operations(spec: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(path, method, operation) for each operation, skipping malformed entries."""
    paths = spec.get("paths")
    for path, item in (paths if isinstance(paths, dict) else {}).items():
        if not isinstance(item, dict):
            continue
        for method, op in item.items():
            if isinstance(op, dict):
                yield str(path), str(method), op


def _is_relative_path(path: str) -> bool:
    return (
        path.startswith("/")
        and not path.startswith("//")
        and "://" not in path
        and "\\" not in path
    )


def _verdict(status: int, op: dict[str, Any]) -> str:
    responses = op.get("responses")
    documented = set(map(str, responses)) if isinstance(responses, dict) else set()
    if 200 <= status < 300:
        return (
            "ok"
            if str(status) in documented or op.get("x-inferred-responses")
            else (f"ok, but {status} is not documented")
        )
    if status in (401, 403):
        return "auth failed (check your headers)"
    if status == 404:
        return "not found: the docs may have the wrong path"
    if status == 405:
        return "method not allowed: the docs may have the wrong method"
    return f"unexpected status {status}"
