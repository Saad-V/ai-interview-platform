from sqlalchemy.orm import Session

from app.models.user import User


class UserRepository:
    def get_by_email(self, db: Session, email: str) -> User | None:
        return db.query(User).filter(User.email == email).first()

    def create(self, db: Session, email: str, hashed_password: str, account_type: str) -> User:
        user = User(email=email, hashed_password=hashed_password, account_type=account_type)
        db.add(user)
        db.flush()
        return user
