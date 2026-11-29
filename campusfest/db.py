import os
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent


def database_path() -> Path:
    return Path(os.environ.get("DATABASE_PATH", PROJECT_ROOT / "data" / "campusfest.sqlite3"))


@contextmanager
def connect(path: Path, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
    location = f"{path.resolve().as_uri()}?mode=ro" if readonly else str(path)
    connection = sqlite3.connect(location, uri=readonly, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    finally:
        connection.close()


def utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def cutoff_for(day: date, zone: ZoneInfo) -> str:
    return utc_text(datetime.combine(day + timedelta(days=1), time.min, zone))


def cutoff_inclusive(day: date, zone: ZoneInfo) -> str:
    next_midnight = datetime.combine(day + timedelta(days=1), time.min, zone)
    return utc_text(next_midnight - timedelta(microseconds=1))


def prepare_workspace(path: Path) -> str:
    configured = os.environ.get("SESSION_SECRET")
    if not path.is_file():
        return configured or secrets.token_hex(32)
    with connect(path) as connection, connection:
        connection.executescript((PACKAGE_ROOT / "schema.sql").read_text(encoding="utf-8"))
        if configured:
            return configured
        connection.execute("INSERT OR IGNORE INTO app_settings VALUES ('session_secret', ?)",
                           (secrets.token_hex(32),))
        return connection.execute("SELECT value FROM app_settings WHERE name = 'session_secret'").fetchone()[0]
