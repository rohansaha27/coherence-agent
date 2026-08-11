# Coherence Checker

A tool for reviewing a folder of application documents (originally built for
immigration application packages) and flagging internal discrepancies:
mismatched dates, addresses, amounts, or claims that don't add up across
documents.

It works in two passes:

1. **Extraction** — each document is read and the model pulls out structured
   facts (names, dates, addresses, amounts, claims) as JSON.
2. **Cross-check** — the structured facts from every document are compared
   together and the model flags anything inconsistent or implausible.

Output is a markdown report with an overall coherence rating, a list of
flagged issues, and an appendix of the raw extracted facts per document.

Works with any OpenAI-compatible chat completions API — a local model
server (LM Studio, Ollama) or a hosted API (Groq, OpenAI, etc.).

## ⚠️ Before you use this on real documents

This tool sends the contents of your documents to whatever LLM endpoint
you point it at. If you're testing with real personal or sensitive
documents, use a local model (nothing leaves your machine) rather than a
hosted API, unless you've deliberately decided that provider's handling
of your data is acceptable.

**Never commit real documents to this repo.** The `documents/` folder is
git-ignored by default for exactly this reason. Generated reports under
`reports/` are also ignored, since they contain extracted facts from
whatever you fed the tool.

## Setup

### 1. Get a model endpoint running

**Option A — local (private, free, slower):**
Install [LM Studio](https://lmstudio.ai), download a model
(Qwen2.5-7B-Instruct is a good starting point), load it, and start the
Local Server (default `http://localhost:1234/v1`). Ollama works too if
you'd rather use that.

**Option B — hosted API (faster/stronger, data leaves your machine):**
Get an API key from a provider with an OpenAI-compatible endpoint, e.g.
[Groq](https://console.groq.com) (has a free tier).

### 2. Install dependencies

Create a project virtual environment and install Python packages into it:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On macOS, also install OCR dependencies for scanned documents (these are
system packages, not Python packages — install them outside the venv):

```bash
brew install tesseract poppler
```

### 3. Configure the endpoint

For a local server, defaults usually work as-is. For anything else, set
environment variables before running:

```bash
export LM_STUDIO_URL="http://localhost:1234/v1/chat/completions"   # or your hosted API's endpoint
export LM_STUDIO_MODEL="qwen2.5-7b-instruct"                        # whatever model you loaded/chose
export API_KEY=""                                                    # only needed for hosted APIs
```

### 4. Add your documents

Drop the files you want reviewed into the `documents/` folder (or point
the script at any other folder path). Supported types: PDF, DOCX, TXT,
and common image formats (scanned pages get OCR'd automatically).

### 5. Run it

With the venv activated (`source .venv/bin/activate`):

```bash
python coherence_check.py documents
```

Or point it at any folder:

```bash
python coherence_check.py /path/to/your/folder
```

The report is written to `reports/<folder-name>.md` (for example,
`documents/` → `reports/documents.md`).

## Notes

- Local models (especially smaller ones like 7B) will be less accurate
  than hosted frontier models at catching subtle discrepancies. Treat
  local runs as a way to validate the pipeline, not as a final review.
- Long documents get truncated to keep prompts fast on smaller models.
  Adjust the truncation limit in `extract_facts()` in `coherence_check.py`
  if you need more.
- If a document fails to parse cleanly, it'll show up tagged
  `"parse_error": true` in the report's appendix rather than crashing
  the run.

## License

Add a license of your choosing before making this repo public.
