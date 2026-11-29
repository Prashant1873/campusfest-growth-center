import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from campusfest.db import PACKAGE_ROOT, PROJECT_ROOT, connect, utc_text


@dataclass(frozen=True)
class Sheet:
    title: str
    table: str
    columns: tuple[str, ...]

    @property
    def key(self) -> str:
        return self.columns[0]


SHEETS = (
    Sheet("Event", "event", ("event_name", "history_start", "history_end", "event_starts_at",
                            "event_ends_at", "timezone", "currency", "fictional")),
    Sheet("Targets", "targets", ("effective_at", "identified_external_people_goal", "registration_goal",
                                 "unique_external_visitors_goal", "marketing_budget_inr", "target_version")),
    Sheet("Campaigns", "campaigns", ("campaign_id", "campaign_name", "channel", "target_audience", "objective",
                                     "owner_name", "owner_id", "created_at", "planned_start_at", "planned_end_at")),
    Sheet("Daily Marketing", "daily_marketing", ("activity_id", "campaign_id", "owner_id", "activity_date",
                                                  "impressions", "clicks", "reported_reach", "landing_page_sessions",
                                                  "registration_starts", "marketing_spend_inr", "platform")),
    Sheet("People", "people", ("person_id", "person_name", "person_type", "first_seen_at", "first_touch_source",
                              "first_campaign_id", "owner_id")),
    Sheet("Interest and Engagement", "interactions", ("interaction_id", "person_id", "campaign_id", "owner_id",
                                                      "occurred_at", "event_type", "detail")),
    Sheet("Registrations", "registrations", ("registration_id", "person_id", "campaign_id", "owner_id",
                                             "registered_at")),
    Sheet("Registration History", "registration_history", ("history_id", "registration_id", "person_id",
                                                          "campaign_id", "owner_id", "effective_at", "status")),
    Sheet("Check-ins", "checkins", ("event_id", "person_id", "registration_id", "campaign_id", "owner_id",
                                    "occurred_at", "result", "verification", "source")),
)

DATE_FIELDS = {"history_start", "history_end", "activity_date"}
INTEGER_FIELDS = {"identified_external_people_goal", "registration_goal", "unique_external_visitors_goal",
                  "marketing_budget_inr", "impressions", "clicks", "reported_reach", "landing_page_sessions",
                  "registration_starts", "marketing_spend_inr"}
OPTIONAL_FIELDS = {("people", "first_campaign_id"), ("checkins", "registration_id"), ("checkins", "campaign_id")}


def find_workbook() -> Path:
    matches = sorted(PROJECT_ROOT.glob("Datasets-*/**/Attendee Dataset.xlsx"))
    if len(matches) != 1:
        raise ValueError("Expected one extracted Attendee Dataset.xlsx. Supply its path with --workbook.")
    return matches[0]


def normalize(sheet: Sheet, column: str, value: object, event_zone: ZoneInfo) -> str | int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if (sheet.table, column) in OPTIONAL_FIELDS:
            return None
        raise ValueError(f"{column} is required")
    if column in DATE_FIELDS:
        day = value.date() if isinstance(value, datetime) else date.fromisoformat(str(value))
        return day.isoformat()
    if column.endswith("_at"):
        timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=event_zone)
        return utc_text(timestamp)
    if column in INTEGER_FIELDS:
        if type(value) not in (int, float) or int(value) != value:
            raise ValueError(f"{column} must be a whole number")
        return int(value)
    if column == "fictional":
        if not isinstance(value, bool):
            raise ValueError("fictional must be a boolean")
        return int(value)
    if not isinstance(value, str):
        raise ValueError(f"{column} must be text")
    return value.strip()


def read_records(workbook, sheet: Sheet, event_zone: ZoneInfo) -> tuple[list[tuple], int]:
    if sheet.title not in workbook:
        raise ValueError(f"Missing workbook sheet {sheet.title!r}.")
    rows = workbook[sheet.title].values
    header = next(rows, ())
    missing = set(sheet.columns) - set(header)
    if missing:
        raise ValueError(f"{sheet.title} is missing columns: {', '.join(sorted(missing))}.")
    if sum(item is not None for item in header) != len(set(header) - {None}):
        raise ValueError(f"{sheet.title} has repeated column names.")
    indexes = [header.index(column) for column in sheet.columns]
    records = []
    seen = {}
    duplicates = 0
    for row_number, cells in enumerate(rows, start=2):
        raw = tuple(cells[:len(header)])
        if not any(value is not None for value in raw):
            continue
        raw += (None,) * (len(header) - len(raw))
        try:
            record = tuple(normalize(sheet, column, raw[index], event_zone)
                           for column, index in zip(sheet.columns, indexes))
        except (ValueError, OverflowError) as error:
            raise ValueError(f"{sheet.title}, row {row_number}: {error}.") from error
        key = record[0]
        if key in seen:
            if raw != seen[key]:
                raise ValueError(f"Conflicting rows for {sheet.title} {sheet.key} {key!r}.")
            duplicates += 1
            continue
        seen[key] = raw
        records.append(record)
    return records, duplicates


def read_workbook(source: bytes) -> tuple[dict, dict]:
    workbook = load_workbook(BytesIO(source), read_only=True, data_only=True)
    try:
        if "Event" not in workbook:
            raise ValueError("Missing workbook sheet 'Event'.")
        rows = workbook["Event"].values
        headers = next(rows, ())
        event_row = next((row for row in rows if any(value is not None for value in row)), ())
        timezone = dict(zip(headers, event_row)).get("timezone")
        if timezone != "Asia/Kolkata":
            raise ValueError("The attendee workbook must specify the Asia/Kolkata timezone.")
        records = {}
        report = {}
        for sheet in SHEETS:
            batch, duplicates = read_records(workbook, sheet, ZoneInfo(timezone))
            records[sheet.table] = batch
            report[sheet.title] = {"imported": len(batch), "duplicates": duplicates}
        if len(records["event"]) != 1:
            raise ValueError("Expected one event in the attendee workbook.")
        _, start, end, opens, closes, _, currency, _ = records["event"][0]
        if start > end or opens > closes or currency != "INR":
            raise ValueError("Event dates or currency are invalid.")
        return records, report
    finally:
        workbook.close()


def seed_workbook(path: Path, database: Path) -> dict:
    source = path.read_bytes()
    checksum = hashlib.sha256(source).hexdigest()
    database.parent.mkdir(parents=True, exist_ok=True)
    with connect(database) as connection:
        connection.executescript((PACKAGE_ROOT / "schema.sql").read_text(encoding="utf-8"))
        existing = connection.execute("SELECT sha256, report FROM imports").fetchone()
        if existing is None:
            records, report = read_workbook(source)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute("SELECT sha256, report FROM imports").fetchone()
            if existing:
                if existing["sha256"] != checksum:
                    raise ValueError("This database already holds a different workbook. Choose a separate --database path.")
                return json.loads(existing["report"])
            for sheet in SHEETS:
                columns = ", ".join(sheet.columns)
                placeholders = ", ".join("?" for _ in sheet.columns)
                connection.executemany(f"INSERT INTO {sheet.table} ({columns}) VALUES ({placeholders})",
                                       records[sheet.table])
            connection.execute("INSERT INTO imports VALUES (1, ?, ?, ?)",
                               (path.name, checksum, json.dumps(report)))
        return report


def is_seeded(database: Path) -> bool:
    if not database.is_file():
        return False
    with connect(database, readonly=True) as connection:
        table = connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'imports'").fetchone()
        return bool(table and connection.execute("SELECT 1 FROM imports").fetchone())
