"""GEMINI_MOCK=1: the app's AI features work locally without calling Gemini."""

import os
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app import translate
from app.agent import gemini, mock
from app.agent.pro_prompt import PRO_PROMPT
from app.config import get_settings
from app.main import app
from app.tickets.schema import TOOL_DECLARATION, TOOL_NAME, validate_draft


@pytest.fixture
def mock_on(monkeypatch):
    monkeypatch.setenv("GEMINI_MOCK", "1")
    monkeypatch.setenv("APP_ENV", "local")

    def no_network(*a, **kw):
        raise AssertionError("mock mode must never call the Gemini API")

    monkeypatch.setattr(gemini.httpx, "post", no_network)


def user(text, image=False):
    parts = [{"text": text}]
    if image:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": "AAAA"}})
    return {"role": "user", "parts": parts}


def bot(text):
    return {"role": "model", "parts": [{"text": text}]}


# ---------- settings ----------
def test_mock_is_off_by_default_and_only_works_locally(monkeypatch):
    assert not get_settings().mock_ai
    monkeypatch.setenv("GEMINI_MOCK", "1")
    assert get_settings().mock_ai and get_settings().ai_available
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    assert not get_settings().mock_ai  # never in a deployed environment...
    monkeypatch.setenv("TEST_MODE", "1")
    assert get_settings().mock_ai  # ...unless it is explicitly a test deployment


def test_mock_wins_over_a_real_key_so_no_tokens_are_spent(mock_on, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "real-key")
    out = gemini.generate([user("my sink is leaking")])
    assert out.text.startswith("[Mock AI]")


# ---------- customer intake ----------
def test_web_chat_helps_without_asking_for_ticket_details(mock_on):
    out = gemini.generate([user("my kitchen sink is leaking")], note="The customer is chatting")
    assert out.function_call is None
    assert "plumbing" in out.text and "Create request" in out.text
    assert "ZIP" not in out.text


def test_photo_gets_a_severity_line(mock_on):
    out = gemini.generate([user("[photo attached]", image=True)])
    assert "Severity: Medium" in out.text


def test_create_request_asks_only_for_what_is_missing(mock_on):
    out = gemini.generate(
        [user("my kitchen sink is leaking"), bot("ok"), user("Create a repair request.")],
        tools=[TOOL_DECLARATION],
    )
    assert out.function_call is None
    assert "ZIP" in out.text and "How soon" in out.text


def test_create_request_calls_the_tool_with_valid_arguments(mock_on):
    out = gemini.generate(
        [
            user("my kitchen sink is leaking under the cabinet [photo attached]"),
            bot("ok"),
            user("today please, 92101\nCreate a repair request."),
        ],
        tools=[TOOL_DECLARATION],
    )
    call = out.function_call
    assert call.name == TOOL_NAME
    assert call.args["category"] == "PLUMBING"
    assert call.args["urgency"] == "SAME_DAY"
    assert call.args["location_zip"] == "92101"
    assert call.args["severity"] == "MEDIUM"
    draft, problems = validate_draft(call.args)
    assert draft is not None, problems


def test_saved_home_zip_is_used(mock_on):
    out = gemini.generate(
        [
            user("bedroom outlet stopped working, no rush"),
            bot("ok"),
            user("Create a repair request."),
        ],
        tools=[TOOL_DECLARATION],
        note="The customer's saved home ZIP code is 92103. Use it as the repair location",
    )
    assert out.function_call.args["location_zip"] == "92103"
    assert out.function_call.args["category"] == "ELECTRICAL"
    assert out.function_call.args["urgency"] == "FLEXIBLE"  # "no rush", not "urgent"


def test_sms_summarizes_and_waits_for_ok(mock_on):
    sms = "The customer is texting by SMS: keep every reply under 300 characters"
    history = [user("toilet keeps running, 92101, today")]
    first = gemini.generate(history, tools=[TOOL_DECLARATION], note=sms)
    assert first.function_call is None and "Reply OK" in first.text
    second = gemini.generate(
        history + [bot(first.text), user("OK")], tools=[TOOL_DECLARATION], note=sms
    )
    assert second.function_call.args["category"] == "PLUMBING"


def test_existing_ticket_is_mentioned_and_no_tool_called(mock_on):
    out = gemini.generate(
        [user("any update?")],
        note="A repair request (#1042) was already created in this conversation",
    )
    assert "#1042" in out.text and out.function_call is None


def test_chinese_replies_when_asked(mock_on):
    out = gemini.generate(
        [user("水龙头漏水")], note="Reply to the user in Simplified Chinese (简体中文)."
    )
    assert out.text.startswith("[模拟 AI]")


# ---------- handyman assistant and translation ----------
def test_handyman_assistant_and_draft(mock_on):
    plan = gemini.generate([user("how should I start?")], system=PRO_PROMPT)
    assert plan.text.startswith("[Mock AI]") and "isolate water" in plan.text
    draft = gemini.generate(
        [user("Write one short, friendly message from me to the customer about this job")],
        system=PRO_PROMPT,
    )
    assert "Mock" not in draft.text and len(draft.text) < 300  # drafts are sent to customers


def test_translation_is_labelled(mock_on):
    assert translate.translate("the pipe is fixed", "zh") == "（模拟翻译）the pipe is fixed"
    assert translate.translate("管子修好了", "en") == "(mock translation) 管子修好了"


def test_without_mock_or_key_translation_is_skipped():
    assert translate.translate("hello", "zh") is None


# ---------- end to end through the API ----------
db = pytest.mark.skipif(
    not os.getenv("DATABASE_URL"), reason="DATABASE_URL not set (needs migrated Postgres)"
)
client = TestClient(app)


def signed_in():
    email = f"{uuid.uuid4().hex[:12]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": "correct-horse-battery"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@db
def test_web_chat_to_ticket_with_the_mock(mock_on):
    h = signed_in()
    r = client.post("/chat/messages", json={"body": "my dishwasher won't drain"}, headers=h)
    assert r.json()["messages"][1]["body"].startswith("[Mock AI]")
    ask = client.post("/chat/request-ticket", headers=h).json()["messages"][1]
    assert ask["ticket"] is None and "ZIP" in ask["body"]
    client.post("/chat/messages", json={"body": "92101, today"}, headers=h)
    msgs = client.get("/chat/messages", headers=h).json()["messages"]
    card = msgs[-1]["ticket"]
    assert card and card["category"] == "APPLIANCE" and card["location_zip"] == "92101"
    assert card["urgency"] == "SAME_DAY"


@db
def test_emergency_rules_still_run_first(mock_on):
    h = signed_in()
    r = client.post("/chat/messages", json={"body": "I smell gas in the kitchen"}, headers=h)
    reply = r.json()["messages"][1]
    assert reply["flag"] == "EMERGENCY" and "Mock" not in reply["body"]


def test_real_mode_still_calls_the_api(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    called = {}

    def fake_post(url, **kw):
        called["url"] = url
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(gemini.httpx, "post", fake_post)
    with pytest.raises(httpx.ConnectError):
        gemini.generate([user("hi")])
    assert "generativelanguage.googleapis.com" in called["url"]
    assert mock.LABEL["en"] == "[Mock AI] "
