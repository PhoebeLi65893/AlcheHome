import os
from dataclasses import dataclass, field

DEV_JWT_SECRET = "dev-only-secret-change-me-dev-only-secret"


@dataclass(frozen=True)
class Settings:
    app_env: str
    jwt_secret: str
    access_ttl_min: int
    refresh_ttl_days: int
    api_base_url: str
    web_base_url: str
    cors_origins: list[str] = field(default_factory=list)
    google_client_id: str = ""
    google_client_secret: str = ""
    facebook_app_id: str = ""
    facebook_app_secret: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_timeout_s: float = 60.0
    gemini_mock: bool = False
    media_backend: str = "local"
    media_dir: str = "./media-data"
    media_bucket: str = ""
    max_upload_bytes: int = 10 * 1024 * 1024
    public_base_url: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_messaging_service_sid: str = ""
    dispatch_auto: bool = False
    dispatch_timeout_s: float = 0.0
    test_mode: bool = False
    email_backend: str = "log"
    email_from: str = "Alche Home <no-reply@localhost>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True

    @property
    def mock_ai(self) -> bool:
        """GEMINI_MOCK: canned answers instead of Gemini. Local development / TEST_MODE only."""
        return self.gemini_mock and (self.app_env == "local" or self.test_mode)

    @property
    def ai_available(self) -> bool:
        """Whether the assistant features can run (real Gemini key, or the local mock)."""
        return self.mock_ai or bool(self.gemini_api_key)


def _extra_origins() -> list[str]:
    """More allowed web origins (comma separated), for example a custom domain."""
    raw = os.getenv("CORS_ORIGINS") or ""
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def get_settings() -> Settings:
    env = os.getenv("APP_ENV", "local")
    secret = os.getenv("JWT_SECRET") or ""
    if not secret:
        if env != "local":
            raise RuntimeError("JWT_SECRET must be set when APP_ENV is not 'local'")
        secret = DEV_JWT_SECRET
    web = (os.getenv("WEB_BASE_URL") or "http://localhost:3000").rstrip("/")
    return Settings(
        app_env=env,
        jwt_secret=secret,
        access_ttl_min=int(os.getenv("ACCESS_TTL_MIN") or 15),
        refresh_ttl_days=int(os.getenv("REFRESH_TTL_DAYS") or 30),
        api_base_url=(os.getenv("API_BASE_URL") or "http://localhost:8000").rstrip("/"),
        web_base_url=web,
        cors_origins=[web] + _extra_origins(),
        google_client_id=os.getenv("GOOGLE_CLIENT_ID") or "",
        google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET") or "",
        facebook_app_id=os.getenv("FACEBOOK_APP_ID") or "",
        facebook_app_secret=os.getenv("FACEBOOK_APP_SECRET") or "",
        gemini_api_key=os.getenv("GEMINI_API_KEY") or "",
        gemini_model=os.getenv("GEMINI_MODEL") or "gemini-3.8-flash",
        gemini_timeout_s=float(os.getenv("GEMINI_TIMEOUT_S") or 60),
        gemini_mock=(os.getenv("GEMINI_MOCK") or "").lower() in {"1", "true", "yes"},
        media_backend=(os.getenv("MEDIA_BACKEND") or "local").lower(),
        media_dir=os.getenv("MEDIA_DIR") or "./media-data",
        media_bucket=os.getenv("MEDIA_BUCKET") or "",
        max_upload_bytes=int(os.getenv("MAX_UPLOAD_BYTES") or 10 * 1024 * 1024),
        public_base_url=(os.getenv("PUBLIC_BASE_URL") or "").rstrip("/"),
        twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID") or "",
        twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN") or "",
        twilio_from_number=os.getenv("TWILIO_FROM_NUMBER") or "",
        twilio_messaging_service_sid=os.getenv("TWILIO_MESSAGING_SERVICE_SID") or "",
        dispatch_auto=(os.getenv("DISPATCH_AUTO") or "").lower() in {"1", "true", "yes"},
        dispatch_timeout_s=float(os.getenv("DISPATCH_TIMEOUT_S") or 0),
        test_mode=(os.getenv("TEST_MODE") or "").lower() in {"1", "true", "yes"},
        email_backend=(os.getenv("EMAIL_BACKEND") or "log").lower(),
        email_from=os.getenv("EMAIL_FROM") or "Alche Home <no-reply@localhost>",
        smtp_host=os.getenv("SMTP_HOST") or "",
        smtp_port=int(os.getenv("SMTP_PORT") or 587),
        smtp_user=os.getenv("SMTP_USER") or "",
        smtp_password=os.getenv("SMTP_PASSWORD") or "",
        smtp_starttls=(os.getenv("SMTP_STARTTLS") or "true").lower() not in {"0", "false", "no"},
    )
