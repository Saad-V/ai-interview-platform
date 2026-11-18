
"""Extract text from supported resume and job-description formats.

Legacy binary .doc files are converted with LibreOffice in an isolated temporary
profile. This keeps document parsing explicit and avoids pretending that
python-docx can read the legacy .doc format.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import fitz
from docx import Document

from app.core.config import settings

SUPPORTED_DOCUMENT_EXTENSIONS = frozenset({".pdf", ".docx", ".doc", ".txt"})


class DocumentParserError(ValueError):
    """The uploaded document could not be parsed safely."""


class DocumentConversionUnavailableError(DocumentParserError):
    """A system converter required for a legacy document is unavailable."""


def get_libreoffice_executable() -> str | None:
    """Resolve the configured LibreOffice binary without invoking a shell."""
    configured_path = settings.libreoffice_path
    if configured_path:
        configured = Path(configured_path).expanduser()
        if configured.is_file():
            return str(configured)
        resolved = shutil.which(configured_path)
        if resolved:
            return resolved
        return None
    return shutil.which("soffice")


def validate_document_extension(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_DOCUMENT_EXTENSIONS))
        raise DocumentParserError(
            f"Unsupported document extension '{extension or '(none)'}'. "
            f"Supported formats: {supported}."
        )
    if extension == ".doc" and get_libreoffice_executable() is None:
        raise DocumentConversionUnavailableError(
            "Legacy .doc files require LibreOffice. Install LibreOffice or "
            "configure LIBREOFFICE_PATH, then upload the file again."
        )
    return extension


def extract_text(file_path: Path) -> str:
    path = Path(file_path)
    extension = validate_document_extension(path.name)
    if not path.is_file():
        raise DocumentParserError(f"Document does not exist: {path.name}")

    if extension == ".pdf":
        text = _extract_pdf(path)
    elif extension == ".docx":
        text = _extract_docx(path)
    elif extension == ".doc":
        text = _extract_doc(path)
    else:
        text = _extract_txt(path)

    normalized = text.replace("\x00", "").strip()
    if not normalized:
        raise DocumentParserError(
            f"No readable text was found in '{path.name}'. "
            "The file may be empty, image-only, or corrupted."
        )
    return normalized


def _extract_pdf(file_path: Path) -> str:
    document = fitz.open(file_path)
    try:
        return "\n".join(page.get_text() for page in document)
    finally:
        document.close()


def _extract_docx(file_path: Path) -> str:
    document = Document(file_path)
    content = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            content.append("\t".join(cell.text for cell in row.cells))
    return "\n".join(content)


def _extract_txt(file_path: Path) -> str:
    try:
        return file_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentParserError(
            "Text documents must use UTF-8 encoding. Re-save the file as UTF-8 and retry."
        ) from exc


def _extract_doc(file_path: Path) -> str:
    executable = get_libreoffice_executable()
    if executable is None:
        raise DocumentConversionUnavailableError(
            "Legacy .doc files require LibreOffice. Install LibreOffice or "
            "configure LIBREOFFICE_PATH."
        )

    try:
        with tempfile.TemporaryDirectory(prefix="aiin-doc-") as temporary_directory:
            output_directory = Path(temporary_directory)
            profile_directory = output_directory / "lo-profile"
            converted_file = output_directory / f"{file_path.stem}.txt"
            command = [
                executable,
                "--headless",
                f"-env:UserInstallation={profile_directory.as_uri()}",
                "--convert-to",
                "txt:Text",
                "--outdir",
                str(output_directory),
                str(file_path.resolve()),
            ]
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=settings.document_conversion_timeout_seconds,
                shell=False,
            )
            if not converted_file.is_file():
                raise DocumentParserError(
                    "LibreOffice did not produce a text file from the .doc document."
                )
            return _extract_txt(converted_file)
    except subprocess.TimeoutExpired as exc:
        raise DocumentParserError(
            "Converting the .doc file timed out. Try saving it as .docx or PDF."
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise DocumentParserError(
            "LibreOffice could not convert the .doc file. Try saving it as .docx or PDF."
        ) from exc
