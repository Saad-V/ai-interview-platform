"""Grant platform administration to a verified account UUID from trusted operations."""

import argparse
import uuid

from sqlalchemy.dialects.postgresql import insert

from app.db.session import session_local
from app.models.organization import PlatformAdministrator
from app.models.user import User


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("user_id", type=uuid.UUID)
    args = parser.parse_args()
    with session_local.begin() as db:
        if db.get(User, args.user_id) is None:
            parser.error("Account not found.")
        db.execute(insert(PlatformAdministrator).values(user_id=args.user_id).on_conflict_do_nothing(
            index_elements=[PlatformAdministrator.user_id],
        ))
    print("Platform administrator access granted.")


if __name__ == "__main__":
    main()
