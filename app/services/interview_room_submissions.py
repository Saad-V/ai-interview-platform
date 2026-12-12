import json
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from zipfile import ZipFile

from fastapi import HTTPException, UploadFile

from app.utils import file_storage


MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024


def save_support_issue(interview, *, issue: str, attachment: UploadFile | None = None):
    issue = issue.strip()
    if not 1 <= len(issue) <= 2000:
        raise HTTPException(422, "Describe the issue in 1 to 2,000 characters.")

    data = None
    filename = None
    if attachment:
        path = PurePosixPath((attachment.filename or "").replace("\\", "/"))
        extension = path.suffix.lower()
        filename = path.name[:200]
        data = attachment.file.read(MAX_SCREENSHOT_BYTES + 1)
        if not data or len(data) > MAX_SCREENSHOT_BYTES:
            raise HTTPException(413, "Attach a non-empty screenshot up to 5 MB.")
        screenshot = (
            (extension == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
            or (extension in {".jpeg", ".jpg"} and data.startswith(b"\xff\xd8\xff"))
            or (extension == ".webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP")
        )
        if not screenshot:
            raise HTTPException(422, "Attach a PNG, JPEG, or WebP screenshot.")

    reference = uuid.uuid4()
    directory = file_storage.STORAGE_ROOT / "interview-room" / "support" / str(interview.id)
    directory.mkdir(parents=True, exist_ok=True)
    metadata = {
        "reference": str(reference),
        "interview_id": str(interview.id),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "runtime_version": (interview.runtime_state_json or {}).get("version"),
        "issue": issue,
        "filename": filename,
    }
    temporary = directory / f"{reference}.tmp"
    try:
        with ZipFile(temporary, "x") as archive:
            archive.writestr("submission.json", json.dumps(metadata))
            if data is not None:
                archive.writestr(f"attachment{extension}", data)
        temporary.replace(directory / f"{reference}.zip")
    finally:
        temporary.unlink(missing_ok=True)
    return {"reference": str(reference)}
