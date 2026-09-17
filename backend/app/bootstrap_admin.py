import asyncio
import getpass
import hmac
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.core.security import hash_password
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, User


async def create_admin(username: str, password: str) -> UUID:
    username = username.strip()
    if not 3 <= len(username) <= 100:
        raise ValueError("Username must contain 3 to 100 characters")
    if not 8 <= len(password) <= 128:
        raise ValueError("Password must contain 8 to 128 characters")

    async with SessionLocal() as session:
        if await session.scalar(select(User.id).where(User.username == username)):
            raise ValueError("Username already exists")
        user = User(
            username=username,
            password_hash=await asyncio.to_thread(hash_password, password),
            role="admin",
            is_active=True,
        )
        session.add(user)
        await session.flush()
        session.add(
            AuditEvent(
                user_id=user.id,
                event_type="admin_bootstrapped",
                event_metadata={
                    "username": user.username,
                    "source": "bootstrap",
                    "success": True,
                },
            )
        )
        try:
            await session.commit()
        except IntegrityError as error:
            await session.rollback()
            raise ValueError("Username already exists") from error
        return user.id


def main() -> None:
    username = input("Admin username: ").strip()
    password = getpass.getpass("Admin password: ")
    confirmation = getpass.getpass("Confirm password: ")
    if not hmac.compare_digest(password, confirmation):
        raise SystemExit("Passwords do not match")
    try:
        user_id = asyncio.run(create_admin(username, password))
    except ValueError as error:
        raise SystemExit(str(error)) from error
    print(f"Created active administrator {username} ({user_id})")


if __name__ == "__main__":
    main()
