from dataclasses import dataclass, fields
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from campusfest.db import connect, cutoff_for
from campusfest.workspace import revision

COHORT_SQL = """
WITH external AS (
    SELECT person_id, first_campaign_id FROM people
    WHERE person_type = 'external' AND first_seen_at < :cutoff
), started AS (
    SELECT DISTINCT i.person_id FROM interactions i JOIN external p USING (person_id)
    WHERE i.event_type = 'registration_start' AND i.occurred_at < :cutoff
), eligible_registrations AS (
    SELECT r.registration_id, r.person_id FROM registrations r JOIN external p USING (person_id)
    WHERE r.registered_at < :cutoff
), versions AS (
    SELECT r.person_id, h.status,
           ROW_NUMBER() OVER (PARTITION BY h.registration_id ORDER BY h.effective_at DESC, h.history_id DESC) AS position
    FROM registration_history h JOIN eligible_registrations r USING (registration_id)
    WHERE h.effective_at < :cutoff
), status_counts AS (
    SELECT person_id, SUM(status = 'interested') AS interested, SUM(status = 'confirmed') AS confirmed,
           SUM(status = 'cancelled') AS cancelled, SUM(status = 'waitlisted') AS waitlisted
    FROM versions WHERE position = 1 GROUP BY person_id
), registered AS (
    SELECT DISTINCT person_id FROM eligible_registrations
), verified AS (
    SELECT DISTINCT c.person_id FROM checkins c JOIN external p USING (person_id)
    WHERE c.result = 'admitted' AND c.verification = 'verified'
      AND c.occurred_at BETWEEN :opens AND :closes AND c.occurred_at < :cutoff
)
SELECT p.first_campaign_id AS campaign_id,
       COUNT(*) AS identified, SUM(p.first_campaign_id IS NOT NULL) AS campaign_identified,
       COUNT(s.person_id) AS form_starters, COUNT(r.person_id) AS registrants,
       SUM(COALESCE(st.confirmed, 0) > 0) AS confirmed_people,
       COUNT(v.person_id) AS visitors,
       SUM(v.person_id IS NOT NULL AND r.person_id IS NOT NULL) AS registered_visitors,
       SUM(v.person_id IS NOT NULL AND r.person_id IS NULL) AS walk_ins,
       SUM(COALESCE(st.confirmed, 0)) AS confirmed,
       SUM(COALESCE(st.cancelled, 0)) AS cancelled,
       SUM(COALESCE(st.waitlisted, 0)) AS waitlisted,
       SUM(COALESCE(st.interested, 0)) AS interested
FROM external p LEFT JOIN started s USING (person_id)
LEFT JOIN registered r USING (person_id) LEFT JOIN verified v USING (person_id)
LEFT JOIN status_counts st USING (person_id)
GROUP BY p.first_campaign_id
"""

ACTIVITY_SQL = """
WITH activity AS (
    SELECT campaign_id, impressions, clicks, landing_page_sessions, registration_starts, marketing_spend_inr
    FROM daily_marketing WHERE activity_date <= :as_of
    UNION ALL
    SELECT campaign_id, 0, 0, 0, 0, marketing_spend_inr FROM spend_adjustments
    WHERE scenario_id = :scenario_id AND activity_date <= :as_of
)
SELECT campaign_id, SUM(impressions) AS impressions, SUM(clicks) AS clicks,
       SUM(landing_page_sessions) AS sessions, SUM(registration_starts) AS platform_form_starts,
       SUM(marketing_spend_inr) AS net_spend,
       SUM(MAX(0, marketing_spend_inr)) AS debits,
       SUM(-MIN(0, marketing_spend_inr)) AS credits
FROM activity GROUP BY campaign_id
"""

TARGET_SQL = """
SELECT * FROM (
    SELECT effective_at, identified_external_people_goal, registration_goal, unique_external_visitors_goal,
           marketing_budget_inr, target_version, 0 AS position
    FROM targets WHERE effective_at < :cutoff
    UNION ALL
    SELECT effective_at, identified_external_people_goal, registration_goal, unique_external_visitors_goal,
           marketing_budget_inr, target_version, id AS position
    FROM scenario_targets WHERE scenario_id = :scenario_id AND effective_at < :cutoff
)
ORDER BY effective_at DESC, position DESC LIMIT 1
"""

ADMISSIONS_SQL = """
SELECT c.person_id, c.occurred_at
FROM checkins c JOIN people p USING (person_id)
WHERE p.person_type = 'external' AND p.first_seen_at < :cutoff
  AND (:campaign_id IS NULL OR p.first_campaign_id = :campaign_id)
  AND c.result = 'admitted' AND c.verification = 'verified'
  AND c.occurred_at BETWEEN :opens AND :closes AND c.occurred_at < :cutoff
ORDER BY c.occurred_at
"""


@dataclass(frozen=True)
class Funnel:
    identified: int = 0
    campaign_identified: int = 0
    form_starters: int = 0
    registrants: int = 0
    confirmed_people: int = 0
    visitors: int = 0
    registered_visitors: int = 0
    walk_ins: int = 0
    confirmed: int = 0
    cancelled: int = 0
    waitlisted: int = 0
    interested: int = 0


@dataclass(frozen=True)
class Activity:
    impressions: int = 0
    clicks: int = 0
    sessions: int = 0
    platform_form_starts: int = 0
    net_spend: int = 0
    debits: int = 0
    credits: int = 0


@dataclass(frozen=True)
class Campaign:
    id: str
    name: str
    channel: str
    audience: str
    owner: str
    status: str
    allocation_inr: int | None
    planned_start: date
    planned_end: date
    funnel: Funnel
    activity: Activity
    registration_rate: float | None
    show_up_rate: float | None
    cost_per_visitor: float | None


@dataclass(frozen=True)
class Target:
    label: str
    effective_date: date
    identified_people: int
    registrants: int
    visitors: int
    budget: int


@dataclass(frozen=True)
class AttendanceDay:
    day: date
    daily_visitors: int
    first_time_visitors: int
    cumulative_visitors: int


@dataclass(frozen=True)
class Forecast:
    confirmed_people: int
    assumed_show_up: float
    assumed_walk_ins: int
    projected_visitors: int


@dataclass(frozen=True)
class Snapshot:
    name: str
    timezone: str
    history_start: date
    history_end: date
    event_start: date
    event_end: date
    as_of: date
    mode: str
    scenario_revision: int
    selected_campaign: Campaign | None
    funnel: Funnel
    activity: Activity
    campaigns: list[Campaign]
    target: Target | None
    remaining_budget: int | None
    attendance: list[AttendanceDay]
    forecast: Forecast | None
    sources: dict[str, list[str]]


SOURCES = {
    "funnel": ["People", "Interest and Engagement", "Registrations", "Registration History"],
    "attendance": ["Event", "People", "Check-ins", "Registrations"],
    "activity": ["Daily Marketing"],
    "campaigns": ["Campaigns", "People", "Registrations", "Check-ins", "Daily Marketing"],
    "target": ["Targets"],
    "forecast": ["Registration History"],
}


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def aggregate(model, rows):
    return model(**{field.name: sum(getattr(row, field.name) for row in rows) for field in fields(model)})


def daily_attendance(rows, zone: ZoneInfo) -> list[AttendanceDay]:
    daily = {}
    for row in rows:
        when = datetime.fromisoformat(row["occurred_at"]).astimezone(zone).date()
        daily.setdefault(when, set()).add(row["person_id"])
    days = []
    seen = set()
    for day, people in daily.items():
        new_people = len(people - seen)
        seen.update(people)
        days.append(AttendanceDay(day, len(people), new_people, len(seen)))
    return days


def get_snapshot(database: Path, as_of: date | None = None, campaign_id: str | None = None, *,
                 show_up: float = 0.77, walk_ins: int = 100, scenario_id: str | None = None) -> Snapshot:
    with connect(database, readonly=True) as connection, connection:
        connection.execute("BEGIN")
        event = connection.execute("SELECT * FROM event").fetchone()
        if event is None:
            raise LookupError("The attendee dataset has not been imported.")
        history_start = date.fromisoformat(event["history_start"])
        history_end = date.fromisoformat(event["history_end"])
        day = as_of or history_end
        if not history_start <= day <= history_end:
            raise ValueError(f"Select a date between {history_start.isoformat()} and {history_end.isoformat()}.")
        zone = ZoneInfo(event["timezone"])
        cutoff = cutoff_for(day, zone)
        params = {"cutoff": cutoff, "as_of": day.isoformat(), "campaign_id": campaign_id, "scenario_id": scenario_id,
                  "opens": event["event_starts_at"], "closes": event["event_ends_at"]}
        campaign_rows = connection.execute("""
            SELECT c.*, COALESCE(e.owner, c.owner_name) AS resolved_owner,
                   COALESCE(e.status, CASE WHEN c.planned_end_at < :cutoff THEN 'complete'
                                           WHEN c.planned_start_at >= :cutoff THEN 'planned'
                                           ELSE 'active' END) AS resolved_status,
                   e.allocation_inr
            FROM campaigns c LEFT JOIN scenario_campaigns e
              ON e.campaign_id = c.campaign_id AND e.scenario_id = :scenario_id
            WHERE c.created_at < :cutoff ORDER BY c.campaign_name
        """, params).fetchall()
        if campaign_id and all(row["campaign_id"] != campaign_id for row in campaign_rows):
            raise ValueError("That campaign does not exist at the selected date.")
        cohorts = {row["campaign_id"]: Funnel(**{key: row[key] for key in row.keys() if key != "campaign_id"})
                   for row in connection.execute(COHORT_SQL, params)}
        activity = {row["campaign_id"]: Activity(**{key: row[key] for key in row.keys() if key != "campaign_id"})
                    for row in connection.execute(ACTIVITY_SQL, params)}
        target_row = connection.execute(TARGET_SQL, params).fetchone()
        attendance = daily_attendance(connection.execute(ADMISSIONS_SQL, params), zone)
        scenario_revision = revision(connection, scenario_id)

    campaigns = []
    for row in campaign_rows:
        key = row["campaign_id"]
        people = cohorts.get(key, Funnel())
        spend = activity.get(key, Activity())
        campaigns.append(Campaign(
            key, row["campaign_name"], row["channel"], row["target_audience"], row["resolved_owner"],
            row["resolved_status"], row["allocation_inr"],
            datetime.fromisoformat(row["planned_start_at"]).astimezone(zone).date(),
            datetime.fromisoformat(row["planned_end_at"]).astimezone(zone).date(),
            people, spend, ratio(people.registrants, people.identified),
            ratio(people.registered_visitors, people.registrants), ratio(spend.net_spend, people.visitors),
        ))
    campaigns.sort(key=lambda item: (-item.funnel.visitors, item.name))
    selected = next((item for item in campaigns if item.id == campaign_id), None)
    total_activity = aggregate(Activity, list(activity.values()))
    funnel = selected.funnel if selected else aggregate(Funnel, list(cohorts.values()))
    target = None
    if target_row:
        target = Target(
            target_row["target_version"], datetime.fromisoformat(target_row["effective_at"]).astimezone(zone).date(),
            target_row["identified_external_people_goal"], target_row["registration_goal"],
            target_row["unique_external_visitors_goal"], target_row["marketing_budget_inr"],
        )
    start = datetime.fromisoformat(event["event_starts_at"]).astimezone(zone).date()
    end = datetime.fromisoformat(event["event_ends_at"]).astimezone(zone).date()
    forecast = None
    if day < start:
        assumed_walk_ins = 0 if selected else walk_ins
        forecast = Forecast(funnel.confirmed_people, show_up, assumed_walk_ins,
                            round(funnel.confirmed_people * show_up) + assumed_walk_ins)
    return Snapshot(
        event["event_name"], event["timezone"], history_start, history_end, start, end, day,
        "scenario" if scenario_id else "replay", scenario_revision, selected,
        funnel, selected.activity if selected else total_activity, campaigns, target,
        target.budget - total_activity.net_spend if target else None, attendance, forecast, SOURCES,
    )
