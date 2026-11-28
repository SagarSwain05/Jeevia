"""Report text without an AI model.

* PDFs: the text layer is read on the server with pypdf (most lab PDFs are generated, not scanned).
* Photos / scans: read on the doctor's or nurse's own device (Tesseract compiled to WebAssembly, in the
  browser) and posted back as text — the server never runs a model and the image never leaves for a
  third-party service. See frontend/src/lib/ocr.ts and POST /files/{id}/text.
"""

import io
import logging

log = logging.getLogger("jeevia.ocr")
MAX_PAGES = 10
MAX_CHARS = 20_000


def pdf_text(data: bytes) -> str | None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return None
        parts = []
        for page in reader.pages[:MAX_PAGES]:
            parts.append(page.extract_text() or "")
        text = "\n".join(parts).strip()
        return text[:MAX_CHARS] if len(text) >= 20 else None  # scanned PDFs have no text layer
    except Exception:
        log.warning("pdf text extraction failed", exc_info=True)
        return None


def clean(text: str) -> str:
    lines = [" ".join(l.split()) for l in (text or "").splitlines()]
    return "\n".join(l for l in lines if l)[:MAX_CHARS]
