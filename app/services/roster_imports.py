import csv
import io
import zipfile
from pathlib import Path
from xml.etree.ElementTree import ParseError

from fastapi import HTTPException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from defusedxml.common import DefusedXmlException
from pydantic import ValidationError
from sqlalchemy import or_, select

from app.models.campaign import ResumeVersion
from app.models.organization import OrganizationStudent
from app.schemas.organization import StudentRecordWrite
from app.services.google_imports import known_file_id

MAX_ROWS = 1000
MAX_BYTES = 5 * 1024 * 1024
MAX_COLUMNS = 100
FIELDS = ("email", "display_name", "student_number", "department", "semester", "year_of_study", "graduation_year")


def read_roster(filename, content):
    extension = Path(filename).suffix.lower()
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "The roster file exceeds 5 MiB.")
    if extension not in {".csv", ".xlsx"}:
        raise HTTPException(422, "Choose a CSV or XLSX file.")
    try:
        if extension == ".csv":
            stream = io.StringIO(content.decode("utf-8-sig"), newline="")
            sample = stream.read(4096)
            stream.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = "excel"
            return table_source(csv.reader(stream, dialect), "csv")
        with zipfile.ZipFile(io.BytesIO(content)) as package:
            if sum(info.file_size for info in package.infolist()) > 50 * 1024 * 1024 or len(package.infolist()) > 5000:
                raise HTTPException(413, "The Excel workbook is too large when unpacked.")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
        try:
            sheet = workbook.worksheets[0]
            return table_source(sheet.iter_rows(max_col=MAX_COLUMNS, max_row=MAX_ROWS + 2, values_only=True), "xlsx")
        finally:
            workbook.close()
    except HTTPException:
        raise
    except (UnicodeError, csv.Error, zipfile.BadZipFile, InvalidFileException, DefusedXmlException,
            ParseError, ValueError, KeyError, OSError, IndexError) as error:
        raise HTTPException(422, "The roster file could not be read.") from error


def table_source(table, source):
    rows = iter(table)
    headers = list(next(rows, ()))[:MAX_COLUMNS]
    fields = [{"id": str(index), "label": str(value)[:180]} for index, value in enumerate(headers) if value is not None and str(value).strip()]
    if not fields:
        raise HTTPException(422, "The first row must contain column headings.")
    values = []
    for row in rows:
        cells = {field["id"]: str(row[int(field["id"])])[:2000] for field in fields
                 if int(field["id"]) < len(row) and row[int(field["id"])] is not None}
        if any(value.strip() for value in cells.values()):
            values.append(cells)
        if len(values) > MAX_ROWS:
            raise HTTPException(422, "Import up to 1,000 students per file.")
    return {"source": source, "fields": fields, "rows": values}


def roster_rows(db, organization_id, rows):
    has_resume = select(ResumeVersion.id).where(
        ResumeVersion.organization_id == OrganizationStudent.organization_id,
        or_(ResumeVersion.student_record_id == OrganizationStudent.id, ResumeVersion.student_id == OrganizationStudent.user_id),
    ).exists()
    records = db.execute(select(
        OrganizationStudent.email, OrganizationStudent.student_number, OrganizationStudent.active, OrganizationStudent.id,
        has_resume.label("has_resume"),
    ).where(OrganizationStudent.organization_id == organization_id)).all()
    by_email = {record.email.casefold(): record for record in records}
    by_number = {record.student_number.casefold(): record for record in records if record.student_number}
    emails, numbers = set(), set()
    for position, row in enumerate(rows, 1):
        entry = {"position": position, "fields": {}, "files": [], "resume": "Resume missing", "status": "review", "reason": None}
        fields = {field: (row.get(field) or "").strip() or None for field in FIELDS}
        entry["fields"] = fields
        raw_resume = (row.get("resume") or "").strip()
        files = list(dict.fromkeys(identifier for part in raw_resume.split(",") if (identifier := known_file_id(part))))[:5]
        entry.update(files=files, resume="Drive reference" if files else "Unrecognized resume reference" if raw_resume else "Resume missing")
        try:
            fields = StudentRecordWrite.model_validate(fields).model_dump()
            fields["email"] = fields["email"].lower()
        except ValidationError as error:
            entry["reason"] = "Check " + ", ".join(dict.fromkeys(str(item["loc"][0]).replace("_", " ") for item in error.errors())) + "."
            yield entry
            continue
        entry["fields"] = fields
        email, number = fields["email"], (fields["student_number"] or "").casefold()
        current, same_number = by_email.get(email), by_number.get(number)
        if current and current.has_resume and not raw_resume:
            entry["resume"] = "Resume on file"
        if email in emails or (number and number in numbers):
            entry["reason"] = "Duplicate email or USN in this import."
        elif same_number and same_number != current:
            entry["reason"] = "This USN is assigned to a different email."
        elif current and (not current.active or (number and current.student_number and number != current.student_number.casefold())):
            entry["reason"] = "Existing record is inactive or its USN differs."
        else:
            entry["status"] = "existing" if current else "new"
            emails.add(email)
            if number:
                numbers.add(number)
        yield entry
