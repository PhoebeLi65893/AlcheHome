"""Set a password for an account in LOCAL development only (forgot the test password?).

Usage (inside the core-api container):
    python -m scripts.set_password me@example.com "my-new-password"

It signs that account out everywhere, like a real reset. Refuses to run unless APP_ENV=local.
"""

import sys

from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine
from app.passwords import set_new_password


def main() -> None:
    if get_settings().app_env != "local":
        sys.exit("Refusing: this script only runs with APP_ENV=local. Use Forgot password instead.")
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    email, password = sys.argv[1].strip().lower(), sys.argv[2]
    if not 10 <= len(password) <= 128:
        sys.exit("The password must be 10 to 128 characters.")
    with get_engine().begin() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar()
        if user_id is None:
            sys.exit(f"No account with the email {email}.")
        set_new_password(conn, user_id, password)
    print(f"Password set for {email}. Existing sessions were signed out.")


if __name__ == "__main__":
    main()
