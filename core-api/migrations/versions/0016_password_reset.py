"""password reset: single-use reset links, and when the password last changed

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"

STATEMENTS = [
    """CREATE TABLE password_resets (
        token_hash TEXT PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ
    )""",
    "CREATE INDEX idx_password_resets_user ON password_resets (user_id, created_at)",
    # Access tokens issued before this moment stop working (sign out everywhere).
    "ALTER TABLE users ADD COLUMN password_changed_at TIMESTAMPTZ",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS password_changed_at")
    op.execute("DROP TABLE IF EXISTS password_resets")
