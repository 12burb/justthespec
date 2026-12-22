# JustTheSpec: PDF API docs to OpenAPI

Convert a vendor's PDF API documentation to an OpenAPI (Swagger) spec, and get told when the PDF
changes. Use it [in your browser](https://12burb.github.io/justthespec/), from the command line, or
from an AI assistant over MCP.

Some vendors only ship a 60-page PDF: endpoints are buried in prose and screenshots, the
auth examples are wrong, and new versions arrive without a changelog. People end up
retyping it all into Postman and only notice changes when production breaks.
`justthespec` does the retyping for you and diffs each new PDF against the last one.

- **Runs locally.** No account, no server, nothing uploaded. Your PDFs stay on your machine.
- **No AI and no API key needed.** A rule-based parser plus OCR handles most well-structured
  docs. Extraction, diffs and validation all work offline.
- **AI is optional, with your own model:** OpenAI, Gemini, a local Ollama model, or the model
  of the MCP client you are already using (Claude, Cursor, and others).
- **Cites its sources.** Every operation has `x-source-pages` so you can check it.

Formerly `pdf2openapi`. Version 0.2.0 renamed the package, command, MCP server and environment
variables; see the [changelog](CHANGELOG.md) if you are upgrading from 0.1.0.

## Try it in your browser

https://12burb.github.io/justthespec/ runs the same parser inside your browser (via Pyodide and
pdf.js). Drop a PDF, get the spec, compare it with the previous version, and optionally refine it
with your own OpenAI or Gemini key or a local Ollama (the key stays in the tab). Nothing is
uploaded and nothing is stored: there is no server behind the page. The browser version has no
OCR; for scanned PDFs, URL watching and sandbox probing, install the CLI.

## Install

Requires Python 3.10 or newer. Releases are published on GitHub (not PyPI):

```bash
pip install git+https://github.com/12burb/justthespec   # the latest; add @v0.2.1 for that release
# optional, to read screenshots and scanned pages:
sudo apt install tesseract-ocr   # macOS: brew install tesseract
```

Or run it without installing: `uvx --from git+https://github.com/12burb/justthespec justthespec extract vendor-api.pdf`.
Each [GitHub release](https://github.com/12burb/justthespec/releases) also has the wheel attached
if you prefer to download it.

## Use

```bash
# PDF -> OpenAPI
justthespec extract vendor-api.pdf -o vendor-api.yaml

# What changed between two versions? (PDFs, YAML/JSON specs, or URLs)
justthespec diff vendor-api-v1.pdf vendor-api-v2.pdf

# Is the spec valid? Do the documented GET endpoints actually respond?
justthespec validate vendor-api.yaml --base-url https://sandbox.vendor.com -H "X-Api-Key: $KEY"
```

None of these need AI or a key. When the rule-based result looks thin, `extract` says so:

```text
tip: 2 of 10 endpoints look incomplete (no summary or no request fields): PUT /v1/media/{name},
POST /v1/sendsms. AI refinement can fill these in. Re-run with --ai, or --provider ollama for a
free local model (no key needed).
```

Import the generated spec into Postman, Insomnia or Bruno, or generate a typed client
with any OpenAPI generator.

Example `diff` output:

```markdown
## API changes (2 breaking)

### New endpoints
- `GET /v2/refunds`

### Changed endpoints
- **BREAKING** `POST /v2/orders`: body field 'amount' type integer -> number
- **BREAKING** `POST /v2/orders`: body field 'reference' added (required)
```

## Optional: AI refinement (bring your own model)

The rule-based parser struggles with docs that describe fields in free prose. Add `--ai` and
each endpoint's source pages are sent to a model, which corrects the draft. Only the pages
for that endpoint are sent, and only when you pass `--ai`.

| Provider | Setup | Notes |
| --- | --- | --- |
| OpenAI | `export OPENAI_API_KEY=...` | Any OpenAI-compatible API works via `OPENAI_BASE_URL` |
| Gemini | `export GEMINI_API_KEY=...` | `GOOGLE_API_KEY` also works |
| Ollama | `--provider ollama` | Free and local, no key |
| Your MCP client | nothing | See below |

```bash
justthespec extract vendor-api.pdf --ai                     # uses whichever key is set
justthespec extract vendor-api.pdf --provider ollama --model llama3.1
```

`JUSTTHESPEC_PROVIDER` and `JUSTTHESPEC_MODEL` set defaults; `OLLAMA_HOST` points at a remote
Ollama (default `http://localhost:11434`). `JUSTTHESPEC_TIMEOUT` sets the per-request
timeout in seconds (default 180, or 900 for Ollama). On a CPU-only machine a local model takes
roughly 15-60 seconds per endpoint, so start with a small model such as `qwen2.5:3b`.

## Use from Claude, Cursor or any MCP client

`justthespec mcp` runs an MCP server over stdio. Add it to your client config, for example
Claude Desktop's `claude_desktop_config.json` or Cursor's `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "justthespec": { "command": "justthespec", "args": ["mcp"] }
  }
}
```

Tools:

- `extract_openapi(pdf_path, use_ai, output_path, format)`
- `read_pdf_pages(pdf_path, pages)` returns page-marked text, including OCR of screenshots
- `diff_api_docs(old, new, format)`
- `validate_openapi(spec_path)`

With `use_ai=true` and no API key configured, the server asks the client's own model to do
the refinement through MCP sampling, so no extra key is needed. Clients without sampling
support get the rule-based spec plus `read_pdf_pages`, which lets the assistant check the
spec against the source pages itself.

## Get alerted when the vendor PDF changes

Commit the current spec, then run this on a schedule. Example GitHub Actions workflow:

```yaml
name: vendor-api-watch
on:
  schedule: [{ cron: "0 8 * * *" }]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
      - uses: actions/setup-python@v6
        with:
          python-version: "3.12"
      - run: pip install git+https://github.com/12burb/justthespec
      - run: justthespec diff specs/vendor.yaml https://vendor.example.com/api-docs.pdf --fail-on-change
```

A failing run means the PDF changed. The log shows what changed and which changes break clients.

URLs must resolve to public addresses (each redirect is checked; at most 5 redirects and
100 MB). To diff a document on a private network, set `JUSTTHESPEC_ALLOW_PRIVATE_URLS=1`.

## Limitations

- Endpoints are found by lines like `POST /v1/orders`, or by a method and URL on separate
  lines (`Method: GET` / `Path: /orders`). When a doc labels a URI but never states the
  method, the method is guessed and the operation is marked `x-method-guessed: true`.
  Docs that only describe endpoints in prose need `--ai`.
- Tables are rebuilt from text positions. Unusual layouts may lose columns. Check the
  `warning:` lines and `x-source-pages`.
- OCR quality depends on screenshot resolution.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check .
```

The OCR test is skipped unless `tesseract` is installed.

To preview the browser page locally, build the wheel it loads and serve `web/`:

```bash
pip install build && python -m build --wheel
cp dist/*.whl web/ && echo "{\"wheel\": \"$(basename dist/*.whl)\"}" > web/wheel.json
python -m http.server -d web 8000   # then open http://localhost:8000
```

Pushes to `main` that touch `web/` or `src/` redeploy the page through
`.github/workflows/pages.yml`. Releases are described in [RELEASING.md](RELEASING.md).

## License

MIT. See [LICENSE](LICENSE).
