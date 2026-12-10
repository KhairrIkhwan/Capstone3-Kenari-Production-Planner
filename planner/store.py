"""Durable plan versions, approvals and AI traces in PostgreSQL."""
import os

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id text NOT NULL,
  revision text NOT NULL,
  day integer NOT NULL,
  generation integer NOT NULL DEFAULT 0,
  view jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, revision, generation)
);
CREATE INDEX IF NOT EXISTS plans_run_latest ON plans (run_id, id DESC);
CREATE TABLE IF NOT EXISTS approvals (
  plan_id bigint PRIMARY KEY REFERENCES plans(id),
  actor text NOT NULL,
  state text NOT NULL CHECK (state IN ('sending', 'accepted', 'rejected')),
  result jsonb,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS inbox_reviews (
  run_id text NOT NULL,
  message_id text NOT NULL,
  candidate jsonb,
  trace jsonb NOT NULL,
  decision text CHECK (decision IN ('accepted', 'dismissed')),
  actor text,
  reviewed_at timestamptz,
  PRIMARY KEY (run_id, message_id)
);
CREATE TABLE IF NOT EXISTS audit (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  happened_at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  action text NOT NULL,
  scope text,
  detail jsonb NOT NULL
);
"""


class Store:
    def __init__(self):
        self.pool = ConnectionPool(os.environ["DATABASE_URL"], open=False, min_size=1, max_size=8, timeout=4,
                                   kwargs={"row_factory": dict_row, "connect_timeout": 3})
        self.pool.open()
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def latest(self, run_id, limit=2):
        with self.pool.connection() as conn:
            return conn.execute("""SELECT p.*, a.state AS approval, a.actor, a.result FROM plans p
                LEFT JOIN approvals a ON p.id = a.plan_id WHERE p.run_id = %s ORDER BY p.id DESC LIMIT %s""", (run_id, limit)).fetchall()

    def approval_plan(self, plan_id):
        with self.pool.connection() as conn:
            return conn.execute("""SELECT p.*, a.state AS approval, a.actor, a.result FROM plans p
                JOIN approvals a ON p.id = a.plan_id WHERE p.id = %s""", (plan_id,)).fetchone()

    def save_plan(self, run_id, revision, day, generation, view):
        with self.pool.connection() as conn:
            row = conn.execute("""INSERT INTO plans (run_id, revision, day, generation, view) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (run_id, revision, generation) DO NOTHING RETURNING id""",
                               (run_id, revision, day, generation, Jsonb(view))).fetchone()
            return row["id"] if row else None

    def reviews(self, run_id):
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM inbox_reviews WHERE run_id = %s ORDER BY message_id", (run_id,)).fetchall()
            return {r["message_id"]: r for r in rows}

    def save_review(self, run_id, message_id, candidate, trace):
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO inbox_reviews (run_id, message_id, candidate, trace) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                         (run_id, message_id, Jsonb(candidate) if candidate else None, Jsonb(trace)))

    def review(self, run_id, message_id, decision, actor):
        with self.pool.connection() as conn:
            changed = conn.execute("""UPDATE inbox_reviews SET decision = %s, actor = %s, reviewed_at = now()
                WHERE run_id = %s AND message_id = %s AND candidate IS NOT NULL AND decision IS NULL RETURNING message_id""",
                                   (decision, actor, run_id, message_id)).fetchone()
            if changed:
                self.audit(conn, actor, "review_message", run_id, dict(message=message_id, decision=decision))
            return bool(changed)

    def begin_approval(self, plan_id, actor):
        with self.pool.connection() as conn:
            row = conn.execute("""INSERT INTO approvals (plan_id, actor, state) VALUES (%s, %s, 'sending')
                ON CONFLICT DO NOTHING RETURNING plan_id""", (plan_id, actor)).fetchone()
            if row:
                self.audit(conn, actor, "approve_plan", str(plan_id), {})
            return conn.execute("SELECT state, result FROM approvals WHERE plan_id = %s", (plan_id,)).fetchone()

    def end_approval(self, plan_id, actor, state, result):
        with self.pool.connection() as conn:
            conn.execute("UPDATE approvals SET state = %s, result = %s, updated_at = now() WHERE plan_id = %s AND state = 'sending'",
                         (state, Jsonb(result), plan_id))
            self.audit(conn, actor, state + "_plan", str(plan_id), result)

    def add_audit(self, actor, action, scope, detail):
        with self.pool.connection() as conn:
            self.audit(conn, actor, action, scope, detail)

    @staticmethod
    def audit(conn, actor, action, scope, detail):
        conn.execute("INSERT INTO audit (actor, action, scope, detail) VALUES (%s, %s, %s, %s)",
                     (actor, action, scope, Jsonb(detail)))
