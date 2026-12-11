import fitz

from app.services.document_parser_service import extract_text


def test_extract_text_from_synthetic_resume(tmp_path):
    resume = tmp_path / "resume.pdf"
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((20, 30), "Built a sample Python API.")
        document.save(resume)

    assert extract_text(resume).strip() == "Built a sample Python API."
