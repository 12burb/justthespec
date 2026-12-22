from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from conftest import PdfBuilder

from justthespec import llm
from justthespec.extract import extract


class FakeProvider:
    name = "fake"

    def __init__(self, reply: str):
        self.reply = reply
        self.prompts: list[str] = []

    async def complete(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


def test_enrich_merges_and_keeps_citations(vendor_pdf):
    result = extract(vendor_pdf, ocr=False)
    reply = (
        "```json\n"
        + json.dumps(
            {
                "summary": "Better summary",
                "parameters": [
                    {"name": "Idempotency-Key", "in": "header", "schema": {"type": "string"}},
                    {"name": "bad"},
                ],
                "responses": {"201": {"description": "Created"}},
            }
        )
        + "\n```"
    )
    provider = FakeProvider(reply)
    asyncio.run(llm.enrich(result, provider))

    get = result.spec["paths"]["/v2/orders/{order_id}"]["get"]
    assert get["summary"] == "Better summary"
    assert get["x-source-pages"] == [3]
    assert get["x-refined-by"] == "fake"
    names = {(p["in"], p["name"]) for p in get["parameters"]}
    assert names == {("header", "Idempotency-Key"), ("path", "order_id")}
    assert any("Retrieve an order" in p or "order_id" in p for p in provider.prompts)


def test_enrich_reaches_endpoints_whose_server_prefix_was_stripped(tmp_path):
    b = PdfBuilder().new_page()
    b.line("Base URL: https://api.acme.test/v2")
    for name, path in (("orders", "/v2/orders"), ("refunds", "/refunds")):
        b.new_page()
        b.line(f"List {name}", 14)
        b.line(f"GET {path}")
        b.line(f"Returns the {name} of the account.")
    result = extract(b.save(tmp_path / "prefix.pdf"), ocr=False)
    assert set(result.spec["paths"]) == {"/orders", "/refunds"}
    provider = FakeProvider('{"summary": "Better"}')
    asyncio.run(llm.enrich(result, provider))
    assert len(provider.prompts) == 2
    assert any("Returns the orders of the account" in p for p in provider.prompts)


def test_enrich_failure_keeps_rule_based(vendor_pdf):
    result = extract(vendor_pdf, ocr=False)
    before = result.spec["paths"]["/v2/orders"]["post"]["summary"]
    asyncio.run(llm.enrich(result, FakeProvider("not json")))
    assert result.spec["paths"]["/v2/orders"]["post"]["summary"] == before
    assert any("AI refinement failed" in w for w in result.warnings)


def test_resolve_provider_from_env():
    assert llm.configured_provider_name({}) is None
    assert llm.resolve_provider(env={"OPENAI_API_KEY": "x"}).name == "openai"
    assert llm.resolve_provider(env={"GEMINI_API_KEY": "x"}).name == "gemini"
    p = llm.resolve_provider("ollama", env={})
    assert (p.name, p.model) == ("ollama", "llama3.1")
    with pytest.raises(llm.ProviderError):
        llm.resolve_provider(env={})
    with pytest.raises(llm.ProviderError):
        llm.resolve_provider("gemini", env={})


def _capture(response_body: dict):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=response_body)

    return seen, httpx.MockTransport(handler)


def test_openai_request_shape():
    seen, transport = _capture({"choices": [{"message": {"content": "{}"}}]})
    p = llm.resolve_provider(env={"OPENAI_API_KEY": "sk-test"}, transport=transport)
    assert asyncio.run(p.complete("sys", "hi")) == "{}"
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["headers"]["authorization"] == "Bearer sk-test"
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["model"] == llm.DEFAULT_MODELS["openai"]
    assert "temperature" not in seen["body"]


def test_openai_model_that_refuses_temperature_is_asked_without_it():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if "temperature" in bodies[-1]:
            error = {"message": "Unsupported value: 'temperature' does not support 0"}
            return httpx.Response(400, json={"error": error})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    env = {"OPENAI_API_KEY": "sk-test", "JUSTTHESPEC_MODEL": "some-reasoning-model"}
    p = llm.resolve_provider(env=env, transport=httpx.MockTransport(handler))
    assert asyncio.run(p.complete("sys", "one")) == "{}"
    assert asyncio.run(p.complete("sys", "two")) == "{}"
    assert ["temperature" in b for b in bodies] == [True, False, False]


def test_gemini_request_shape():
    seen, transport = _capture({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})
    env = {"GEMINI_API_KEY": "g-test", "JUSTTHESPEC_MODEL": "gemini-x"}
    p = llm.resolve_provider(env=env, transport=transport)
    assert asyncio.run(p.complete("sys", "hi")) == "{}"
    assert seen["url"].endswith("/models/gemini-x:generateContent")
    assert seen["headers"]["x-goog-api-key"] == "g-test"
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"


def test_provider_http_error_is_reported():
    transport = httpx.MockTransport(lambda r: httpx.Response(401, text="bad key"))
    p = llm.resolve_provider(env={"OPENAI_API_KEY": "x"}, transport=transport)
    with pytest.raises(llm.ProviderError, match="HTTP 401"):
        asyncio.run(p.complete("s", "p"))


def test_fatal_provider_error_stops_with_one_warning(vendor_pdf):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        body = {"error": {"message": "Incorrect API key provided", "code": "invalid_api_key"}}
        return httpx.Response(401, json=body)

    result = extract(vendor_pdf, ocr=False)
    p = llm.resolve_provider(env={"OPENAI_API_KEY": "x"}, transport=httpx.MockTransport(handler))
    asyncio.run(llm.enrich(result, p, concurrency=1))
    assert len(calls) == 1
    ai = [w for w in result.warnings if "AI refinement" in w]
    assert ai == [
        "AI refinement stopped: openai returned HTTP 401: Incorrect API key provided. "
        "Kept rule-based results."
    ]


def test_repeated_failures_are_collapsed(vendor_pdf):
    result = extract(vendor_pdf, ocr=False)
    asyncio.run(llm.enrich(result, FakeProvider("not json")))
    ai = [w for w in result.warnings if "AI refinement failed" in w]
    assert len(ai) == 1 and ai[0].startswith(f"{len(result.sections)} endpoints")


def test_enrich_keeps_required_rule_params_and_moves_get_body_to_query(vendor_pdf):
    result = extract(vendor_pdf, ocr=False)
    get = result.spec["paths"]["/v2/orders/{order_id}"]["get"]
    get.setdefault("parameters", []).append(
        {"name": "api", "in": "query", "required": True, "schema": {"enum": ["X"]}}
    )
    reply = json.dumps(
        {
            "parameters": [{"name": "expand", "in": "query"}],
            "requestBody": {
                "content": {
                    "application/json": {
                        "schema": {
                            "type": "object",
                            "properties": {"fields": {"type": "string"}},
                            "required": ["fields"],
                        }
                    }
                }
            },
        }
    )
    asyncio.run(llm.enrich(result, FakeProvider(reply)))
    assert "requestBody" not in get
    params = {p["name"]: p for p in get["parameters"]}
    assert set(params) == {"expand", "fields", "api", "order_id"}
    assert params["fields"]["in"] == "query" and params["fields"]["required"]
    post = result.spec["paths"]["/v2/orders"]["post"]
    assert post["requestBody"]["content"]["application/json"]["schema"]["required"] == ["fields"]


def test_empty_ai_body_is_dropped():
    body = {"content": {"application/x-www-form-urlencoded": {"schema": {"properties": {}}}}}
    assert "requestBody" not in llm._clean_operation({"requestBody": body}, "post")


def test_timeout_and_ollama_context():
    seen, transport = _capture({"message": {"content": "{}"}})
    p = llm.resolve_provider("ollama", env={}, transport=transport)
    assert p.timeout == 900
    asyncio.run(p.complete("s", "p"))
    assert seen["body"]["options"]["num_ctx"] >= 16384
    env = {"OPENAI_API_KEY": "x", "JUSTTHESPEC_TIMEOUT": "42"}
    assert llm.resolve_provider(env=env).timeout == 42
    with pytest.raises(llm.ProviderError):
        llm.resolve_provider(env={**env, "JUSTTHESPEC_TIMEOUT": "soon"})


def test_stray_ai_path_params_become_body_fields(vendor_pdf):
    result = extract(vendor_pdf, ocr=False)
    reply = json.dumps(
        {
            "parameters": [
                {"name": "channel", "in": "path", "schema": {"type": "string", "enum": ["web"]}},
                {"name": "order_id", "in": "path"},
            ]
        }
    )
    asyncio.run(llm.enrich(result, FakeProvider(reply)))
    post = result.spec["paths"]["/v2/orders"]["post"]
    assert all(p["in"] != "path" for p in post.get("parameters", []))
    props = post["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert props["channel"] == {"type": "string", "enum": ["web"]}
    get = result.spec["paths"]["/v2/orders/{order_id}"]["get"]
    assert {(p["in"], p["name"]) for p in get["parameters"]} == {
        ("query", "channel"),
        ("path", "order_id"),
    }
    from justthespec.validate import validate_spec

    assert validate_spec(result.spec)[0] == []


def test_clean_operation_drops_invalid_status_codes():
    cleaned = llm._clean_operation(
        {"responses": {"200 OK": {"description": "x"}, "201": {}, "4XX": {}, "default": {}}}
    )
    assert set(cleaned["responses"]) == {"201", "4XX", "default"}


def test_clean_operation_repairs_wrongly_typed_fields():
    from justthespec.validate import validate_spec

    cleaned = llm._clean_operation(
        {
            "parameters": [
                {"name": "limit", "in": "query", "schema": "integer", "required": "yes"},
                {"name": "id", "in": "path", "schema": None},
            ],
            "responses": {"200": {"description": None, "content": "application/json"}},
        },
        "get",
    )
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {"/things/{id}": {"get": cleaned}},
    }
    assert validate_spec(spec)[0] == []
