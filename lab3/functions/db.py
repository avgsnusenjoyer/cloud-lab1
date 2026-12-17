"""PostgreSQL: one connection per Lambda instance, table is created on first connect."""

import os
import ssl
from pathlib import Path

import pg8000.native

CA_BUNDLE = Path(__file__).with_name("rds-global-bundle.pem")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS measurements (
        id             BIGSERIAL PRIMARY KEY,
        message_id     TEXT NOT NULL UNIQUE,
        sensor_id      TEXT NOT NULL,
        sensor_type    TEXT NOT NULL,
        value          DOUBLE PRECISION NOT NULL,
        unit           TEXT NOT NULL,
        value_si       DOUBLE PRECISION NOT NULL,
        unit_si        TEXT NOT NULL,
        delta          DOUBLE PRECISION,
        is_anomaly     BOOLEAN NOT NULL DEFAULT FALSE,
        anomaly_reason TEXT,
        lat            DOUBLE PRECISION NOT NULL,
        lon            DOUBLE PRECISION NOT NULL,
        object_key     TEXT,
        measured_at    TIMESTAMPTZ NOT NULL,
        received_at    TIMESTAMPTZ,
        processed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    # history queries + protection against two rows for the same sensor and instant
    "CREATE UNIQUE INDEX IF NOT EXISTS measurements_sensor_time ON measurements (sensor_id, measured_at)",
]

_conn = None


def _connect():
    conn = pg8000.native.Connection(
        host=os.environ["DB_HOST"], database=os.environ["DB_NAME"],
        user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"],
        ssl_context=ssl.create_default_context(cafile=str(CA_BUNDLE)), timeout=5,
    )
    # several instances may start at once: the advisory lock lets only one create the table
    conn.run("SELECT pg_advisory_lock(3)")
    try:
        for statement in SCHEMA:
            conn.run(statement)
    finally:
        conn.run("SELECT pg_advisory_unlock(3)")
    return conn


def reset():
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
    _conn = None


def run(sql, **params):
    """Run a query on the cached connection, reconnect once if it went stale."""
    global _conn
    if _conn is None:
        _conn = _connect()
    try:
        return _conn.run(sql, **params)
    except (pg8000.exceptions.InterfaceError, OSError):
        reset()
        _conn = _connect()
        return _conn.run(sql, **params)


INSERT = """
INSERT INTO measurements (message_id, sensor_id, sensor_type, value, unit, value_si, unit_si,
                          delta, is_anomaly, anomaly_reason, lat, lon, object_key, measured_at, received_at)
VALUES (:message_id, :sensor_id, :sensor_type, :value, :unit, :value_si, :unit_si,
        :delta, :is_anomaly, :anomaly_reason, :lat, :lon, :object_key, :measured_at, :received_at)
ON CONFLICT DO NOTHING
RETURNING id
"""

PREVIOUS = """
SELECT value_si, is_anomaly FROM measurements
WHERE sensor_id = :sensor_id AND measured_at < :measured_at
ORDER BY measured_at DESC LIMIT 1
"""

HISTORY = """
SELECT message_id, sensor_type, value, unit, value_si, unit_si, delta, is_anomaly, anomaly_reason,
       lat, lon, object_key, measured_at, received_at, processed_at
FROM measurements
WHERE sensor_id = :sensor_id AND measured_at BETWEEN :from_ts AND :to_ts
ORDER BY measured_at DESC
LIMIT :limit
"""
