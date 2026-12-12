"""Grant platform administration to a verified account from trusted operations."""

import argparse
import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.session import session_local
from app.models.organization import PlatformAdministrator
from app.models.user import User


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", help="Account email or UUID")
    args = parser.parse_args()
    with session_local.begin() as db:
        if "@" in args.account:
            user = db.scalar(select(User).where(func.lower(User.email) == args.account.strip().lower()))
        else:
            try:
                user = db.get(User, uuid.UUID(args.account))
            except ValueError:
                parser.error("Enter an account email or UUID.")
        if user is None:
            parser.error("Account not found.")
        db.execute(insert(PlatformAdministrator).values(user_id=user.id).on_conflict_do_nothing(
            index_elements=[PlatformAdministrator.user_id],
        ))
    print("Platform administrator access granted.")


if __name__ == "__main__":
    main()
