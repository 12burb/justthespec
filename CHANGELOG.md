# Changelog

## Unreleased

- Web page: says plainly that it converts PDF API docs to OpenAPI (Swagger), answers the Postman and
  AI agent questions, and carries a link preview, a canonical address and an `llms.txt`.
- The server address is found without a "Base URL" label, from a sentence such as "All requests go
  to https://api.example.com/v3" or from the URL in a curl example.
- An example request no longer wipes out the types and descriptions of the documented fields.
- A chapter title such as "5. Tracking" no longer ends up in the description of the endpoint before
  it, and "GET /orders/{id} returns one order." keeps the section's title as the summary.

## 0.2.1 - 2026-12-21

- Web page: new start page with one "Choose a PDF" button (or drop the file anywhere), and the
  result split into tabs: Spec, Compare, Use it, Improve with AI.
- `validate` and `diff` accept YAML specs with unquoted status codes (`200:`), and report
  malformed specs as errors instead of crashing.
- `validate --base-url` rejects a URL that is not http(s) up front.
- URL fetching also refuses IPv6 addresses that embed a private IPv4 address (NAT64,
  IPv4-compatible).
- Extracted paths never contain unbalanced braces; deeply nested JSON examples are skipped.
- Password-protected PDFs get a clear error.
- AI replies with wrongly typed fields no longer make the spec invalid.
- A response code such as "404 Not Found" is no longer taken for the next endpoint's title, or for a
  description, and a sentence such as "Returns a list of orders" is kept as the description.
- MCP `read_pdf_pages` rejects reversed or huge page ranges.
- `diff` follows `$ref` and `allOf`, and reads parameters set on the path. It used to report "No API
  changes detected" for breaking changes behind any of them. A schema that several endpoints share
  is reported once, and a change it cannot judge (allowed values, limits) is mentioned.
- YAML specs with an unquoted date version or country codes such as `NO` load as text.
- "Improve with AI" now reaches endpoints whose path repeats the server's prefix.
- Default AI models are `gpt-6-luna` (OpenAI) and `gemini-3.8-flash` (Gemini); the earlier ones are
  being retired. Models that refuse a temperature are asked without it.

## 0.2.0 - 2026-11-19

Renamed from `pdf2openapi` to **JustTheSpec**.

- The package, command and MCP server are now `justthespec`
  (`pip install git+https://github.com/12burb/justthespec`).
- Environment variables are now `JUSTTHESPEC_PROVIDER`, `JUSTTHESPEC_MODEL`,
  `JUSTTHESPEC_TIMEOUT` and `JUSTTHESPEC_ALLOW_PRIVATE_URLS`.
- The web page moved to https://12burb.github.io/justthespec/.

## 0.1.0 - 2026-11-10

First release.

### Extract
- Convert vendor PDF API docs to OpenAPI 3.0 with no AI and no API key: rule-based parsing of
  method/path lines, parameter tables, JSON examples and authentication sections.
- OCR of screenshots and scanned pages with Tesseract (optional).
- Every operation cites its source pages in `x-source-pages`.
- Query-RPC APIs (`/entry.cgi?api=X&method=Y`, as in Synology's docs) become one operation per call.
- Endpoints whose method is not stated are guessed and marked `x-method-guessed`.
- Raw `multipart/form-data` examples become a multipart request body with typed fields and a
  binary `file` field.
- A `tip:` line names endpoints that came out incomplete, judged without AI.

### Optional AI refinement
- Bring your own model: OpenAI or any OpenAI-compatible API, Gemini, or local Ollama.
- AI output is merged into the rule-based draft; required parameters are never dropped and
  invalid parameter locations are corrected.
- A bad key or unknown model stops refinement after one call with one clear warning.

### Diff and validate
- `diff` compares PDFs, YAML/JSON specs or URLs and flags breaking changes (removed endpoints,
  new required inputs, type changes, auth and OAuth scope changes, server changes).
  `--fail-on-change` / `--fail-on-breaking` for CI.
- `validate` checks the spec and can probe GET/HEAD endpoints against a sandbox.
- URL fetching refuses private addresses (including via redirects and DNS) unless
  `PDF2OPENAPI_ALLOW_PRIVATE_URLS=1`.

### Browser
- A static page (GitHub Pages) runs the parser in the browser with pdf.js and Pyodide: extract
  and diff without uploading anything, try a sample, and hand the result to Postman/Insomnia/
  Bruno, the CLI or an MCP client. Optional refinement with your own OpenAI/Gemini key or local
  Ollama, called straight from the browser. No OCR there.

### MCP
- `pdf2openapi mcp` runs a stdio MCP server with `extract_openapi`, `read_pdf_pages`,
  `diff_api_docs` and `validate_openapi`. With `use_ai=true` and no key, it uses the client's
  own model through MCP sampling.
