import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.refresh_token import RefreshToken


class RefreshTokenRepository:
    def get_by_hash_for_update(
        self,
        db: Session,
        token_hash: str,
    ) -> RefreshToken | None:
        return (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == token_hash)
            .with_for_update()
            .first()
        )

    def add(self, db: Session, token: RefreshToken) -> None:
        db.add(token)

    def revoke_family(
        self,
        db: Session,
        family_id: uuid.UUID,
        revoked_at: datetime,
    ) -> int:
        return (
            db.query(RefreshToken)
            .filter(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .update(
                {RefreshToken.revoked_at: revoked_at},
                synchronize_session=False,
            )
        )
