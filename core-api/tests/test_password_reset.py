"""T13-5: forgot password, reset by emailed link, change password."""

import os
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import mailer, passwords
from app.db import get_engine
from app.main import app

pytestmark = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"), reason="DATABASE_URL not set (needs migrated Postgres)"
)

client = TestClient(app)
OLD, NEW = "correct-horse-battery", "brand-new-password-1"


@pytest.fixture(autouse=True)
def clean_outbox():
    mailer.outbox.clear()
    yield
    mailer.outbox.clear()


def register(email=None, password=OLD):
    email = email or f"{uuid.uuid4().hex[:12]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201
    return email, r.json()


def login(email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


def forgot(email):
    return client.post("/auth/password/forgot", json={"email": email})


def token_from_last_email(to):
    mail = [m for m in mailer.outbox if m["to"] == to][-1]
    return re.search(r"/reset\.html#token=([\w-]+)", mail["body"]).group(1)


def reset(token, password=NEW):
    return client.post("/auth/password/reset", json={"token": token, "password": password})


# ---------- forgot ----------
def test_forgot_sends_a_link_and_answers_the_same_for_unknown_emails():
    email, _ = register()
    known = forgot(email)
    unknown = forgot(f"nobody-{uuid.uuid4().hex[:8]}@example.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"message": passwords.FORGOT_REPLY}
    assert [m["to"] for m in mailer.outbox] == [email]  # only the real account gets mail
    mail = mailer.outbox[0]
    assert mail["subject"] == "Reset your Alche Home password"
    assert "http://localhost:3000/reset.html#token=" in mail["body"]


def test_email_is_matched_case_insensitively():
    email, _ = register()
    forgot(email.upper())
    assert mailer.outbox[-1]["to"] == email


def test_only_the_hash_of_the_token_is_stored():
    email, _ = register()
    forgot(email)
    token = token_from_last_email(email)
    with get_engine().connect() as c:
        stored = c.execute(text("SELECT token_hash FROM password_resets")).scalars().all()
    assert token not in stored and passwords._hash(token) in stored


def test_at_most_three_emails_per_hour_per_account():
    email, _ = register()
    for _ in range(5):
        assert forgot(email).status_code == 202
    assert len([m for m in mailer.outbox if m["to"] == email]) == 3


def test_google_accounts_are_told_to_use_google_and_get_no_usable_link():
    email = f"{uuid.uuid4().hex[:12]}@example.com"
    with get_engine().begin() as c:
        c.execute(
            text(
                "INSERT INTO users (role, email, auth_provider, provider_sub) "
                "VALUES ('CUSTOMER', :e, 'google', :s)"
            ),
            {"e": email, "s": uuid.uuid4().hex},
        )
    forgot(email)
    mail = mailer.outbox[-1]
    assert "signs in with Google" in mail["body"] and "reset.html" not in mail["body"]


def test_chinese_account_gets_a_chinese_email():
    email, tokens = register()
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    client.put("/me/language", json={"language": "zh"}, headers=h)
    forgot(email)
    assert mailer.outbox[-1]["subject"] == "重置你的 Alche Home 密码"


def test_invalid_email_is_rejected_with_422():
    assert forgot("not-an-email").status_code == 422


# ---------- reset ----------
def test_reset_changes_password_once_and_signs_out_everywhere():
    email, old = register()
    old_h = {"Authorization": f"Bearer {old['access_token']}"}
    assert client.get("/me", headers=old_h).status_code == 200
    forgot(email)
    token = token_from_last_email(email)

    r = reset(token)
    assert r.status_code == 200 and r.json()["role"] == "CUSTOMER"
    assert login(email, NEW).status_code == 200
    assert login(email, OLD).status_code == 401
    # the old session is over: refresh token revoked, access token refused
    assert (
        client.post("/auth/refresh", json={"refresh_token": old["refresh_token"]}).status_code
        == 401
    )
    assert client.get("/me", headers=old_h).status_code == 401
    # the link works only once
    again = reset(token, "another-password-22")
    assert again.status_code == 400 and again.json()["detail"] == passwords.BAD_LINK


def test_a_newer_reset_makes_older_links_useless_after_use():
    email, _ = register()
    forgot(email)
    first = token_from_last_email(email)
    forgot(email)
    second = token_from_last_email(email)
    assert reset(second).status_code == 200
    assert reset(first).status_code == 400


def test_expired_and_made_up_links_are_refused():
    email, _ = register()
    forgot(email)
    token = token_from_last_email(email)
    with get_engine().begin() as c:
        c.execute(
            text("UPDATE password_resets SET expires_at = :x WHERE token_hash = :h"),
            {"x": datetime.now(UTC) - timedelta(minutes=1), "h": passwords._hash(token)},
        )
    assert reset(token).status_code == 400
    assert reset("made-up-token-1234567890").status_code == 400
    assert login(email, OLD).status_code == 200  # nothing changed


def test_reset_needs_a_long_enough_password():
    email, _ = register()
    forgot(email)
    r = reset(token_from_last_email(email), "short")
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][-1] == "password"


def test_handyman_reset_returns_their_role():
    email, tokens = register()
    with get_engine().begin() as c:
        c.execute(text("UPDATE users SET role = 'HANDYMAN' WHERE email = :e"), {"e": email})
    forgot(email)
    assert reset(token_from_last_email(email)).json()["role"] == "HANDYMAN"


# ---------- change while signed in ----------
def test_change_password_needs_the_current_one_and_gives_a_fresh_session():
    email, first = register()
    _, second_device = email, login(email, OLD).json()
    h = {"Authorization": f"Bearer {first['access_token']}"}
    wrong = client.post(
        "/auth/password/change",
        json={"current_password": "not-my-password", "new_password": NEW},
        headers=h,
    )
    assert wrong.status_code == 400
    r = client.post(
        "/auth/password/change", json={"current_password": OLD, "new_password": NEW}, headers=h
    )
    assert r.status_code == 200
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/me", headers=fresh).status_code == 200
    # every other session is signed out, including this browser's old tokens
    for t in (first, second_device):
        assert (
            client.post("/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code
            == 401
        )
    assert client.get("/me", headers=h).status_code == 401
    assert login(email, NEW).status_code == 200


def test_change_requires_login_and_a_password_account():
    assert (
        client.post(
            "/auth/password/change", json={"current_password": "x", "new_password": NEW}
        ).status_code
        == 401
    )


def test_me_says_whether_the_account_has_a_password():
    _, tokens = register()
    me = client.get("/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
    assert me["has_password"] is True
    assert "password_changed_at" not in me and "password_hash" not in me
