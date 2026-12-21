"""Extracts text from a PDF on stdin and prints JSON. Runs as its own short-lived process.

Parsing untrusted PDFs can loop or use a lot of memory. A separate process can be killed,
has limits of its own, and does not import the application or see its secrets.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import resource
import sys

MEMORY_LIMIT = 768 * 1024 * 1024
CPU_SECONDS = 20


def extract(data: bytes, max_pages: int) -> dict[str, object]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return {"error": "encrypted"}
        pages = len(reader.pages)
        if pages > max_pages:
            return {"error": "too_many_pages", "pages": pages}
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, OSError):
        return {"error": "unreadable"}
    return {"text": text, "pages": pages}


def main() -> None:
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    # macOS does not support an address-space limit; Linux deployments do.
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    json.dump(extract(sys.stdin.buffer.read(), int(sys.argv[1])), sys.stdout)


if __name__ == "__main__":
    main()
