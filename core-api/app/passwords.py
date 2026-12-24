"""Forgot password, reset by email link, and change password (T13-5).

- POST /auth/password/forgot  {email}             always the same answer, so nobody can find
                                                  out who has an account
- POST /auth/password/reset   {token, password}   single-use link from the email, 30 minutes
- POST /auth/password/change  {current_password, new_password}   signed in

A new password ends every existing session: refresh tokens are revoked and access tokens
issued before the change stop working (users.password_changed_at, checked in current_user).
"""

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text

from app import mailer
from app.auth import TokenOut, current_user, issue_tokens
from app.config import get_settings
from app.db import shared_engine
from app.ratelimit import limit
from app.security import hash_password, verify_password

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth/password", tags=["auth"])

RESET_TTL = timedelta(minutes=30)
MAX_EMAILS_PER_HOUR = 3  # per account, so nobody can flood someone's inbox
FORGOT_REPLY = "If that email has an account, we've sent a link to reset the password."
BAD_LINK = "This reset link is invalid or has expired. Please ask for a new one."
PROVIDER_NAMES = {"google": "Google", "facebook": "Facebook"}

EMAILS = {
    "en": {
        "reset_subject": "Reset your Alche Home password",
        "reset_body": (
            "Hi,\n\nSomeone (hopefully you) asked to reset the password for this Alche Home "
            "account. Open this link within 30 minutes to choose a new password:\n\n{link}\n\n"
            "The link works once. If you didn't ask for this, you can ignore this email: your "
            "password stays the same.\n\nAlche Home"
        ),
        "provider_subject": "Signing in to Alche Home",
        "provider_body": (
            "Hi,\n\nSomeone (hopefully you) asked to reset the password for this Alche Home "
            "account. This account has no password: it signs in with {provider}. Use the "
            '"Sign in with {provider}" button instead.\n\nAlche Home'
        ),
    },
    "zh": {
        "reset_subject": "重置你的 Alche Home 密码",
        "reset_body": (
            "你好，\n\n有人（希望是你）申请重置这个 Alche Home 账户的密码。请在 30 分钟内打开下面的"
            "链接设置新密码：\n\n{link}\n\n链接只能使用一次。如果不是你本人申请，请忽略这封邮件，"
            "你的密码不会改变。\n\nAlche Home"
        ),
        "provider_subject": "登录 Alche Home",
        "provider_body": (
            "你好，\n\n有人（希望是你）申请重置这个 Alche Home 账户的密码。这个账户没有密码，"
            "它使用 {provider} 登录。请改用“使用 {provider} 登录”按钮。\n\nAlche Home"
        ),
    },
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def end_all_sessions(conn, user_id) -> None:
    """Revoke every refresh token and make older access tokens invalid."""
    conn.execute(
        text(
            "UPDATE refresh_tokens SET revoked_at = now() "
            "WHERE user_id = :u AND revoked_at IS NULL"
        ),
        {"u": user_id},
    )


def set_new_password(conn, user_id, password: str) -> None:
    conn.execute(
        text("UPDATE users SET password_hash = :p, password_changed_at = :t WHERE id = :u"),
        # The app's clock, not the database's: tokens are stamped with the app's clock too,
        # so the fresh session issued right after a change is always newer than this.
        {"p": hash_password(password), "t": datetime.now(UTC), "u": user_id},
    )
    end_all_sessions(conn, user_id)
    conn.execute(
        text("UPDATE password_resets SET used_at = now() WHERE user_id = :u AND used_at IS NULL"),
        {"u": user_id},
    )


# ---------- forgot ----------
class ForgotIn(BaseModel):
    email: EmailStr


class MessageOut(BaseModel):
    message: str


def _prepare_email(address: str) -> tuple[str, str, str] | None:
    """Decide what to send for this address (and store a reset token). None: send nothing."""
    with shared_engine().begin() as conn:
        user = conn.execute(
            text("SELECT id, auth_provider, language FROM users WHERE email = :e FOR UPDATE"),
            {"e": address},
        ).first()
        if user is None:
            return None
        recent = conn.execute(
            text(
                "SELECT count(*) FROM password_resets "
                "WHERE user_id = :u AND created_at > now() - interval '1 hour'"
            ),
            {"u": user.id},
        ).scalar()
        if recent >= MAX_EMAILS_PER_HOUR:
            logger.info("Password reset for %s skipped: hourly limit", mailer.mask_email(address))
            return None
        lang = EMAILS.get(user.language or "en", EMAILS["en"])
        token = secrets.token_urlsafe(32)
        # Counted even for Google/Facebook accounts, so their inbox can't be flooded either.
        conn.execute(
            text(
                "INSERT INTO password_resets (token_hash, user_id, expires_at) "
                "VALUES (:h, :u, :x)"
            ),
            {"h": _hash(token), "u": user.id, "x": datetime.now(UTC) + RESET_TTL},
        )
        if user.auth_provider in PROVIDER_NAMES:
            # Their password was removed when they linked Google/Facebook: the token is unusable.
            conn.execute(
                text("UPDATE password_resets SET used_at = now() WHERE token_hash = :h"),
                {"h": _hash(token)},
            )
            name = PROVIDER_NAMES[user.auth_provider]
            return address, lang["provider_subject"], lang["provider_body"].format(provider=name)
    link = f"{get_settings().web_base_url}/reset.html#token={token}"
    return address, lang["reset_subject"], lang["reset_body"].format(link=link)


def _send_reset_email(address: str) -> None:
    """Runs after the response, so answers take the same time whether or not the email exists."""
    try:
        prepared = _prepare_email(address)
        if prepared:
            mailer.send(*prepared)
    except Exception:
        logger.exception("Password reset email failed for %s", mailer.mask_email(address))


@router.post(
    "/forgot",
    response_model=MessageOut,
    status_code=202,
    dependencies=[Depends(limit("password-forgot", 10, 3600))],
)
def forgot(body: ForgotIn, background: BackgroundTasks):
    background.add_task(_send_reset_email, body.email.lower())
    return MessageOut(message=FORGOT_REPLY)


# ---------- reset with the emailed link ----------
class ResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=10, max_length=128)


class ResetOut(BaseModel):
    message: str
    role: str


@router.post(
    "/reset",
    response_model=ResetOut,
    dependencies=[Depends(limit("password-reset", 30, 3600))],
)
def reset(body: ResetIn):
    with shared_engine().begin() as conn:
        row = conn.execute(
            text(
                "SELECT r.user_id, u.role, u.auth_provider FROM password_resets r "
                "JOIN users u ON u.id = r.user_id "
                "WHERE r.token_hash = :h AND r.used_at IS NULL AND r.expires_at > now() "
                "FOR UPDATE OF r"
            ),
            {"h": _hash(body.token)},
        ).first()
        if row is None or row.auth_provider in PROVIDER_NAMES:
            raise HTTPException(400, BAD_LINK)
        set_new_password(conn, row.user_id, body.password)
    return ResetOut(message="Your password has been changed. Please log in.", role=row.role)


# ---------- change while signed in ----------
class ChangeIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


@router.post(
    "/change",
    response_model=TokenOut,
    dependencies=[Depends(limit("password-change", 20, 3600))],
)
def change(body: ChangeIn, user: Annotated[dict, Depends(current_user)]):
    with shared_engine().begin() as conn:
        row = conn.execute(
            text("SELECT password_hash, auth_provider, role FROM users WHERE id = :u FOR UPDATE"),
            {"u": user["id"]},
        ).one()
        if not row.password_hash:
            provider = PROVIDER_NAMES.get(row.auth_provider or "")
            raise HTTPException(
                400,
                f"This account signs in with {provider} and has no password."
                if provider
                else "This account has no password yet.",
            )
        if not verify_password(body.current_password, row.password_hash):
            raise HTTPException(400, "Your current password is not correct.")
        set_new_password(conn, user["id"], body.new_password)
        # Everything else is signed out; this browser gets a fresh session.
        tokens, _ = issue_tokens(conn, user["id"], row.role)
    return tokens
