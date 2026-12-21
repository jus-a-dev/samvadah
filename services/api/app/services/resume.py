"""Validates uploaded resumes and extracts their text."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from app.config import API_ROOT, Settings

MIN_TEXT_CHARACTERS = 80
MAX_STORED_CHARACTERS = 40_000
ERRORS = {
    "encrypted": "This PDF is password-protected. Remove the password and upload it again.",
    "unreadable": "This PDF could not be read. Try exporting it again.",
}


class ResumeError(ValueError):
    """The file is not usable. The message is safe to show to the candidate."""


@dataclass(frozen=True)
class ParsedResume:
    filename: str
    sha256: str
    page_count: int
    text: str


async def parse_resume(filename: str, data: bytes, settings: Settings) -> ParsedResume:
    if len(data) > settings.resume_max_bytes:
        raise ResumeError(f"The file is larger than {settings.resume_max_bytes // (1024 * 1024)} MB.")
    # Checked from the content: the name and declared type come from the sender.
    if b"%PDF-" not in data[:1024]:
        raise ResumeError("Only PDF files can be uploaded.")

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        str(Path(__file__).with_name("pdf_extract.py")),
        str(settings.resume_max_pages),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=API_ROOT,
        env={},
    )
    try:
        output, _ = await asyncio.wait_for(
            process.communicate(data), timeout=settings.resume_parse_timeout_seconds
        )
    except TimeoutError as error:
        raise ResumeError("This PDF took too long to read. Try a simpler export.") from error
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    try:
        result = json.loads(output)
    except ValueError as error:
        raise ResumeError(ERRORS["unreadable"]) from error

    if code := result.get("error"):
        if code == "too_many_pages":
            raise ResumeError(f"The resume has more than {settings.resume_max_pages} pages.")
        raise ResumeError(ERRORS.get(code, ERRORS["unreadable"]))
    text = _clean(str(result["text"]))
    if len(text) < MIN_TEXT_CHARACTERS:
        raise ResumeError(
            "Too little text was found. Scanned resumes are not supported; upload a text-based PDF."
        )
    return ParsedResume(
        filename=_safe_name(filename),
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=int(result["pages"]),
        text=text[:MAX_STORED_CHARACTERS],
    )


def _clean(text: str) -> str:
    # PDFs often store "fl" and "fi" as single characters, which would hide words like "Airflow".
    text = unicodedata.normalize("NFKC", text)
    # Postgres rejects NUL; other control characters are extraction noise.
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text).encode("utf-8", "ignore").decode()
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _safe_name(filename: str) -> str:
    name = re.sub(r"[^\w .()-]+", "_", Path(filename.replace("\\", "/")).name).strip(" .")
    return name[-120:] or "resume.pdf"
