import unittest

import pytest
import uuid
from io import BytesIO
from unittest.mock import MagicMock

from fastapi import HTTPException, UploadFile

from app.models.interview_session import InterviewSession
from app.services.job_description_service import create_job_description
from app.services.resume_service import create_resume


class UploadServiceTests(unittest.TestCase):
    def test_create_resume_rejects_unknown_session(self):
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = None

        file = UploadFile(filename="resume.pdf", file=BytesIO(b"test"))
        session_id = uuid.uuid4()
        owner_id = uuid.uuid4()

        with self.assertRaises(HTTPException) as context:
            create_resume(
                db=db,
                interview_session_id=session_id,
                file=file,
                owner_id=owner_id,
            )

        self.assertEqual(context.exception.status_code, 404)
        db.query.assert_called_once_with(InterviewSession)
        db.query.return_value.filter_by.assert_called_once_with(
            id=session_id,
            user_id=owner_id,
        )

    def test_create_job_description_rejects_unknown_session(self):
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = None

        file = UploadFile(filename="job_description.pdf", file=BytesIO(b"test"))

        with self.assertRaises(HTTPException) as context:
            create_job_description(
                db=db,
                interview_session_id=uuid.uuid4(),
                file=file,
                owner_id=uuid.uuid4(),
            )

        self.assertEqual(context.exception.status_code, 404)
        db.query.assert_called_once_with(InterviewSession)



def test_resume_extension_accepts_utf8_text_format():
    from app.services.resume_service import _validate_resume_extension

    assert _validate_resume_extension("candidate.txt") == ".txt"


def test_legacy_doc_upload_fails_early_without_libreoffice(monkeypatch):
    from app.services import document_parser_service
    from app.services.resume_service import _validate_resume_extension

    monkeypatch.setattr(
        document_parser_service,
        "get_libreoffice_executable",
        lambda: None,
    )
    with pytest.raises(HTTPException) as exc_info:
        _validate_resume_extension("candidate.doc")

    assert exc_info.value.status_code == 503
    assert "LibreOffice" in exc_info.value.detail


def test_job_description_extension_accepts_utf8_text_format():
    from app.services.job_description_service import _validate_job_description_extension

    assert _validate_job_description_extension("role-description.txt") == ".txt"
