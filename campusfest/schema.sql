CREATE TABLE IF NOT EXISTS event (
    event_name TEXT PRIMARY KEY,
    history_start TEXT NOT NULL,
    history_end TEXT NOT NULL,
    event_starts_at TEXT NOT NULL,
    event_ends_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    currency TEXT NOT NULL,
    fictional INTEGER NOT NULL CHECK (fictional IN (0, 1))
);

CREATE TABLE IF NOT EXISTS targets (
    effective_at TEXT PRIMARY KEY,
    identified_external_people_goal INTEGER NOT NULL CHECK (identified_external_people_goal >= 0),
    registration_goal INTEGER NOT NULL CHECK (registration_goal >= 0),
    unique_external_visitors_goal INTEGER NOT NULL CHECK (unique_external_visitors_goal >= 0),
    marketing_budget_inr INTEGER NOT NULL CHECK (marketing_budget_inr >= 0),
    target_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id TEXT PRIMARY KEY,
    campaign_name TEXT NOT NULL,
    channel TEXT NOT NULL,
    target_audience TEXT NOT NULL,
    objective TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    planned_start_at TEXT NOT NULL,
    planned_end_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_marketing (
    activity_id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    owner_id TEXT NOT NULL,
    activity_date TEXT NOT NULL,
    impressions INTEGER NOT NULL CHECK (impressions >= 0),
    clicks INTEGER NOT NULL CHECK (clicks >= 0),
    reported_reach INTEGER NOT NULL CHECK (reported_reach >= 0),
    landing_page_sessions INTEGER NOT NULL CHECK (landing_page_sessions >= 0),
    registration_starts INTEGER NOT NULL CHECK (registration_starts >= 0),
    marketing_spend_inr INTEGER NOT NULL,
    platform TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS people (
    person_id TEXT PRIMARY KEY,
    person_name TEXT NOT NULL,
    person_type TEXT NOT NULL CHECK (person_type IN ('external', 'internal', 'staff', 'test')),
    first_seen_at TEXT NOT NULL,
    first_touch_source TEXT NOT NULL,
    first_campaign_id TEXT REFERENCES campaigns,
    owner_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interactions (
    interaction_id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    owner_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    detail TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registrations (
    registration_id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    owner_id TEXT NOT NULL,
    registered_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registration_history (
    history_id TEXT PRIMARY KEY,
    registration_id TEXT NOT NULL REFERENCES registrations,
    person_id TEXT NOT NULL REFERENCES people,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    owner_id TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('interested', 'confirmed', 'cancelled', 'waitlisted'))
);

CREATE TABLE IF NOT EXISTS checkins (
    event_id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people,
    registration_id TEXT REFERENCES registrations,
    campaign_id TEXT REFERENCES campaigns,
    owner_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('admitted', 'denied', 'pending')),
    verification TEXT NOT NULL CHECK (verification IN ('verified', 'unverified')),
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imports (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    workbook_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    report TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS marketing_date ON daily_marketing(activity_date, campaign_id);
CREATE INDEX IF NOT EXISTS interactions_stage ON interactions(event_type, occurred_at, person_id);
CREATE INDEX IF NOT EXISTS registration_date ON registrations(registered_at, person_id);
CREATE INDEX IF NOT EXISTS registration_versions ON registration_history(registration_id, effective_at DESC);
CREATE INDEX IF NOT EXISTS checkin_date ON checkins(occurred_at, person_id);

CREATE TABLE IF NOT EXISTS app_settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scenarios (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS scenario_campaigns (
    scenario_id TEXT NOT NULL REFERENCES scenarios,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    owner TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'active', 'paused', 'complete')),
    allocation_inr INTEGER CHECK (allocation_inr >= 0),
    PRIMARY KEY (scenario_id, campaign_id)
);

CREATE TABLE IF NOT EXISTS spend_adjustments (
    id INTEGER PRIMARY KEY,
    scenario_id TEXT NOT NULL REFERENCES scenarios,
    request_key TEXT NOT NULL,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    activity_date TEXT NOT NULL,
    marketing_spend_inr INTEGER NOT NULL CHECK (marketing_spend_inr <> 0),
    note TEXT NOT NULL,
    UNIQUE (scenario_id, request_key)
);

CREATE TABLE IF NOT EXISTS scenario_targets (
    id INTEGER PRIMARY KEY,
    scenario_id TEXT NOT NULL REFERENCES scenarios,
    request_key TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    identified_external_people_goal INTEGER NOT NULL CHECK (identified_external_people_goal >= 0),
    registration_goal INTEGER NOT NULL CHECK (registration_goal >= 0),
    unique_external_visitors_goal INTEGER NOT NULL CHECK (unique_external_visitors_goal >= 0),
    marketing_budget_inr INTEGER NOT NULL CHECK (marketing_budget_inr >= 0),
    target_version TEXT NOT NULL,
    UNIQUE (scenario_id, request_key)
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    scenario_id TEXT NOT NULL REFERENCES scenarios,
    request_key TEXT NOT NULL,
    campaign_id TEXT NOT NULL REFERENCES campaigns,
    title TEXT NOT NULL,
    owner TEXT NOT NULL,
    due_date TEXT,
    status TEXT NOT NULL CHECK (status IN ('open', 'in_progress', 'done')),
    notes TEXT NOT NULL,
    create_payload TEXT NOT NULL,
    UNIQUE (scenario_id, request_key)
);

CREATE INDEX IF NOT EXISTS scenario_spend_date ON spend_adjustments(scenario_id, activity_date);
CREATE INDEX IF NOT EXISTS scenario_targets_date ON scenario_targets(scenario_id, effective_at);
CREATE INDEX IF NOT EXISTS scenario_tasks ON tasks(scenario_id, campaign_id, status);
