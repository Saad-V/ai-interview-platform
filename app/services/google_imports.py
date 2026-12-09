import base64
import hashlib
import re
from urllib.parse import quote, urlencode

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.services.campaigns import MAX_DOCUMENT_BYTES

SCOPES = (
    "https://www.googleapis.com/auth/forms.responses.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
)
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
FILE_ID = re.compile(r"^[A-Za-z0-9_-]{10,200}$")


def google_configuration():
    values = (settings.google_client_id, settings.google_client_secret, settings.google_redirect_uri)
    if not all(values):
        raise HTTPException(503, "Google OAuth is not configured.")
    return values


def authorize_url(state, verifier):
    client_id, _, redirect_uri = google_configuration()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "state": state, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256",
    })


def token_request(*, code=None, verifier=None, refresh_token=None):
    client_id, secret, redirect_uri = google_configuration()
    data = {"client_id": client_id, "client_secret": secret}
    if refresh_token:
        data.update(grant_type="refresh_token", refresh_token=refresh_token)
    else:
        data.update(grant_type="authorization_code", code=code, redirect_uri=redirect_uri, code_verifier=verifier)
    return checked(httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=15)).json()


def checked(response):
    if response.is_error:
        raise HTTPException(502, f"Google returned HTTP {response.status_code}. Check source access and OAuth consent.")
    return response


def known_file_id(value):
    value = str(value).strip()
    if FILE_ID.fullmatch(value):
        return value
    result = re.search(r"(?:/d/|[?&]id=)([A-Za-z0-9_-]{10,200})(?:[/?&#]|$)", value)
    return result.group(1) if result else None


class GoogleImportGateway:
    def __init__(self, access_token):
        self.client = httpx.Client(headers={"Authorization": f"Bearer {access_token}"}, timeout=20)

    def close(self):
        self.client.close()

    def fetch(self, job):
        if job.source_type == "forms":
            return self.forms(job.source_id, job.mapping, job.cursor)
        return self.sheets(job.source_id, job.mapping, job.cursor)

    def forms(self, form_id, mapping, cursor):
        response = checked(self.client.get(f"https://forms.googleapis.com/v1/forms/{quote(form_id, safe='')}/responses", params={
            "pageSize": 25, **({"pageToken": cursor} if cursor else {}),
        })).json()
        rows = []
        for entry in response.get("responses", []):
            answers = entry.get("answers", {})
            def text(field):
                values = answers.get(field or "", {}).get("textAnswers", {}).get("answers", [])
                return str(values[0].get("value", "")) if values else ""
            email_id = mapping.get("email_field") or "respondentEmail"
            email = entry.get("respondentEmail", "") if email_id == "respondentEmail" else text(email_id)
            student_number = text(mapping.get("student_field"))
            files = answers.get(mapping["file_field"], {}).get("fileUploadAnswers", {}).get("answers", [])
            if not files:
                rows.append((str(entry["responseId"]), email, student_number, None))
            for file in files:
                file_id = known_file_id(file.get("fileId", ""))
                rows.append((f"{entry['responseId']}:{file_id}"[:200], email, student_number, file_id))
        return rows, response.get("nextPageToken")

    def sheets(self, sheet_id, mapping, cursor):
        # The configured range must include column headers. Request each bounded row window separately.
        tab = mapping["sheet_tab"].replace("'", "''")
        start = int(cursor or 2)
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{quote(sheet_id, safe='')}/values:batchGet"
        payload = checked(self.client.get(url, params=[
            ("ranges", f"'{tab}'!A1:AZ1"), ("ranges", f"'{tab}'!A{start}:AZ{start + 24}"),
        ])).json()
        ranges = payload.get("valueRanges", [])
        header_rows = ranges[0].get("values", []) if ranges else []
        if not header_rows:
            raise HTTPException(422, "The linked sheet has no header row.")
        headers = header_rows[0]
        rows = []
        values = ranges[1].get("values", []) if len(ranges) > 1 else []
        if mapping["file_field"] not in headers:
            raise HTTPException(422, "The configured resume column was not found.")
        for position, row in enumerate(values, start):
            fields = dict(zip(headers, row))
            email = str(fields.get(mapping.get("email_field"), ""))
            student_number = str(fields.get(mapping.get("student_field"), ""))
            raw_files = str(fields.get(mapping["file_field"], "")).split(",")
            identified = [known_file_id(value) for value in raw_files]
            for file_index, file_id in enumerate(identified):
                rows.append((f"row:{position}:{file_index}:{file_id}"[:200], email, student_number, file_id))
        return rows, str(start + 25) if len(values) == 25 else None

    def download(self, file_id):
        if not FILE_ID.fullmatch(file_id):
            raise HTTPException(422, "Unrecognized Drive file ID.")
        url = f"https://www.googleapis.com/drive/v3/files/{quote(file_id, safe='')}"
        metadata = checked(self.client.get(url, params={"fields": "name,mimeType,size,trashed", "supportsAllDrives": "true"})).json()
        if metadata.get("trashed") or int(metadata.get("size") or 0) > MAX_DOCUMENT_BYTES:
            raise HTTPException(422, "The source file is deleted or exceeds the upload limit.")
        filename = metadata["name"]
        if metadata.get("mimeType") == "application/vnd.google-apps.document":
            url += "/export"
            params = {"mimeType": "application/pdf"}
            filename += ".pdf"
        else:
            params = {"alt": "media", "supportsAllDrives": "true"}
        content = bytearray()
        with self.client.stream("GET", url, params=params) as response:
            checked(response)
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > MAX_DOCUMENT_BYTES:
                    raise HTTPException(413, "The source file exceeds the upload limit.")
        return filename, bytes(content)
