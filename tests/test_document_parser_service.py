from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import document_parser_service


def test_extract_text_rejects_unsupported_extension(tmp_path):
    path = tmp_path / "resume.rtf"
    path.write_text("not supported", encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported document extension"):
        document_parser_service.extract_text(path)


def test_extract_txt_supports_utf8_and_bom(tmp_path):
    path = tmp_path / "resume.txt"
    path.write_text("\ufeffJane Doe\nPython developer", encoding="utf-8")

    assert document_parser_service.extract_text(path) == "Jane Doe\nPython developer"


def test_extract_txt_rejects_non_utf8_content(tmp_path):
    path = tmp_path / "resume.txt"
    path.write_bytes(b"\xff\xfe\x00\xd8")

    with pytest.raises(ValueError, match="UTF-8"):
        document_parser_service.extract_text(path)


def test_extract_text_rejects_empty_document(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("  \n  ", encoding="utf-8")

    with pytest.raises(ValueError, match="No readable text"):
        document_parser_service.extract_text(path)


def test_extract_doc_requires_libreoffice_when_not_installed(monkeypatch, tmp_path):
    path = tmp_path / "resume.doc"
    path.write_bytes(b"legacy word document")
    monkeypatch.setattr(
        document_parser_service,
        "get_libreoffice_executable",
        lambda: None,
    )

    with pytest.raises(
        document_parser_service.DocumentConversionUnavailableError,
        match="require LibreOffice",
    ):
        document_parser_service.extract_text(path)


def test_extract_doc_converts_with_libreoffice(monkeypatch, tmp_path):
    path = tmp_path / "resume.doc"
    path.write_bytes(b"legacy word document")
    monkeypatch.setattr(
        document_parser_service,
        "get_libreoffice_executable",
        lambda: "soffice",
    )

    def fake_run(command, **_kwargs):
        output_directory = Path(command[command.index("--outdir") + 1])
        (output_directory / "resume.txt").write_text(
            "Converted resume text",
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(document_parser_service.subprocess, "run", fake_run)

    assert document_parser_service.extract_text(path) == "Converted resume text"


def test_extract_pdf_joins_page_text_and_closes_document(monkeypatch, tmp_path):
    state = {"closed": False}

    class FakeDocument:
        def __iter__(self):
            return iter([
                SimpleNamespace(get_text=lambda: "page one"),
                SimpleNamespace(get_text=lambda: "page two"),
            ])

        def close(self):
            state["closed"] = True

    pdf_path = tmp_path / "resume.pdf"
    pdf_path.write_bytes(b"%PDF fake")
    monkeypatch.setattr(
        document_parser_service.fitz,
        "open",
        lambda _path: FakeDocument(),
    )

    result = document_parser_service.extract_text(pdf_path)

    assert result == "page one\npage two"
    assert state["closed"] is True
