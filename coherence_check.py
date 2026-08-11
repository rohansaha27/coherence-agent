#!/usr/bin/env python3
"""
Local coherence checker for IRCC application folders.

Runs against a local LM Studio server (OpenAI-compatible API).

Pipeline:
  1. Walk the folder, extract raw text from every supported file
     (PDF text layer, OCR fallback for scanned PDFs/images, docx, txt).
  2. Extraction pass: ask the model to pull structured facts out of
     each document into JSON.
  3. Cross-check pass: feed all the structured JSON together and ask
     the model to flag discrepancies and implausible claims.
  4. Write a markdown report under reports/<folder-name>.md.

Usage:
  python3 coherence_check.py /path/to/application_folder

Requires LM Studio running its local server (default: http://localhost:1234)
with a model loaded. Set LM_STUDIO_MODEL to whatever name LM Studio shows
in its server tab if it isn't picked up automatically.
"""

import os
import sys
import json
import glob
import argparse
import requests
from datetime import datetime

# ---- Config ----

LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://localhost:1234/v1/chat/completions")
# LM Studio will usually accept any model string when only one model is loaded,
# but you can override this if it complains.
LM_STUDIO_MODEL = os.environ.get("LM_STUDIO_MODEL", "local-model")
# Only needed if pointing this at a hosted API (Groq, OpenAI, etc.) instead of
# a local server. Leave unset for local use, no auth header will be sent.
API_KEY = os.environ.get("API_KEY", "")

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


# ---- Text extraction ----

def extract_text_from_pdf(path):
    """Try the PDF text layer first; fall back to OCR if it's empty (scanned doc)."""
    import fitz  # pymupdf

    text_parts = []
    doc = fitz.open(path)
    for page in doc:
        text_parts.append(page.get_text())
    text = "\n".join(text_parts).strip()

    if len(text) > 50:  # looks like a real text layer
        return text

    # Fall back to OCR on rasterized pages
    return ocr_pdf(path)


def ocr_pdf(path):
    from pdf2image import convert_from_path
    import pytesseract

    pages = convert_from_path(path, dpi=200)
    text_parts = []
    for i, page_img in enumerate(pages):
        text_parts.append(pytesseract.image_to_string(page_img))
    return "\n".join(text_parts).strip()


def extract_text_from_docx(path):
    import docx

    doc = docx.Document(path)
    paragraphs = [p.text for p in doc.paragraphs]
    # also grab table content, application forms often use tables
    for table in doc.tables:
        for row in table.rows:
            paragraphs.append(" | ".join(cell.text for cell in row.cells))
    return "\n".join(paragraphs).strip()


def extract_text_from_image(path):
    import pytesseract
    from PIL import Image

    return pytesseract.image_to_string(Image.open(path)).strip()


def extract_text_from_txt(path):
    with open(path, "r", errors="ignore") as f:
        return f.read().strip()


def extract_text(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            return extract_text_from_pdf(path)
        elif ext == ".docx":
            return extract_text_from_docx(path)
        elif ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            return extract_text_from_image(path)
        elif ext == ".txt":
            return extract_text_from_txt(path)
    except Exception as e:
        return f"[EXTRACTION ERROR: {e}]"
    return ""


# ---- Local LLM calls ----

def call_local_llm(system_prompt, user_prompt, max_tokens=2000, temperature=0.1):
    payload = {
        "model": LM_STUDIO_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
    resp = requests.post(LM_STUDIO_URL, json=payload, headers=headers, timeout=300)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def strip_json_fences(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    return text.strip()


EXTRACTION_SYSTEM_PROMPT = """You are reviewing a single document from an immigration application file.
Extract the key facts as JSON only. No preamble, no markdown fences, no commentary.

Return an object with these fields (omit a field if it genuinely does not appear in the document):
{
  "document_type": "short label, e.g. 'offer letter', 'bank statement', 'LOE', 'pay stub'",
  "names_mentioned": ["..."],
  "dates_mentioned": [{"label": "...", "value": "..."}],
  "addresses_mentioned": [{"label": "...", "value": "..."}],
  "amounts_mentioned": [{"label": "...", "value": "..."}],
  "employers_or_institutions": ["..."],
  "key_claims": ["short factual claims the document makes, e.g. 'applicant employed full-time since March 2023'"]
}
Be precise. Do not infer or guess values that aren't actually stated in the text."""


def extract_facts(filename, text):
    truncated = text[:12000]  # keep prompts small for a 7B/14B model on limited memory
    user_prompt = f"Filename: {filename}\n\nDocument text:\n{truncated}"
    raw = call_local_llm(EXTRACTION_SYSTEM_PROMPT, user_prompt, max_tokens=1200)
    raw = strip_json_fences(raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"document_type": "unknown", "parse_error": True, "raw_model_output": raw}


CROSSCHECK_SYSTEM_PROMPT = """You are a coherence reviewer for a Canadian immigration application (IRCC) package.
You will be given structured JSON extractions from every document in the application folder.

Check for:
- Factual discrepancies across documents (names, dates, addresses, amounts, employers that don't match)
- Timeline inconsistencies (overlapping employment, gaps that contradict claims, dates that don't make sense in sequence)
- Practical implausibility (a claim that doesn't fit real-world circumstances given other stated facts, e.g. a stated medical condition alongside a claimed activity level that doesn't fit it)
- Missing information that other documents imply should be present

Respond in plain markdown (not JSON) with this structure:

## Overall Coherence Rating
One of: Coherent / Minor Issues / Significant Issues / Needs Review
Then a 1-2 sentence justification.

## Flagged Issues
For each issue: severity (High/Medium/Low), a short title, which documents are involved, and a plain-language explanation of the discrepancy.
If there are no issues, say so explicitly.

## Notes
Anything else worth a human reviewer's attention that isn't a hard discrepancy."""


def cross_check(extractions):
    user_prompt = json.dumps(extractions, indent=2)[:20000]
    return call_local_llm(CROSSCHECK_SYSTEM_PROMPT, user_prompt, max_tokens=2000, temperature=0.2)


# ---- Main ----

def main():
    parser = argparse.ArgumentParser(description="Local coherence checker for an application folder.")
    parser.add_argument("folder", help="Path to the folder of application documents")
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output report path (default: reports/<folder-name>.md)",
    )
    args = parser.parse_args()

    folder = os.path.abspath(args.folder)
    if not os.path.isdir(folder):
        print(f"Not a folder: {folder}")
        sys.exit(1)

    files = sorted(
        p for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True)
        if os.path.isfile(p) and os.path.splitext(p)[1].lower() in SUPPORTED_EXTENSIONS
    )

    if not files:
        print(f"No supported files found in {folder} (looked for {SUPPORTED_EXTENSIONS})")
        sys.exit(1)

    print(f"Found {len(files)} document(s). Extracting text...")

    extractions = {}
    for path in files:
        rel = os.path.relpath(path, folder)
        print(f"  - {rel}")
        text = extract_text(path)
        if not text:
            print(f"    (no text extracted, skipping)")
            continue
        print(f"    extracted {len(text)} chars, running model extraction pass...")
        facts = extract_facts(rel, text)
        extractions[rel] = facts

    if not extractions:
        print("No text could be extracted from any file. Nothing to check.")
        sys.exit(1)

    print("\nRunning cross-check pass across all documents...")
    report_body = cross_check(extractions)

    reports_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")
    os.makedirs(reports_dir, exist_ok=True)
    base_name = os.path.basename(folder.rstrip(os.sep)) or "report"
    output_path = args.output or os.path.join(reports_dir, f"{base_name}.md")
    with open(output_path, "w") as f:
        f.write(f"# Coherence Report\n\n")
        f.write(f"Folder: `{folder}`\n\n")
        f.write(f"Generated: {datetime.now().isoformat(timespec='seconds')}\n\n")
        f.write(f"Documents reviewed: {len(extractions)}\n\n")
        f.write("---\n\n")
        f.write(report_body)
        f.write("\n\n---\n\n## Appendix: Raw Extractions\n\n")
        f.write("```json\n")
        f.write(json.dumps(extractions, indent=2))
        f.write("\n```\n")

    print(f"\nDone. Report written to {output_path}")


if __name__ == "__main__":
    main()
