import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from app.api.v1.organizations import CurrentUser, Database, ROSTER_READERS, commit, record_event, require_staff
from app.models.integrations import GoogleConnection, GoogleImport
from app.services.google_imports import GoogleImportGateway, known_file_id, token_request
from app.services.integration_secrets import decrypt
from app.services.roster_imports import MAX_BYTES, MAX_ROWS, read_roster, roster_rows

router = APIRouter(prefix="/organizations/{organization_id}", tags=["Roster imports"])
Cell = Annotated[str, StringConstraints(max_length=2000)]
RosterRow = Annotated[dict[str, Cell], Field(max_length=8)]


class RosterBatch(BaseModel):
    source: Literal["csv", "xlsx", "forms", "sheets"]
    rows: list[RosterRow] = Field(min_length=1, max_length=MAX_ROWS)


@router.post("/roster-imports/source")
def file_source(organization_id: uuid.UUID, db: Database, user: CurrentUser, file: Annotated[UploadFile, File()]):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    return read_roster(file.filename or "", file.file.read(MAX_BYTES + 1))


def google_gateway(db, organization_id):
    connection = db.scalar(select(GoogleConnection).where(GoogleConnection.organization_id == organization_id))
    if connection is None:
        raise HTTPException(409, "Connect Google first.")
    return GoogleImportGateway(token_request(refresh_token=decrypt(connection.encrypted_refresh_token))["access_token"])


@router.get("/google/sources")
def google_sources(organization_id: uuid.UUID, db: Database, user: CurrentUser, page: str | None = None):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    gateway = google_gateway(db, organization_id)
    try:
        return gateway.sources(page)
    finally:
        gateway.close()


@router.get("/google/source")
def google_source(organization_id: uuid.UUID, db: Database, user: CurrentUser,
                  source: Literal["forms", "sheets"], reference: str, tab: str | None = None):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    identifier = known_file_id(reference)
    if not identifier or "/d/e/" in reference:
        raise HTTPException(422, "Use the editable Google Form or Sheet link.")
    gateway = google_gateway(db, organization_id)
    try:
        return gateway.roster_source(source, identifier, tab)
    finally:
        gateway.close()


@router.post("/roster-imports/preview")
def preview(organization_id: uuid.UUID, db: Database, user: CurrentUser, payload: RosterBatch):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS)
    return list(roster_rows(db, organization_id, payload.rows))


@router.post("/roster-imports", status_code=202)
def confirm(organization_id: uuid.UUID, db: Database, user: CurrentUser, payload: RosterBatch):
    require_staff(db, organization_id, user.id, roles=ROSTER_READERS, lock=True)
    rows = list(roster_rows(db, organization_id, payload.rows))
    if not any(row["status"] != "review" for row in rows):
        raise HTTPException(422, "Resolve at least one row before importing.")
    job = GoogleImport(id=uuid.uuid4(), organization_id=organization_id, source_type=payload.source,
                       source_id="roster", mapping={"roster": rows})
    db.add(job)
    record_event(db, organization_id, user.id, "roster.import.queued", job.id)
    commit(db, "The roster import could not be queued.")
    return {"id": job.id}
