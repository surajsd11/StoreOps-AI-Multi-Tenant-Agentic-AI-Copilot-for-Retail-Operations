from datetime import datetime, timedelta, timezone
from typing import Literal
import uuid
import bcrypt
import jwt
from pydantic import BaseModel
from app.config import settings
from app.db import get_db_connection


class UserContext(BaseModel):
    """Trusted identity extracted from a verified JWT."""
    user_id: str
    username: str
    store_id: str
    role: Literal["staff", "manager"]


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        password_hash.encode("utf-8"),
    )


def create_access_token(user: UserContext, expires_minutes: int = 120) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    payload = {
        "sub": user.user_id,
        "username": user.username,
        "store_id": user.store_id,
        "role": user.role,
        "exp": expire,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_access_token(token: str) -> UserContext:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        return UserContext(
            user_id=payload["sub"],
            username=payload["username"],
            store_id=payload["store_id"],
            role=payload["role"],
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Token has expired. Please log in again.") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError("Invalid or tampered authentication token.") from exc


def authenticate_user(username: str, password: str) -> str | None:
    """Checks credentials and blocks pending manager accounts until approved."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, username, password_hash, store_id, role, status
                FROM users
                WHERE username = %s;
                """,
                (username,),
            )
            row = cur.fetchone()

    if not row:
        return None

    user_id, db_username, password_hash, store_id, role, status = row
    if not verify_password(password, password_hash):
        return None

    if status == "pending":
        raise PermissionError(
            "Your Manager account is pending approval from an existing Store Manager/Admin."
        )

    user_ctx = UserContext(
        user_id=user_id,
        username=db_username,
        store_id=store_id,
        role=role,
    )
    return create_access_token(user_ctx)


def register_user(
    username: str,
    password: str,
    store_id: str,
    role: Literal["staff", "manager"],
) -> dict:
    """
    Registers a new employee:
    - 'staff' accounts become 'active' immediately.
    - 'manager' accounts are created as 'pending' until approved by a store manager.
    """
    clean_username = username.strip().lower()
    if len(clean_username) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    account_status = "active" if role == "staff" else "pending"
    new_user_id = f"u_{uuid.uuid4().hex[:6]}"
    pw_hash = hash_password(password)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT store_id FROM stores WHERE store_id = %s;", (store_id,))
            if not cur.fetchone():
                raise ValueError(f"Store '{store_id}' does not exist.")

            cur.execute("SELECT user_id FROM users WHERE username = %s;", (clean_username,))
            if cur.fetchone():
                raise ValueError(f"Username '{clean_username}' is already taken.")

            cur.execute(
                """
                INSERT INTO users (user_id, username, password_hash, store_id, role, status)
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                (new_user_id, clean_username, pw_hash, store_id, role, account_status),
            )
        conn.commit()

    return {
        "user_id": new_user_id,
        "username": clean_username,
        "store_id": store_id,
        "role": role,
        "status": account_status,
    }


def list_pending_managers(approver: UserContext) -> list[dict]:
    """Lists pending manager registrations for the approver's store."""
    if approver.role != "manager":
        raise PermissionError("Only managers can view pending approvals.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, username, store_id, role, created_at
                FROM users
                WHERE store_id = %s AND status = 'pending'
                ORDER BY created_at ASC;
                """,
                (approver.store_id,),
            )
            rows = cur.fetchall()

    return [
        {
            "user_id": r[0],
            "username": r[1],
            "store_id": r[2],
            "role": r[3],
            "created_at": r[4].isoformat(),
        }
        for r in rows
    ]


def approve_pending_user(approver: UserContext, target_user_id: str) -> str:
    """Approves a pending manager registration within the same store."""
    if approver.role != "manager":
        raise PermissionError("Only an active Store Manager can approve new managers.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET status = 'active'
                WHERE user_id = %s AND store_id = %s AND status = 'pending'
                RETURNING username;
                """,
                (target_user_id, approver.store_id),
            )
            row = cur.fetchone()
        conn.commit()

    if not row:
        raise ValueError("Pending user not found in your store.")
    return f"Approved manager account for '{row[0]}'."

def list_store_users(requester: UserContext) -> list[dict]:
    """Lists all users belonging to the requester's store (Manager only)."""
    if requester.role != "manager":
        raise PermissionError("Only Store Managers can view the store team directory.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, username, store_id, role, status, created_at
                FROM users
                WHERE store_id = %s
                ORDER BY role DESC, username ASC;
                """,
                (requester.store_id,),
            )
            rows = cur.fetchall()

    return [
        {
            "user_id": r[0],
            "username": r[1],
            "store_id": r[2],
            "role": r[3],
            "status": r[4],
            "created_at": r[5].isoformat(),
        }
        for r in rows
    ]


def admin_create_user(
    manager: UserContext,
    username: str,
    password: str,
    role: Literal["staff", "manager"] = "staff",
) -> dict:
    """Allows an active Store Manager to directly add an active staff or manager user to their store."""
    if manager.role != "manager":
        raise PermissionError("Only Store Managers can add new users.")

    clean_username = username.strip().lower()
    if len(clean_username) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")
    if role not in ("staff", "manager"):
        raise ValueError("Role must be 'staff' or 'manager'.")

    new_user_id = f"u_{uuid.uuid4().hex[:6]}"
    pw_hash = hash_password(password)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE username = %s;", (clean_username,))
            if cur.fetchone():
                raise ValueError(f"Username '{clean_username}' is already taken.")

            cur.execute(
                """
                INSERT INTO users (user_id, username, password_hash, store_id, role, status)
                VALUES (%s, %s, %s, %s, %s, 'active');
                """,
                (new_user_id, clean_username, pw_hash, manager.store_id, role),
            )
        conn.commit()

    return {
        "user_id": new_user_id,
        "username": clean_username,
        "store_id": manager.store_id,
        "role": role,
        "status": "active",
    }


def admin_remove_user(manager: UserContext, target_identifier: str) -> str:
    """Removes a user (by username or user_id) from the manager's store."""
    if manager.role != "manager":
        raise PermissionError("Only Store Managers can remove users.")

    clean_target = target_identifier.strip().lower()
    if clean_target in (manager.username.lower(), manager.user_id.lower()):
        raise ValueError("You cannot remove your own manager account.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM users
                WHERE store_id = %s AND (LOWER(username) = %s OR LOWER(user_id) = %s)
                RETURNING username, role;
                """,
                (manager.store_id, clean_target, clean_target),
            )
            deleted = cur.fetchone()
        conn.commit()

    if not deleted:
        raise ValueError(f"User '{target_identifier}' was not found in {manager.store_id}.")

    return f"Removed user '{deleted[0]}' ({deleted[1]}) from {manager.store_id}."


def change_user_password(user: UserContext, old_password: str, new_password: str) -> str:
    """Verifies old_password and updates the user's password hash in PostgreSQL."""
    if len(new_password) < 6:
        raise ValueError("New password must be at least 6 characters long.")
    if old_password == new_password:
        raise ValueError("New password must be different from your current password.")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT password_hash FROM users WHERE user_id = %s AND store_id = %s;",
                (user.user_id, user.store_id),
            )
            row = cur.fetchone()
            if not row or not verify_password(old_password, row[0]):
                raise ValueError("Current password is incorrect.")

            new_hash = hash_password(new_password)
            cur.execute(
                "UPDATE users SET password_hash = %s WHERE user_id = %s;",
                (new_hash, user.user_id),
            )
        conn.commit()

    return f"Password updated successfully for '{user.username}'."