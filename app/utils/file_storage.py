import shutil
import uuid
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings

STORAGE_ROOT = settings.document_storage_root


def _save_document(folder: str, session_id: uuid.UUID, file: UploadFile) -> Path:
    directory = STORAGE_ROOT / folder / str(session_id)
    directory.mkdir(parents=True, exist_ok=True)
    extension = Path(file.filename or "").suffix.lower()
    path = directory / f"{uuid.uuid4().hex}{extension}"
    with path.open("xb") as destination:
        try:
            shutil.copyfileobj(file.file, destination)
        except OSError:
            destination.close()
            path.unlink(missing_ok=True)
            raise
    return path


def save_resume_file(session_id: uuid.UUID, file: UploadFile) -> Path:
    return _save_document("resumes", session_id, file)


def save_job_description_file(session_id: uuid.UUID, file: UploadFile) -> Path:
    return _save_document("job_descriptions", session_id, file)


def private_document_path(storage_path: str) -> Path | None:
    path = Path(storage_path).resolve()
    # Existing rows can still point at the original local storage directory.
    roots = (STORAGE_ROOT.resolve(), Path("storage").resolve())
    return path if any(path.is_relative_to(root) for root in roots) and path.is_file() else None
