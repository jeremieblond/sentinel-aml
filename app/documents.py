"""PDF text extraction for supporting documents.

The PDF is parsed in a separate process with a time limit, so a malformed or hostile
file cannot freeze the server. Only the extracted text is kept, never the file."""
from __future__ import annotations

import io
import json
import subprocess
import sys

from .settings import ROOT

MAX_PAGES, MAX_CHARS, TIMEOUT = 30, 20_000, 20


class DocumentRejected(ValueError):
    pass


def extract_pdf(content: bytes) -> tuple[str, int]:
    if not content.startswith(b"%PDF-"):
        raise DocumentRejected("This is not a PDF file.")
    try:
        done = subprocess.run([sys.executable, "-m", "app.documents"], input=content, cwd=ROOT,
                              capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise DocumentRejected("The PDF took too long to read and was rejected.") from None
    if done.returncode != 0:
        raise DocumentRejected("The PDF could not be read. It may be damaged.")
    result = json.loads(done.stdout.decode("ascii"))
    if "error" in result:
        raise DocumentRejected(result["error"])
    return result["text"], result["pages"]


def _worker() -> None:
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
        if reader.is_encrypted:
            out = {"error": "Password-protected PDFs are not accepted."}
        elif len(reader.pages) > MAX_PAGES:
            out = {"error": f"The PDF has more than {MAX_PAGES} pages."}
        else:
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
            out = {"text": text[:MAX_CHARS], "pages": len(reader.pages)} if text else {
                "error": "No text found. Scanned documents need text recognition, which is not included."}
    except Exception:  # any parser failure means the same thing for the analyst
        out = {"error": "The PDF could not be read. It may be damaged."}
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    _worker()
