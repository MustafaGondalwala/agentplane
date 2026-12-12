"""Schema for migration 1: the tables and indexes of the origin plane, verbatim.

The SQL is copied from the origin plane's ``init_schema`` and is idempotent
(``CREATE ... IF NOT EXISTS``). The column additions in ``ENSURE_COLUMNS_V1``
are additive ``ALTER TABLE ... ADD COLUMN`` statements, applied only when the
column is missing. Together they open an existing database without changes.
"""

from __future__ import annotations

from typing import Final

SCHEMA_V1_SQL: Final = """
        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            channel TEXT NOT NULL,
            from_agent TEXT NOT NULL,
            to_agent TEXT NOT NULL,
            task_id TEXT,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_to_seq ON events(to_agent, seq);
        CREATE INDEX IF NOT EXISTS idx_events_task_seq ON events(task_id, seq);
        CREATE INDEX IF NOT EXISTS idx_events_channel_seq ON events(channel, seq);

        CREATE TABLE IF NOT EXISTS cursors (
            agent_id TEXT PRIMARY KEY,
            last_seen_seq INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agents (
            agent_id TEXT PRIMARY KEY,
            role TEXT NOT NULL,
            tier TEXT NOT NULL,
            parent_agent TEXT,
            runtime TEXT NOT NULL,
            session_ref TEXT,
            status TEXT NOT NULL,
            owned_paths_json TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            registered_at TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS goals (
            goal_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            parent_id TEXT,
            status TEXT NOT NULL,
            owner TEXT,
            priority INTEGER NOT NULL DEFAULT 2,
            acceptance_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            goal_id TEXT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            role TEXT NOT NULL,
            module TEXT,
            assignee TEXT,
            reviewer TEXT,
            qa_agent TEXT,
            state TEXT NOT NULL,
            prev_state TEXT,
            priority INTEGER NOT NULL DEFAULT 2,
            owned_paths_json TEXT NOT NULL,
            lease_owner TEXT,
            lease_expires_at TEXT,
            artifacts_dir TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
        CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee);
        CREATE INDEX IF NOT EXISTS idx_tasks_goal ON tasks(goal_id);

        CREATE TABLE IF NOT EXISTS plans (
            plan_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            author TEXT NOT NULL,
            summary TEXT NOT NULL,
            steps_json TEXT NOT NULL,
            inputs_json TEXT NOT NULL,
            outputs_json TEXT NOT NULL,
            test_plan_json TEXT NOT NULL,
            files_to_touch_json TEXT NOT NULL,
            risks_json TEXT NOT NULL,
            validation_json TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_plans_task_ver ON plans(task_id, version);

        CREATE TABLE IF NOT EXISTS reviews (
            review_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            kind TEXT NOT NULL,
            verdict TEXT NOT NULL,
            summary TEXT NOT NULL,
            findings_json TEXT NOT NULL,
            test_results_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_reviews_task ON reviews(task_id, created_at);

        CREATE TABLE IF NOT EXISTS gates (
            gate_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            gate_type TEXT NOT NULL,
            status TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            decided_by TEXT,
            decision_note TEXT,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            decided_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_gates_task_status ON gates(task_id, status);

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            runtime TEXT NOT NULL,
            bound_at TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_agent ON sessions(agent_id);

        CREATE TABLE IF NOT EXISTS threads (
            thread_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            from_agent TEXT NOT NULL,
            to_agent TEXT NOT NULL,
            subject TEXT NOT NULL,
            options_json TEXT NOT NULL,
            status TEXT NOT NULL,
            decision TEXT,
            rounds INTEGER NOT NULL DEFAULT 0,
            max_rounds INTEGER NOT NULL DEFAULT 20,
            deadline_at TEXT,
            ref_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_threads_to_status ON threads(to_agent, status);
        CREATE INDEX IF NOT EXISTS idx_threads_from_status ON threads(from_agent, status);

        CREATE TABLE IF NOT EXISTS thread_messages (
            msg_id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL,
            author TEXT NOT NULL,
            role TEXT NOT NULL,
            status_line TEXT NOT NULL,
            body TEXT NOT NULL,
            choice TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_thread_msgs ON thread_messages(thread_id, msg_id);

        CREATE TABLE IF NOT EXISTS concerns (
            concern_id TEXT PRIMARY KEY,
            raised_by TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            module TEXT,
            severity_hint TEXT,
            evidence_json TEXT NOT NULL,
            status TEXT NOT NULL,
            decided_by TEXT,
            decision_note TEXT,
            ticket_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_concerns_status ON concerns(status);

        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            severity TEXT NOT NULL,
            module TEXT,
            evidence_json TEXT NOT NULL,
            reporter TEXT NOT NULL,
            owner TEXT,
            state TEXT NOT NULL,
            root_cause TEXT,
            acceptance_json TEXT NOT NULL,
            origin_concern_id TEXT,
            duplicate_of TEXT,
            task_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tickets_state ON tickets(state);
        CREATE INDEX IF NOT EXISTS idx_tickets_owner ON tickets(owner, state);

        CREATE TABLE IF NOT EXISTS ticket_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ticket_events ON ticket_events(ticket_id, id);

        CREATE TABLE IF NOT EXISTS publish_due (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT NOT NULL,
            path TEXT NOT NULL,
            source TEXT NOT NULL,
            ref_id TEXT,
            created_at TEXT NOT NULL,
            cleared_at TEXT,
            cleared_by TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_publish_due_open ON publish_due(agent_id, cleared_at);

        CREATE TABLE IF NOT EXISTS presence (
            agent_id TEXT PRIMARY KEY,
            session_id TEXT,
            runtime TEXT,
            state TEXT NOT NULL,
            state_since TEXT NOT NULL,
            last_event TEXT,
            last_event_at TEXT,
            last_tool TEXT,
            tool_started_at TEXT,
            last_mcp_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS activity_hourly (
            agent_id TEXT NOT NULL,
            hour TEXT NOT NULL,
            tool_calls INTEGER NOT NULL DEFAULT 0,
            tool_failures INTEGER NOT NULL DEFAULT 0,
            prompts INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (agent_id, hour)
        );
        CREATE TABLE IF NOT EXISTS monitor_offsets (
            file TEXT PRIMARY KEY,
            offset INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS monitor_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT NOT NULL,
            rule TEXT NOT NULL,
            detail TEXT,
            opened_at TEXT NOT NULL,
            cleared_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_monitor_alerts_open ON monitor_alerts(agent_id, rule, cleared_at);

        CREATE TABLE IF NOT EXISTS controller_plan (
            item_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            owner TEXT,
            status TEXT NOT NULL,
            health TEXT NOT NULL,
            eta_at TEXT,
            priority INTEGER NOT NULL DEFAULT 2,
            blocked_by TEXT,
            next_step TEXT NOT NULL,
            next_actor TEXT NOT NULL,
            auto_action TEXT,
            details_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_controller_plan_pri ON controller_plan(priority, updated_at);

        CREATE TABLE IF NOT EXISTS controller_lease (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            owner TEXT NOT NULL,
            acquired_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS controller_nudges (
            nudge_key TEXT PRIMARY KEY,
            item_id TEXT NOT NULL,
            target_agent TEXT NOT NULL,
            last_nudged_at TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 1,
            candidate_emitted INTEGER NOT NULL DEFAULT 0
        );
        """

# Migration 2. The files under the knowledge directory stay the source of truth.
# These tables are an index rebuilt when the file hash changes. SCHEMA_V1_SQL is untouched.
KNOWLEDGE_INDEX_SQL: Final = """
        CREATE TABLE IF NOT EXISTS knowledge_sources (
            path TEXT PRIMARY KEY,
            content_sha256 TEXT NOT NULL,
            indexed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS knowledge_records (
            source_path TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            record_id TEXT NOT NULL,
            status TEXT NOT NULL,
            kind TEXT,
            subject TEXT,
            payload_sha256 TEXT NOT NULL,
            PRIMARY KEY (source_path, line_no)
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_records_id ON knowledge_records(record_id);
        CREATE INDEX IF NOT EXISTS idx_knowledge_records_status ON knowledge_records(status);
        CREATE TABLE IF NOT EXISTS knowledge_record_scopes (
            source_path TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            scope TEXT NOT NULL,
            PRIMARY KEY (source_path, line_no, scope)
        );
        """

ENSURE_COLUMNS_V1: Final[tuple[tuple[str, dict[str, str]], ...]] = (
    (
        "threads",
        {
            "eta_at": "TEXT",
            "eta_by": "TEXT",
            "nudged_ack": "INTEGER NOT NULL DEFAULT 0",
            "nudged_eta": "INTEGER NOT NULL DEFAULT 0",
        },
    ),
    (
        "thread_messages",
        {
            "eta_at": "TEXT",
        },
    ),
    (
        "tickets",
        {
            "eta_at": "TEXT",
            "assigned_at": "TEXT",
            "nudged_ack": "INTEGER NOT NULL DEFAULT 0",
            "nudged_eta": "INTEGER NOT NULL DEFAULT 0",
        },
    ),
)
