"""Create or re-password the DML-only `labaid_app` role the web service connects as.

The container runs this at every start, right after migrations and while the
owner credentials are still in the environment (see the Dockerfile CMD):

- DATABASE_URL_MIGRATE: the database owner (bound by render.yaml). Used to run
  the SQL below. When it isn't set (local Docker Compose), this does nothing.
- DATABASE_URL: the labaid_app connection string entered in the Render
  dashboard. The role gets the password in this URL, so creating or rotating
  the role is: set DATABASE_URL, then redeploy.

Until DATABASE_URL names labaid_app, this prints a warning and changes nothing,
so the app keeps working on the owner connection while the switch is made.

labaid_app can read and write rows but cannot create, alter or drop tables.
Migrations keep running as the owner, so every table keeps a single owner that
later migrations can alter. Safe to re-run.
"""
import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError

APP_ROLE = "labaid_app"

GRANTS = [
    f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}",
    f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}",
    # Default privileges cover tables later migrations create. They apply to
    # objects created by the role running this, which is the migration owner.
    f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}",
    f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}",
]


def main() -> int:
    owner_url = os.environ.get("DATABASE_URL_MIGRATE")
    if not owner_url:
        return 0
    app_url = make_url(os.environ["DATABASE_URL"])
    if app_url.username != APP_ROLE or not app_url.password:
        print(f"WARNING: the app is connecting as the database owner. Set DATABASE_URL to a {APP_ROLE} "
              "connection string to switch to the DML-only role (docs/DATABASE_SECURITY.md).")
        return 0

    # Only send the password when it doesn't already work, so it isn't
    # re-sent (and possibly logged by Postgres) on every restart.
    password_ok = _can_connect(app_url)

    owner = create_engine(owner_url)
    try:
        with owner.begin() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}).scalar()
            if not exists:
                conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN"))
            if not password_ok:
                # Build the statement server-side so the password is quoted by format(%L).
                alter = conn.execute(
                    text("SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :r, :p)"),
                    {"r": APP_ROLE, "p": app_url.password},
                ).scalar()
                conn.execute(text(alter))
            database = conn.execute(text("SELECT current_database()")).scalar()
            conn.execute(text(f'GRANT CONNECT ON DATABASE "{database}" TO {APP_ROLE}'))
            for statement in GRANTS:
                conn.execute(text(statement))
    except SQLAlchemyError as error:
        # SQLAlchemy errors quote the failing statement, which can hold the
        # password, so report only the error class and SQLSTATE.
        cause = getattr(error, "orig", None) or error
        print(f"ERROR: setting up {APP_ROLE} failed ({type(cause).__name__}, "
              f"SQLSTATE {getattr(cause, 'pgcode', None)}).")
        return 1
    finally:
        owner.dispose()

    if not _can_connect(app_url):
        print(f"ERROR: {APP_ROLE} still can't connect with DATABASE_URL.")
        return 1
    print(f"{APP_ROLE} {'ready' if exists else 'created'}; it can connect with DATABASE_URL.")
    return 0


def _can_connect(url: URL) -> bool:
    """Return True if `url` can open a connection (the password is right)."""
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
