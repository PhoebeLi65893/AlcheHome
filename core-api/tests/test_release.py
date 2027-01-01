"""Checks for the pieces the release pipeline (T13-3) relies on."""

import os
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app

REPO = Path(__file__).resolve().parents[2]
client = TestClient(app)


def test_extra_web_origins_are_allowed_besides_the_main_one(monkeypatch):
    monkeypatch.setenv("WEB_BASE_URL", "https://web.example.run.app/")
    monkeypatch.setenv("CORS_ORIGINS", "https://test.alchehome.example, https://b.example/ ,")
    assert get_settings().cors_origins == [
        "https://web.example.run.app",
        "https://test.alchehome.example",
        "https://b.example",
    ]
    monkeypatch.delenv("CORS_ORIGINS")
    assert get_settings().cors_origins == ["https://web.example.run.app"]


def test_test_mode_is_off_unless_asked_for(monkeypatch):
    monkeypatch.delenv("TEST_MODE", raising=False)
    assert get_settings().test_mode is False
    monkeypatch.setenv("TEST_MODE", "true")
    assert get_settings().test_mode is True


def test_health_reports_the_cloud_run_revision(monkeypatch):
    monkeypatch.setenv("K_REVISION", "alche-dev-core-api-rabc123")
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["revision"] == "alche-dev-core-api-rabc123"


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL not set")
def test_verification_codes_are_returned_only_locally_or_in_test_mode(monkeypatch):
    import random

    from app.security import create_access_token
    from tests.test_dispatch import new_user  # noqa: F401  (helper only)

    class W:  # a tiny stand-in for the `world` fixture's user list
        users: list = []

    w = W()
    w.users = []
    from sqlalchemy import text

    from app.db import get_engine

    try:
        uid = new_user(w, "CUSTOMER")
        h = {"Authorization": f"Bearer {create_access_token(str(uid), 'CUSTOMER')}"}
        monkeypatch.setenv("JWT_SECRET", "x" * 40)
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.delenv("TEST_MODE", raising=False)
        number = "+1619" + str(random.randint(5000000, 9999999))
        h = {"Authorization": f"Bearer {create_access_token(str(uid), 'CUSTOMER')}"}
        hidden = client.post("/me/profile/phone", json={"phone": number}, headers=h)
        assert hidden.status_code == 200 and hidden.json()["dev_code"] is None
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM phone_verifications WHERE user_id = :u"), {"u": uid})
        monkeypatch.setenv("TEST_MODE", "true")
        shown = client.post("/me/profile/phone", json={"phone": number}, headers=h)
        assert shown.status_code == 200 and re.fullmatch(r"\d{6}", shown.json()["dev_code"])
    finally:
        with get_engine().begin() as c:
            c.execute(
                text("DELETE FROM users WHERE id = ANY(CAST(:i AS uuid[]))"),
                {"i": [str(u) for u in w.users]},
            )


# ---------- the web pages are deployable as static files ----------
@pytest.mark.parametrize("page", ["index.html", "handyman.html", "admin.html"])
def test_pages_load_config_before_their_own_script(page):
    html = (REPO / "web" / page).read_text(encoding="utf-8")
    config = html.index('src="config.js')
    assert config < html.index("const API = window.API_BASE")
    assert config < html.index('src="i18n.js')


def test_default_config_points_at_the_local_api():
    cfg = (REPO / "web" / "config.js").read_text(encoding="utf-8")
    assert "window.API_BASE = 'http://localhost:8000'" in cfg


def test_web_image_files_exist():
    for name in ["Dockerfile", "docker/default.conf.template", "docker/40-config.sh"]:
        assert (REPO / "web" / name).is_file(), name
    template = (REPO / "web" / "docker" / "default.conf.template").read_text(encoding="utf-8")
    assert "listen ${PORT};" in template and "/healthz" in template


@pytest.mark.skipif(
    subprocess.run(["bash", "-c", "true"], capture_output=True).returncode != 0,
    reason="bash not available",
)
def test_release_script_is_valid_bash_and_stops_before_deploying_without_settings():
    script = REPO / "deploy" / "release.sh"
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    run = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, env={"PATH": os.environ["PATH"]}
    )
    assert run.returncode != 0 and "PROJECT_ID" in run.stderr


# ---------- limits for the public test deployment ----------
def test_signup_login_and_chat_are_limited_outside_local_development(monkeypatch):
    from app import ratelimit

    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    ratelimit.reset()
    codes = []
    for _ in range(62):
        r = client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password-1"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        )
        codes.append(r.status_code)
    assert codes.count(401) == 60 and codes[-1] == 429
    assert "Retry-After" in r.headers
    # Another client address has its own allowance.
    other = client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": "wrong-password-1"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert other.status_code == 401
    ratelimit.reset()


def test_limits_are_off_for_local_development(monkeypatch):
    from app import ratelimit

    monkeypatch.setenv("APP_ENV", "local")
    ratelimit.reset()
    statuses = {
        client.post(
            "/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"}
        ).status_code
        for _ in range(70)
    }
    assert statuses == {401}


def test_pages_report_an_unreachable_api_instead_of_doing_nothing():
    for page in ["index.html", "handyman.html", "admin.html"]:
        html = (REPO / "web" / page).read_text(encoding="utf-8")
        assert "Cannot reach the server" in html, page


def test_customer_page_has_a_list_of_all_requests():
    html = (REPO / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="paneRequests"' in html and "authed('/tickets')" in html


# ---------- the Muse look (T13-4): one shared theme, no colors scattered in pages ----------
OLD_HEX = ["#2b5c8f", "#f8f9fa", "#2c3e50", "#64748b", "#cbd5e1", "#e2e8f0", "#e8edf3", "#f1f5f9"]


def test_theme_defines_the_muse_colors_and_shapes():
    css = (REPO / "web" / "theme.css").read_text(encoding="utf-8")
    for token in [
        "--primary: #0064d4",
        "--bg: #fcfcfc",
        "--text: #111112",
        "--surface: #f3f4f5",
        "--field: rgba(0, 0, 0, 0.05)",
        "--r-field: 20px",
        "--r-pill: 999px",
    ]:
        assert token in css, token


@pytest.mark.parametrize("page", ["index.html", "handyman.html", "admin.html"])
def test_pages_load_the_theme_after_their_own_styles(page):
    html = (REPO / "web" / page).read_text(encoding="utf-8")
    style_end = html.index("</style>")
    assert html.index('href="theme.css') > style_end
    head = html[: html.index("</head>")]
    for old in OLD_HEX:
        assert old not in head.lower(), f"{page} still has {old}"


def test_shared_files_use_theme_colors():
    for name in ["messages.css", "i18n.js"]:
        text = (REPO / "web" / name).read_text(encoding="utf-8").lower()
        for old in OLD_HEX:
            assert old not in text, f"{name} still has {old}"


def test_web_image_ships_the_theme():
    dockerfile = (REPO / "web" / "Dockerfile").read_text(encoding="utf-8")
    assert "*.css" in dockerfile


def test_navigation_is_an_icon_rail_on_the_left():
    css = (REPO / "web" / "theme.css").read_text(encoding="utf-8")
    rail = css[css.index(".tabs {") : css.index(".tab {")]
    assert "position: fixed" in rail and "left: 0" in rail and "flex-direction: column" in rail
    for tab in [
        "tabChat",
        "tabMsgs",
        "tabRequests",
        "tabProfile",
        "tabJobs",
        "tabAi",
        "tabTickets",
        "tabHandymen",
    ]:
        assert f"#{tab}::before" in css, tab
    i18n = (REPO / "web" / "i18n.js").read_text(encoding="utf-8")
    assert "aria-label" in i18n  # the words stay available as labels and tooltips


def test_navigation_is_hidden_until_the_menu_button_is_pressed():
    web = REPO / "web"
    css = (web / "theme.css").read_text(encoding="utf-8")
    rail = css[css.index(".tabs {") : css.index(".tab {")]
    assert "visibility: hidden" in rail and ".menu-open .tabs {" in rail
    assert "#menuBtn {" in rail and "#msgBadge:not(.hide)) #menuBtn::after" in rail
    js = (web / "menu.js").read_text(encoding="utf-8")
    assert "aria-expanded" in js and "Escape" in js
    assert "'Menu': '菜单'" in (web / "i18n.js").read_text(encoding="utf-8")
    for page in ["index.html", "handyman.html", "admin.html"]:
        html = (web / page).read_text(encoding="utf-8")
        assert html.index('src="i18n.js') < html.index('src="menu.js'), page


@pytest.mark.parametrize(
    ("page", "ids"),
    [
        ("index.html", ["create", "newRequest", "logoutBtn"]),
        ("handyman.html", ["logoutBtn"]),
        ("admin.html", ["logoutBtn"]),
    ],
)
def test_actions_live_in_the_rail_and_the_developer_profile_block_is_gone(page, ids):
    html = (REPO / "web" / page).read_text(encoding="utf-8")
    rail = html[
        html.index('<div class="tabs">') : html.index("</div>", html.index('<div class="tabs">'))
    ]
    for i in ids:
        assert f'id="{i}"' in rail, (page, i)
    assert "Profile (GET /me)" not in html and "Refresh token" not in html.split("<script")[0]


def test_chat_opens_with_a_greeting_and_the_input_sits_at_the_bottom():
    html = (REPO / "web" / "index.html").read_text(encoding="utf-8")
    assert '<body class="chat-layout">' in html
    assert 'id="who"' not in html  # the user name is no longer shown
    assert "function greeting()" in html and "addBubble(greeting())" in html
    css = (REPO / "web" / "theme.css").read_text(encoding="utf-8")
    assert "body.chat-layout #chat {" in css and "body.chat-layout #composer {" in css
    zh = (REPO / "web" / "i18n.js").read_text(encoding="utf-8")
    assert "你想改善或修理家里的哪些地方" in zh


def test_assistant_formatting_never_builds_html_from_text():
    web = REPO / "web"
    js = (web / "format.js").read_text(encoding="utf-8")
    for unsafe in ["innerHTML", "insertAdjacentHTML", "document.write", "DOMParser"]:
        assert unsafe not in js, unsafe
    html = (web / "index.html").read_text(encoding="utf-8")
    assert "format.js" in html and "m.sender === 'BOT'" in html
    assert "AlcheFormat.render(d, m.body)" in html


def test_greeting_uses_the_customers_name():
    html = (REPO / "web" / "index.html").read_text(encoding="utf-8")
    assert "Hi {name}! I am your Alche Home assistant" in html
    assert "display_name" in html[html.index("const nameFrom") : html.index("function greeting")]
    zh = (REPO / "web" / "i18n.js").read_text(encoding="utf-8")
    assert "你好，{name}！" in zh


def test_page_titles_are_the_short_brand_ready_for_a_logo():
    expected = {"index.html": "Alche", "handyman.html": "Alche Pro", "admin.html": "Alche Ops"}
    for page, name in expected.items():
        html = (REPO / "web" / page).read_text(encoding="utf-8")
        h1 = html[html.index('<h1 class="brand">') : html.index("</h1>")]
        assert '<span class="brand-name">Alche</span>' in h1, page
        assert 'class="logo"' in h1 and "<svg" in h1, page  # the mark sits next to the name
        assert f"<title>{name}</title>" in html, page
        assert 'rel="icon"' in html and "logo.svg" in html, page
        assert 'rel="apple-touch-icon" href="apple-touch-icon.png?v=3"' in html, page


def test_logo_and_wordmark_font_are_shipped_with_the_web_image():
    web = REPO / "web"
    assert (web / "logo.svg").read_text(encoding="utf-8").startswith("<svg")
    assert (web / "fonts" / "alche-wordmark.woff2").stat().st_size > 5_000
    assert (web / "fonts" / "OFL-Alche-Wordmark.txt").is_file()  # the font's license
    dockerfile = (web / "Dockerfile").read_text(encoding="utf-8")
    assert "*.svg" in dockerfile and "fonts" in dockerfile
    assert "*.png" in dockerfile  # the phone home-screen icon
    assert (web / "apple-touch-icon.png").read_bytes().startswith(b"\x89PNG")
    css = (web / "theme.css").read_text(encoding="utf-8")
    assert 'font-family: "Alche Wordmark"' in css and "fonts/alche-wordmark.woff2" in css
