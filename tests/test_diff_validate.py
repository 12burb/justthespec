from __future__ import annotations

import httpx
import pytest
import yaml
from conftest import PdfBuilder

from justthespec.cli import main
from justthespec.diff import diff_specs, load_spec
from justthespec.extract import extract
from justthespec.validate import probe


def test_diff_between_pdf_versions(vendor_pdf, vendor_pdf_v2):
    report = diff_specs(load_spec(str(vendor_pdf)), load_spec(str(vendor_pdf_v2)))
    assert report.added == ["GET /v2/refunds"]
    assert report.removed == []
    details = {c.detail: c.breaking for c in report.changes}
    assert details["body field 'amount' type integer -> number"] is True
    assert details["body field 'reference' added (required)"] is True
    assert len(report.breaking) == 2
    md = report.to_markdown()
    assert "## API changes (2 breaking)" in md
    assert "`GET /v2/refunds`" in md


def test_diff_same_doc_is_empty(vendor_pdf):
    spec = load_spec(str(vendor_pdf))
    assert diff_specs(spec, spec).empty


def test_diff_detects_removed_endpoint_and_renamed_path_param():
    old = {
        "paths": {
            "/a/{id}": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/b": {"get": {"responses": {"200": {"description": "ok"}}}},
        }
    }
    new = {"paths": {"/a/{thing_id}": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    report = diff_specs(old, new)
    assert report.removed == ["GET /b"]
    assert report.changes == []


def test_cli_extract_and_diff_exit_codes(tmp_path, vendor_pdf, vendor_pdf_v2, capsys):
    out = tmp_path / "spec.yaml"
    assert main(["extract", str(vendor_pdf), "-o", str(out), "--no-ocr"]) == 0
    assert "/v2/orders" in yaml.safe_load(out.read_text())["paths"]
    assert main(["validate", str(out)]) == 0
    assert main(["diff", str(out), str(out)]) == 0
    assert main(["diff", str(out), str(vendor_pdf_v2), "--fail-on-breaking"]) == 1
    assert "BREAKING" in capsys.readouterr().out


def test_cli_ai_without_key_fails_cleanly(vendor_pdf, monkeypatch, capsys):
    for var in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "JUSTTHESPEC_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    assert main(["extract", str(vendor_pdf), "--ai"]) == 2
    assert "no AI provider configured" in capsys.readouterr().err


def test_probe_reports_wrong_paths(vendor_pdf_v2):
    spec = extract(vendor_pdf_v2, ocr=False).spec

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Acme-Key"] == "k"
        return httpx.Response(404)

    results = probe(
        spec, "https://sandbox.test", {"X-Acme-Key": "k"}, transport=httpx.MockTransport(handler)
    )
    by_key = {r.endpoint: r for r in results}
    assert by_key["GET /v2/refunds"].status == 404
    assert "wrong path" in by_key["GET /v2/refunds"].verdict
    assert by_key["GET /v2/orders/{order_id}"].status is None


def _op_spec(op, security=None, schemes=None):
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {"/items": {"post": op}},
    }
    if schemes:
        spec["components"] = {"securitySchemes": schemes}
        spec["security"] = security or [{k: []} for k in schemes]
    return spec


def _body(schema_, required=True):
    return {
        "requestBody": {"required": required, "content": {"application/json": {"schema": schema_}}},
        "responses": {"200": {"description": "ok"}},
    }


def _resp(schema_):
    return {
        "responses": {
            "200": {"description": "ok", "content": {"application/json": {"schema": schema_}}}
        }
    }


def test_diff_auth_definition_change_is_breaking():
    old = _op_spec(
        _resp({}), schemes={"apiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-Old-Key"}}
    )
    new = _op_spec(
        _resp({}), schemes={"apiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-New-Key"}}
    )
    report = diff_specs(old, new)
    assert any("X-New-Key" in c.detail and c.breaking for c in report.changes)


def test_diff_response_field_becoming_optional_is_breaking():
    obj = {"type": "object", "properties": {"id": {"type": "string"}}}
    report = diff_specs(_op_spec(_resp({**obj, "required": ["id"]})), _op_spec(_resp(obj)))
    assert [c.detail for c in report.breaking] == ["response field 'id' is now optional"]


def test_diff_array_body_and_body_requiredness():
    old = _op_spec(_body({"type": "array", "items": {"type": "string"}}, required=False))
    new = _op_spec(_body({"type": "array", "items": {"type": "integer"}}, required=True))
    details = {c.detail for c in diff_specs(old, new).breaking}
    assert "request body type array<string> -> array<integer>" in details
    assert "request body is now required" in details


def test_diff_removed_input_is_breaking():
    def spec(params):
        return _op_spec({"parameters": params, "responses": {"200": {"description": "ok"}}})

    old = spec([{"name": "include", "in": "query", "schema": {"type": "string"}}])
    report = diff_specs(old, spec([]))
    assert [c.detail for c in report.breaking] == ["query param 'include' removed"]


def test_server_prefix_not_duplicated(vendor_pdf):
    spec = extract(vendor_pdf, ocr=False).spec
    assert spec["servers"] == [{"url": "https://api.acme.test"}]
    assert all(p.startswith("/v2/") for p in spec["paths"])


def test_probe_skips_network_path_urls():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200)

    spec = {
        "paths": {
            "//attacker.example/collect": {"get": {"responses": {}}},
            "/ok": {"get": {"responses": {"200": {"description": "ok"}}}},
        }
    }
    results = probe(spec, "https://sandbox.test", transport=httpx.MockTransport(handler))
    assert calls == ["https://sandbox.test/ok"]
    assert results[0].verdict.startswith("skipped")


def test_load_spec_refuses_private_urls(monkeypatch):
    import pytest

    monkeypatch.delenv("JUSTTHESPEC_ALLOW_PRIVATE_URLS", raising=False)
    with pytest.raises(ValueError, match="non-public"):
        load_spec("http://127.0.0.1:9/spec.yaml")


def test_load_spec_url_follows_redirect_and_cleans_up(vendor_pdf, tmp_path, monkeypatch):
    import tempfile

    tmpdir = tmp_path / "downloads"
    tmpdir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmpdir))
    pdf_bytes = vendor_pdf.read_bytes()

    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "/docs.pdf"})
        return httpx.Response(200, content=pdf_bytes)

    spec = load_spec("https://vendor.test/old", ocr=False, transport=httpx.MockTransport(handler))
    assert "/v2/orders" in spec["paths"]
    assert list(tmpdir.iterdir()) == []


def test_diff_oauth_scope_change_is_breaking():
    old = {"security": [{"oauth": ["read"]}], "paths": {}}
    new = {"security": [{"oauth": ["write"]}], "paths": {}}
    report = diff_specs(old, new)
    assert any("oauth[read]" in c.detail and c.breaking for c in report.changes)


def test_fetch_pins_checked_ip(monkeypatch):
    import socket

    from justthespec.diff import _request_target

    monkeypatch.delenv("JUSTTHESPEC_ALLOW_PRIVATE_URLS", raising=False)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 443))]
    )
    url, headers, ext = _request_target("https://u:p@docs.vendor.com:8443/a.pdf", pin=True)
    assert url == "https://93.184.216.34:8443/a.pdf"
    assert headers == {"Host": "docs.vendor.com:8443"}
    assert ext == {"sni_hostname": "docs.vendor.com"}


def test_fetch_credentials_not_sent_to_redirect_target():
    from justthespec.diff import fetch_url

    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "docs.vendor.test":
            return httpx.Response(302, headers={"location": "https://cdn.other.test/a.pdf"})
        return httpx.Response(200, content=b"ok")

    body = fetch_url("https://me:pw@docs.vendor.test/a.pdf", transport=httpx.MockTransport(handler))
    assert body == b"ok"
    assert seen[0][0] == "docs.vendor.test" and seen[0][1].startswith("Basic ")
    assert seen[1] == ("cdn.other.test", None)


def test_cli_extract_tip_only_without_ai(tmp_path, capsys):
    b = PdfBuilder().new_page()
    b.line("POST /v1/things")
    pdf_path = b.save(tmp_path / "thin.pdf")
    assert main(["extract", str(pdf_path), "-o", str(tmp_path / "t.yaml"), "--no-ocr"]) == 0
    err = capsys.readouterr().err
    assert "tip: 1 of 1 endpoints look incomplete" in err and "--provider ollama" in err


def test_inferred_response_warnings_are_collapsed():
    from justthespec.validate import validate_spec

    op = {"responses": {"200": {"description": "ok"}}, "x-inferred-responses": True}
    spec = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": {}}
    spec["paths"] = {f"/p{i}": {"get": dict(op)} for i in range(5)}
    assert validate_spec(spec)[1] == [
        "5 endpoints have no status codes in the docs; assumed 200 (e.g. GET /p0)"
    ]
    spec["paths"] = {"/p0": {"get": dict(op)}}
    assert validate_spec(spec)[1] == ["GET /p0: no status codes in the docs; assumed 200"]


def test_cli_reports_unreadable_inputs(tmp_path, capsys):
    fake_pdf = tmp_path / "page.pdf"
    fake_pdf.write_bytes(b"%PDF-1.7\ngarbage")
    assert main(["extract", str(fake_pdf), "--no-ocr"]) == 2
    assert "cannot read" in capsys.readouterr().err
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [1,\n")
    assert main(["validate", str(bad)]) == 2
    assert "not valid YAML" in capsys.readouterr().err
    garbage = tmp_path / "x.bin"
    garbage.write_bytes(b"\xcd\xff\x00")
    assert main(["validate", str(garbage)]) == 2
    assert "neither a PDF nor" in capsys.readouterr().err
    assert main(["validate", str(tmp_path)]) == 2
    assert "error:" in capsys.readouterr().err
    assert main(["extract", str(tmp_path / "missing.pdf")]) == 2
    assert "missing.pdf" in capsys.readouterr().err


def test_fetch_errors_name_the_original_url():
    from justthespec.diff import fetch_url

    def refused(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(ValueError, match="could not fetch https://vendor.test/a.yaml"):
        fetch_url("https://vendor.test/a.yaml", transport=httpx.MockTransport(refused))
    with pytest.raises(ValueError, match="https://vendor.test/a.yaml returned HTTP 404"):
        fetch_url(
            "https://vendor.test/a.yaml",
            transport=httpx.MockTransport(lambda r: httpx.Response(404)),
        )


def test_probe_calls_rpc_paths_whose_query_is_in_the_path():
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/entry.cgi?api=SYNO.Info&method=query": {
                "get": {
                    "parameters": [
                        {"name": "api", "in": "query", "required": True, "schema": {}},
                        {"name": "method", "in": "query", "required": True, "schema": {}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200)

    results = probe(spec, "https://nas.test/webapi", transport=httpx.MockTransport(handler))
    assert seen == ["https://nas.test/webapi/entry.cgi?api=SYNO.Info&method=query"]
    assert results[0].verdict == "ok"


MALFORMED_SPECS = {
    "null path item": {"/a": None},
    "list path item": {"/a": [1, 2]},
    "string parameter": {"/a": {"get": {"parameters": ["x"], "responses": {}}}},
    "string response": {"/a": {"get": {"responses": {"200": "x"}}}},
    "list properties": {
        "/a": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {"type": "object", "properties": [1], "required": "x"}
                        }
                    }
                },
                "responses": {"200": {"description": "x"}},
            }
        }
    },
}


@pytest.mark.parametrize("paths", MALFORMED_SPECS.values(), ids=MALFORMED_SPECS)
def test_malformed_specs_are_reported_not_crashed_on(paths):
    from justthespec.validate import validate_spec

    spec = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths}
    spec["servers"] = ["not an object"]
    errors, _ = validate_spec(spec)
    assert errors
    empty = {"openapi": "3.0.3", "paths": {}}
    diff_specs(spec, spec)
    diff_specs(empty, spec)
    probe(spec, "https://api.test", transport=httpx.MockTransport(lambda r: httpx.Response(200)))


def test_yaml_spec_with_unquoted_status_codes(tmp_path, capsys):
    spec = tmp_path / "api.yaml"
    spec.write_text(
        "openapi: 3.0.3\n"
        "info: {title: t, version: '1'}\n"
        "paths:\n"
        "  /a:\n"
        "    get:\n"
        "      responses:\n"
        "        200: {description: ok}\n"
        "        default: {description: error}\n"
    )
    assert set(load_spec(str(spec))["paths"]["/a"]["get"]["responses"]) == {"200", "default"}
    assert main(["validate", str(spec)]) == 0
    assert "Spec is valid OpenAPI." in capsys.readouterr().out
    assert main(["diff", str(spec), str(spec)]) == 0
    mixed = {"paths": {"/a": {"get": {"responses": {200: {}, "default": {}}}}}}
    assert diff_specs(mixed, mixed).empty


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "169.254.169.254",
        "::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",
        "::127.0.0.1",
        "2002:a00:1::",
        "fd00::1",
    ],
)
def test_private_addresses_are_refused(monkeypatch, address):
    import socket

    from justthespec.diff import _check_public_url

    monkeypatch.delenv("JUSTTHESPEC_ALLOW_PRIVATE_URLS", raising=False)
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(family, 1, 6, "", (address, 80))])
    with pytest.raises(ValueError, match="non-public"):
        _check_public_url("http://docs.vendor.test/a.pdf")


def test_fetch_refuses_redirect_to_private_address(monkeypatch):
    import socket

    from justthespec.diff import fetch_url

    monkeypatch.delenv("JUSTTHESPEC_ALLOW_PRIVATE_URLS", raising=False)
    addresses = {"docs.vendor.test": "93.184.216.34", "metadata.internal": "169.254.169.254"}
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", (addresses[host], 80))]
    )
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://metadata.internal/latest"})

    # Inject the mock below fetch_url so its address checks and pinning stay on.
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: real_client(**{**kw, "transport": httpx.MockTransport(handler)}),
    )
    with pytest.raises(ValueError, match="non-public address 169.254.169.254"):
        fetch_url("http://docs.vendor.test/a.pdf")
    assert seen == ["http://93.184.216.34/a.pdf"]


def test_cli_validate_rejects_bad_base_url(tmp_path, capsys):
    spec = tmp_path / "api.yaml"
    spec.write_text(
        "openapi: 3.0.3\ninfo: {title: t, version: '1'}\n"
        "paths:\n  /a:\n    get:\n      responses:\n        '200': {description: ok}\n"
    )
    for url in ("notaurl", "ftp://host", "http://[::1", "http://host:99999"):
        assert main(["validate", str(spec), "--base-url", url]) == 2
        assert "error:" in capsys.readouterr().err


def test_deeply_nested_spec_file_is_reported(tmp_path, capsys):
    deep = tmp_path / "deep.yaml"
    deep.write_text("paths: " + "[" * 5000 + "]" * 5000)
    assert main(["validate", str(deep)]) == 2
    assert "not valid YAML" in capsys.readouterr().err


def _component_spec(schemas, body=None, returns=None, path_params=None):
    op = {"responses": {"200": {"description": "ok"}}}
    if body:
        op["requestBody"] = {"content": {"application/json": {"schema": body}}}
    if returns:
        op["responses"]["200"]["content"] = {"application/json": {"schema": returns}}
    item = {"post": op}
    if path_params:
        item["parameters"] = path_params
    return {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {"/orders": item},
        "components": {"schemas": schemas},
    }


def _object(required=(), **props):
    out = {"type": "object", "properties": {k: {"type": v} for k, v in props.items()}}
    return {**out, "required": list(required)} if required else out


ORDER = {"$ref": "#/components/schemas/Order"}


def test_diff_follows_refs_and_reports_a_shared_schema_once():
    old = _component_spec({"Order": _object(["id"], id="string", note="string")}, returns=ORDER)
    new = _component_spec({"Order": _object(["id"], id="integer")}, returns=ORDER)
    new["paths"]["/other"] = old["paths"]["/other"] = {"get": old["paths"]["/orders"]["post"]}
    report = diff_specs(old, new)
    assert [(c.endpoint, c.detail, c.breaking) for c in report.changes] == [
        ("schema Order", "field 'id' type string -> integer", True),
        ("schema Order", "field 'note' removed", True),
    ]


def test_diff_schema_requiredness_depends_on_where_it_is_used():
    loose, strict = _object(id="string"), _object(["id"], id="string")

    def breaking(old, new, **use):
        report = diff_specs(_component_spec({"Order": old}, **use), _component_spec(new, **use))
        return [c.detail for c in report.breaking]

    assert breaking(loose, {"Order": strict}, body=ORDER) == ["field 'id' is now required"]
    assert breaking(loose, {"Order": strict}, returns=ORDER) == []
    assert breaking(strict, {"Order": loose}, body=ORDER) == []
    assert breaking(strict, {"Order": loose}, returns=ORDER) == ["field 'id' is now optional"]


def test_diff_reads_all_of_and_shared_path_parameters():
    def spec(kind, **params):
        whole = {"allOf": [{"$ref": "#/components/schemas/Base"}, _object(total="number")]}
        base = _object(id=kind)
        query = [{"name": "page", "in": "query", "schema": {"type": "string"}, **params}]
        out = _component_spec({"Order": whole, "Base": base}, returns=ORDER, path_params=query)
        return out

    report = diff_specs(spec("string"), spec("integer", required=True))
    details = {(c.endpoint, c.detail) for c in report.breaking}
    assert ("POST /orders", "query param 'page' is now required") in details
    assert ("schema Order", "field 'id' type string -> integer") in details


def test_diff_schema_written_out_equals_the_same_schema_named():
    order = _object(["id"], id="string")
    named = _component_spec({"Order": order}, body=ORDER, returns=ORDER)
    written = _component_spec({"Other": _object(x="string")}, body=order, returns=order)
    assert diff_specs(named, written).empty
    assert diff_specs(written, named).empty
    changed = _component_spec({}, body=order, returns=_object(["id"], id="integer"))
    assert [c.detail for c in diff_specs(named, changed).breaking] == [
        "response field 'id' type string -> integer"
    ]


def test_diff_mentions_a_change_it_cannot_judge_and_ignores_descriptions():
    def spec(**extra):
        status = {"type": "object", "properties": {"status": {"type": "string", **extra}}}
        return _component_spec({"Order": status}, returns=ORDER)

    assert diff_specs(spec(description="a"), spec(description="b")).empty
    (change,) = diff_specs(spec(enum=["a", "b"]), spec(enum=["a"])).changes
    assert not change.breaking and "allowed values" in change.detail


def test_diff_survives_recursive_and_dangling_refs():
    node = {"type": "object", "properties": {"child": {"$ref": "#/components/schemas/Order"}}}
    loop = {"$ref": "#/components/schemas/Order"}
    for schemas in ({"Order": node}, {"Order": loop}, {}):
        spec = _component_spec(schemas, body=ORDER, returns=ORDER)
        assert diff_specs(spec, spec).empty
        diff_specs(spec, _component_spec({}, body=_object(id="string")))


def test_yaml_dates_and_country_codes_stay_text(tmp_path):
    spec = tmp_path / "api.yaml"
    spec.write_text(
        "openapi: 3.0.3\n"
        "info: {title: t, version: 2026-12-01}\n"
        "paths:\n"
        "  /a:\n"
        "    get:\n"
        "      deprecated: true\n"
        "      parameters:\n"
        "        - {name: country, in: query, schema: {type: string, enum: [NO, SE]}}\n"
        "      responses:\n"
        "        200: {description: ok}\n"
    )
    loaded = load_spec(str(spec))
    get = loaded["paths"]["/a"]["get"]
    assert loaded["info"]["version"] == "2026-12-01"
    assert get["parameters"][0]["schema"]["enum"] == ["NO", "SE"]
    assert get["deprecated"] is True
    assert main(["validate", str(spec)]) == 0
