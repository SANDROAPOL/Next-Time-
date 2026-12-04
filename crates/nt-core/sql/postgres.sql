
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'contador' CHECK (role IN ('admin', 'coordinador', 'contador')),
    token TEXT UNIQUE NOT NULL,
    hourly_cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    email TEXT,
    password_hash TEXT
);

CREATE TABLE IF NOT EXISTS clients (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    razon_social TEXT,
    rfc TEXT,
    aspel_empresas TEXT NOT NULL DEFAULT '[]',
    paths TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocks (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    group_hint TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    origin TEXT NOT NULL DEFAULT 'auto',
    touched INTEGER NOT NULL DEFAULT 0,
    adjustment_seconds INTEGER NOT NULL DEFAULT 0,
    extra_tools TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    updated_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    confirmed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_blocks_user_day ON blocks(user_id, day);

CREATE TABLE IF NOT EXISTS events (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_event_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    process_name TEXT NOT NULL DEFAULT '',
    window_title TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    rule_client_id INTEGER,
    rule_client_level INTEGER,
    rule_process TEXT,
    client_id INTEGER,
    client_level INTEGER,
    process TEXT,
    tool TEXT NOT NULL DEFAULT '',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_event_id)
);
CREATE INDEX IF NOT EXISTS ix_events_user_day ON events(user_id, day, start_ts);
CREATE INDEX IF NOT EXISTS ix_events_block_id ON events(block_id);

CREATE TABLE IF NOT EXISTS idle_periods (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    agent_idle_id TEXT NOT NULL,
    day TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT 'agent',
    block_id INTEGER REFERENCES blocks(id),
    UNIQUE(user_id, agent_idle_id)
);
CREATE INDEX IF NOT EXISTS ix_idle_periods_user_day ON idle_periods(user_id, day);

CREATE TABLE IF NOT EXISTS learned_rules (
    id SERIAL PRIMARY KEY,
    signature_hash TEXT UNIQUE NOT NULL,
    signature_type TEXT NOT NULL,
    pattern_preview TEXT NOT NULL DEFAULT '',
    client_id INTEGER NOT NULL REFERENCES clients(id),
    process TEXT NOT NULL,
    confidence_hits INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
);
CREATE INDEX IF NOT EXISTS ix_learned_rules_client ON learned_rules(client_id);

CREATE TABLE IF NOT EXISTS day_closures (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    closed_by INTEGER NOT NULL REFERENCES users(id),
    total_seconds INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    auto INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, day)
);
CREATE INDEX IF NOT EXISTS ix_day_closures_user_day ON day_closures(user_id, day);

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
);
CREATE INDEX IF NOT EXISTS ix_audit_log_user_ts ON audit_log(user_id, ts);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_id INTEGER REFERENCES clients(id),
    process TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    start_ts TEXT NOT NULL,
    end_ts TEXT,
    block_id INTEGER REFERENCES blocks(id)
);
CREATE INDEX IF NOT EXISTS ix_meetings_user ON meetings(user_id, end_ts);
