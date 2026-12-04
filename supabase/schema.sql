-- =============================================================================
-- Time Tracker — Esquema PostgreSQL Idempotente para Supabase (SQL Editor)
-- =============================================================================
-- Ejecutar directamente en el SQL Editor de Supabase.
-- Soporta Supavisor / PgBouncer (transaction pooler) desde core/db.py con
-- psycopg v3 (prepare_threshold=None).
-- =============================================================================

BEGIN;

-- 1. Usuarios y roles del despacho ('contador', 'coordinador', 'admin')
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'contador' CHECK (role IN ('admin', 'coordinador', 'contador')),
    token TEXT UNIQUE NOT NULL,
    hourly_cost DOUBLE PRECISION NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    email TEXT,
    password_hash TEXT  -- PBKDF2-SHA256; la app la genera (core.db.hash_password)
);

-- 2. Catálogo de clientes y reglas de detección (Niveles 1-3)
CREATE TABLE IF NOT EXISTS clients (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    razon_social TEXT,
    rfc TEXT,
    aspel_empresas TEXT NOT NULL DEFAULT '[]',
    paths TEXT NOT NULL DEFAULT '[]',
    keywords TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0  -- tarifa por hora cobrada al cliente
);

-- 3. Parámetros globales de operación
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- 4. Bloques consolidados ("englobe" diario por Usuario + Día + Cliente + Proceso)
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

-- 5. Eventos crudos capturados por el agente de escritorio (sólo metadatos de ventana)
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

-- 6. Periodos de inactividad y huecos detectados (tiempos muertos)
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

-- 7. Reglas aprendidas por historial de reasignaciones (Etapa 2)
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

-- 8. Cierres de Corte de Día (habilita consulta no-en-tiempo-real a coordinador/admin)
CREATE TABLE IF NOT EXISTS day_closures (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    day TEXT NOT NULL,
    closed_at TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    closed_by INTEGER NOT NULL REFERENCES users(id),
    total_seconds INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE(user_id, day)
);

-- 9. Bitácora de auditoría de conciliación y cambios
CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
);

-- Sesiones de login (correo + contraseña)
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

-- Temporizador de reuniones y llamadas (al detenerse crea un bloque manual)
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

-- Migración segura para bases creadas antes de estas columnas
ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE clients ADD COLUMN IF NOT EXISTS hourly_rate DOUBLE PRECISION NOT NULL DEFAULT 0;
-- Cierre automático a las 23:59 (el usuario completa sus tiempos muertos al día siguiente)
ALTER TABLE day_closures ADD COLUMN IF NOT EXISTS auto INTEGER NOT NULL DEFAULT 0;

-- =============================================================================
-- Índices
-- =============================================================================
CREATE INDEX IF NOT EXISTS ix_blocks_user_day ON blocks(user_id, day);
CREATE INDEX IF NOT EXISTS ix_events_user_day ON events(user_id, day, start_ts);
CREATE INDEX IF NOT EXISTS ix_events_block_id ON events(block_id);
CREATE INDEX IF NOT EXISTS ix_idle_periods_user_day ON idle_periods(user_id, day);
CREATE INDEX IF NOT EXISTS ix_learned_rules_client ON learned_rules(client_id);
CREATE INDEX IF NOT EXISTS ix_day_closures_user_day ON day_closures(user_id, day);
CREATE INDEX IF NOT EXISTS ix_audit_log_user_ts ON audit_log(user_id, ts);
CREATE INDEX IF NOT EXISTS ix_meetings_user ON meetings(user_id, end_ts);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users(email);

-- =============================================================================
-- Datos Semilla Idempotentes
-- =============================================================================
INSERT INTO settings (key, value) VALUES
    ('idle_threshold_minutes', '5'),
    ('context_window_minutes', '5'),
    ('sample_seconds', '2'),
    ('dead_time_min_minutes', '10'),
    ('max_recoverable_idle_minutes', '240')
ON CONFLICT (key) DO NOTHING;

INSERT INTO users (id, username, name, role, token, hourly_cost, active) VALUES
    (1, 'contador', 'Ana López', 'contador', 'demo-ana', 180, 1),
    (2, 'coordinador', 'Carlos Ruiz', 'coordinador', 'demo-carlos', 220, 1),
    (3, 'admin', 'Administrador', 'admin', 'demo-admin', 0, 1)
ON CONFLICT DO NOTHING;

-- Correos demo. Las contraseñas NO se guardan aquí: la app pone la contraseña demo
-- (NextTime123!) con hash la primera vez que se conecta (core.db._seed_demo_login_and_rates).
UPDATE users SET email = 'ana@despacho.mx'    WHERE id = 1 AND token = 'demo-ana'    AND email IS NULL;
UPDATE users SET email = 'carlos@despacho.mx' WHERE id = 2 AND token = 'demo-carlos' AND email IS NULL;
UPDATE users SET email = 'admin@despacho.mx'  WHERE id = 3 AND token = 'demo-admin'  AND email IS NULL;

INSERT INTO clients (id, name, razon_social, rfc, aspel_empresas, paths, keywords, active) VALUES
    (
        1,
        'BS Ecológico',
        'BS ECOLOGICO SA DE CV',
        'BEC150312AB1',
        '["04"]',
        '["Z:\\Despacho\\Clientes\\BS_ECOLOGICO"]',
        '["BS", "BS Ecologico", "Ecologico"]',
        1
    ),
    (
        2,
        'Planeta Verde',
        'PLANETA VERDE DISTRIBUCIONES SA DE CV',
        'PVD180901QW3',
        '["07"]',
        '["Z:\\Despacho\\Clientes\\PLANETA_VERDE"]',
        '["Planeta", "PVD"]',
        1
    ),
    (
        3,
        'Renacido Construcciones',
        'RENACIDO CONSTRUCCIONES S DE RL DE CV',
        'RCO200115TT8',
        '["11"]',
        '["Z:\\Despacho\\Clientes\\RENACIDO"]',
        '["Renacido", "RCO"]',
        1
    ),
    (
        4,
        'Ferretera del Norte',
        'FERRETERA DEL NORTE SA DE CV',
        'FNO990707KL2',
        '["02"]',
        '["Z:\\Despacho\\Clientes\\FERRETERA_NORTE", "/Volumes/Despacho/Clientes/FERRETERA_NORTE"]',
        '["Ferretera", "FerreNorte"]',
        1
    )
ON CONFLICT DO NOTHING;

-- Ajuste de secuencias tras inserción explícita de IDs semilla
SELECT setval(
    pg_get_serial_sequence('users', 'id'),
    COALESCE((SELECT MAX(id) FROM users), 1),
    (SELECT COUNT(*) > 0 FROM users)
);

SELECT setval(
    pg_get_serial_sequence('clients', 'id'),
    COALESCE((SELECT MAX(id) FROM clients), 1),
    (SELECT COUNT(*) > 0 FROM clients)
);

SELECT setval(
    pg_get_serial_sequence('blocks', 'id'),
    COALESCE((SELECT MAX(id) FROM blocks), 1),
    (SELECT COUNT(*) > 0 FROM blocks)
);

SELECT setval(
    pg_get_serial_sequence('events', 'id'),
    COALESCE((SELECT MAX(id) FROM events), 1),
    (SELECT COUNT(*) > 0 FROM events)
);

SELECT setval(
    pg_get_serial_sequence('idle_periods', 'id'),
    COALESCE((SELECT MAX(id) FROM idle_periods), 1),
    (SELECT COUNT(*) > 0 FROM idle_periods)
);

SELECT setval(
    pg_get_serial_sequence('learned_rules', 'id'),
    COALESCE((SELECT MAX(id) FROM learned_rules), 1),
    (SELECT COUNT(*) > 0 FROM learned_rules)
);

SELECT setval(
    pg_get_serial_sequence('day_closures', 'id'),
    COALESCE((SELECT MAX(id) FROM day_closures), 1),
    (SELECT COUNT(*) > 0 FROM day_closures)
);

SELECT setval(
    pg_get_serial_sequence('audit_log', 'id'),
    COALESCE((SELECT MAX(id) FROM audit_log), 1),
    (SELECT COUNT(*) > 0 FROM audit_log)
);

COMMIT;
