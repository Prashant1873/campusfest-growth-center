from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints

from campusfest.db import connect, cutoff_for, cutoff_inclusive

CampaignStatus = Literal["planned", "active", "paused", "complete"]
TaskStatus = Literal["open", "in_progress", "done"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
WholeAmount = Annotated[int, Field(ge=0, le=1_000_000_000)]
RequestKey = Annotated[str, StringConstraints(pattern="^[a-f0-9]{32}$")]
CAMPAIGN_STATES = {"planned": "Planned", "active": "Active", "paused": "Paused", "complete": "Complete"}
TASK_STATES = {"open": "Open", "in_progress": "In progress", "done": "Done"}


def none_if_blank(value):
    return None if value == "" else value


class CampaignEdit(BaseModel):
    owner: ShortText
    status: CampaignStatus
    allocation_inr: Annotated[WholeAmount | None, BeforeValidator(none_if_blank)] = None


class TaskEdit(BaseModel):
    campaign_id: ShortText
    title: Title
    owner: ShortText
    due_date: Annotated[date | None, BeforeValidator(none_if_blank)] = None
    status: TaskStatus = "open"
    notes: Notes = ""


class TaskCreate(TaskEdit):
    request_key: RequestKey


class SpendEdit(BaseModel):
    request_key: RequestKey
    campaign_id: ShortText
    activity_date: date
    marketing_spend_inr: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    note: Notes = ""


class TargetEdit(BaseModel):
    request_key: RequestKey
    effective_date: date
    identified_external_people_goal: WholeAmount
    registration_goal: WholeAmount
    unique_external_visitors_goal: WholeAmount
    marketing_budget_inr: WholeAmount


class ConflictError(ValueError):
    pass


def revision(connection, scenario_id: str | None) -> int:
    row = connection.execute("SELECT revision FROM scenarios WHERE id = ?", (scenario_id,)).fetchone()
    return row["revision"] if row else 0


def current_revision(db: Path, scenario_id: str | None) -> int:
    with connect(db, readonly=True) as connection:
        return revision(connection, scenario_id)


def begin_edit(connection, scenario_id: str) -> None:
    connection.execute("BEGIN IMMEDIATE")
    connection.execute("INSERT OR IGNORE INTO scenarios (id) VALUES (?)", (scenario_id,))


def bump_revision(connection, scenario_id: str) -> None:
    connection.execute("UPDATE scenarios SET revision = revision + 1 WHERE id = ?", (scenario_id,))


def require_campaign(connection, campaign_id: str):
    row = connection.execute("SELECT created_at FROM campaigns WHERE campaign_id = ?", (campaign_id,)).fetchone()
    if row is None:
        raise LookupError("Choose an existing campaign.")
    return row


def require_event_date(connection, day: date) -> ZoneInfo:
    row = connection.execute("SELECT history_start, history_end, timezone FROM event").fetchone()
    if row is None:
        raise LookupError("Import the attendee workbook first.")
    if not row["history_start"] <= day.isoformat() <= row["history_end"]:
        raise ValueError(f"Choose a date from {row['history_start']} through {row['history_end']}.")
    return ZoneInfo(row["timezone"])


def append_record(connection, table: str, scenario_id: str, request_key: str, values: dict) -> int:
    existing = connection.execute(f"SELECT * FROM {table} WHERE scenario_id = ? AND request_key = ?",
                                  (scenario_id, request_key)).fetchone()
    if existing:
        fields = {"create_payload": values["create_payload"]} if table == "tasks" else values
        if any(existing[field] != value for field, value in fields.items()):
            raise ConflictError("This action was already submitted with different values. Reload the page and try again.")
        return existing["id"]
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    cursor = connection.execute(f"INSERT INTO {table} (scenario_id, request_key, {columns}) "
                                f"VALUES (?, ?, {placeholders})", (scenario_id, request_key, *values.values()))
    bump_revision(connection, scenario_id)
    return cursor.lastrowid


def edit_campaign(db: Path, scenario_id: str, campaign_id: str, edit: CampaignEdit) -> None:
    with connect(db) as connection, connection:
        begin_edit(connection, scenario_id)
        require_campaign(connection, campaign_id)
        connection.execute("""
            INSERT INTO scenario_campaigns (scenario_id, campaign_id, owner, status, allocation_inr)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (scenario_id, campaign_id) DO UPDATE SET
                owner = excluded.owner, status = excluded.status, allocation_inr = excluded.allocation_inr
        """, (scenario_id, campaign_id, edit.owner, edit.status, edit.allocation_inr))
        bump_revision(connection, scenario_id)


def create_task(db: Path, scenario_id: str, edit: TaskCreate) -> int:
    values = edit.model_dump(mode="json", exclude={"request_key"})
    values["create_payload"] = edit.model_dump_json(exclude={"request_key"})
    with connect(db) as connection, connection:
        begin_edit(connection, scenario_id)
        require_campaign(connection, edit.campaign_id)
        return append_record(connection, "tasks", scenario_id, edit.request_key, values)


def edit_task(db: Path, scenario_id: str, task_id: int, edit: TaskEdit) -> None:
    with connect(db) as connection, connection:
        begin_edit(connection, scenario_id)
        require_campaign(connection, edit.campaign_id)
        cursor = connection.execute("""
            UPDATE tasks SET campaign_id = ?, title = ?, owner = ?, due_date = ?, status = ?, notes = ?
            WHERE scenario_id = ? AND id = ?
        """, (edit.campaign_id, edit.title, edit.owner, edit.due_date.isoformat() if edit.due_date else None,
              edit.status, edit.notes, scenario_id, task_id))
        if cursor.rowcount != 1:
            raise LookupError("Task was not found in this workspace.")
        bump_revision(connection, scenario_id)


def post_spend(db: Path, scenario_id: str, edit: SpendEdit) -> int:
    if not edit.marketing_spend_inr:
        raise ValueError("Enter a non-zero amount.")
    with connect(db) as connection, connection:
        begin_edit(connection, scenario_id)
        zone = require_event_date(connection, edit.activity_date)
        campaign = require_campaign(connection, edit.campaign_id)
        if campaign["created_at"] >= cutoff_for(edit.activity_date, zone):
            raise ValueError("This campaign did not exist on the posting date.")
        return append_record(connection, "spend_adjustments", scenario_id, edit.request_key,
                             edit.model_dump(mode="json", exclude={"request_key"}))


def revise_targets(db: Path, scenario_id: str, edit: TargetEdit) -> int:
    with connect(db) as connection, connection:
        begin_edit(connection, scenario_id)
        zone = require_event_date(connection, edit.effective_date)
        values = edit.model_dump(exclude={"request_key", "effective_date"})
        values.update(effective_at=cutoff_inclusive(edit.effective_date, zone), target_version="Scenario target revision")
        return append_record(connection, "scenario_targets", scenario_id, edit.request_key, values)


def list_tasks(connection, scenario_id: str, campaign_id: str | None = None, *, open_only: bool = False):
    rows = connection.execute("""
        SELECT t.id, t.title, t.owner, t.due_date, t.status, t.notes, t.campaign_id, c.campaign_name
        FROM tasks t JOIN campaigns c USING (campaign_id)
        WHERE t.scenario_id = ? AND (? IS NULL OR t.campaign_id = ?)
          AND (NOT ? OR t.status <> 'done')
        ORDER BY t.status = 'done', t.due_date IS NULL, t.due_date, t.id DESC
    """, (scenario_id, campaign_id, campaign_id, open_only))
    return [dict(row) for row in rows]


def workspace_records(db: Path, scenario_id: str) -> dict:
    with connect(db, readonly=True) as connection, connection:
        connection.execute("BEGIN")
        zone = ZoneInfo(connection.execute("SELECT timezone FROM event").fetchone()["timezone"])
        spend = connection.execute("""
            SELECT s.activity_date, s.marketing_spend_inr, s.note, c.campaign_name
            FROM spend_adjustments s JOIN campaigns c USING (campaign_id)
            WHERE s.scenario_id = ? ORDER BY s.activity_date DESC, s.id DESC
        """, (scenario_id,)).fetchall()
        targets = connection.execute("""
            SELECT effective_at, unique_external_visitors_goal, marketing_budget_inr
            FROM scenario_targets WHERE scenario_id = ? ORDER BY effective_at DESC, id DESC
        """, (scenario_id,)).fetchall()
        return {
            "tasks": list_tasks(connection, scenario_id),
            "spend_history": spend,
            "target_history": [dict(row, effective_date=datetime.fromisoformat(row["effective_at"]).astimezone(zone).date())
                               for row in targets],
        }
