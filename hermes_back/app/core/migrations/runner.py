"""Moteur de migrations léger pour data/db/hermes.db.
Principe :
- Chaque migration est un tuple (version: int, description: str, sql: str).
- Une table ``schema_migrations`` enregistre les versions appliquées.
- Les migrations sont idempotentes : une version déjà appliquée est ignorée.
- Les migrations ``ALTER TABLE ... ADD COLUMN`` sont en plus défensives :
  elles vérifient via ``PRAGMA table_info`` si la colonne existe déjà, afin
  de survivre à une base dans un état intermédiaire (crash entre deux versions).
- Pas de dépendance externe — uniquement sqlite3 stdlib.
Pour ajouter une migration :
  1. Ajouter un tuple à la liste MIGRATIONS en fin de liste.
  2. Incrémenter la version (entier croissant strict).
  3. Ne jamais modifier ni supprimer une migration existante.
"""
import re
import sqlite3
from pathlib import Path
# --------------------------------------------------------------------------
# Registre des migrations — NE PAS modifier les entrées existantes
# --------------------------------------------------------------------------
MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "schéma initial (executions, sends, dispositions, llm_calls)",
        """
        CREATE TABLE IF NOT EXISTS executions (
          run_id             TEXT PRIMARY KEY,
          control_id         TEXT NOT NULL,
          control_version    TEXT NOT NULL,
          status             TEXT NOT NULL,
          current_node       TEXT,
          sources_json       TEXT NOT NULL,
          sources_sha_json   TEXT,
          n_rows             INTEGER,
          n_ok               INTEGER,
          n_ko               INTEGER,
          n_pending          INTEGER,
          n_new_ko           INTEGER,
          status_counts_json TEXT,
          duration_s         REAL,
          send_status        TEXT,
          report_format      TEXT,
          excel_available    INTEGER NOT NULL DEFAULT 0,
          started_at         TEXT NOT NULL,
          ended_at           TEXT,
          mlflow_run_id      TEXT,
          error              TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_executions_control
          ON executions(control_id, started_at DESC);
        CREATE INDEX IF NOT EXISTS idx_executions_status
          ON executions(status);
        CREATE TABLE IF NOT EXISTS sends (
          send_id        TEXT PRIMARY KEY,
          run_id         TEXT NOT NULL REFERENCES executions(run_id),
          control_id     TEXT NOT NULL,
          target         TEXT NOT NULL,
          simulated      INTEGER NOT NULL DEFAULT 1,
          payload_sha256 TEXT NOT NULL,
          status         TEXT NOT NULL,
          sent_at        TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dispositions (
          disposition_id  TEXT PRIMARY KEY,
          control_id      TEXT NOT NULL,
          identity_key    TEXT NOT NULL,
          rule_name       TEXT NOT NULL,
          judgment        TEXT NOT NULL,
          reason          TEXT NOT NULL,
          author          TEXT NOT NULL,
          created_at      TEXT NOT NULL,
          revoked_at      TEXT,
          control_version_at_disposition TEXT NOT NULL,
          run_id_at_disposition          TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_disposition_active
          ON dispositions(control_id, identity_key, rule_name)
          WHERE revoked_at IS NULL;
        CREATE TABLE IF NOT EXISTS llm_calls (
          call_id    INTEGER PRIMARY KEY AUTOINCREMENT,
          run_id     TEXT NOT NULL,
          model      TEXT NOT NULL,
          purpose    TEXT NOT NULL,
          tokens_in  INTEGER NOT NULL DEFAULT 0,
          tokens_out INTEGER NOT NULL DEFAULT 0,
          cost_eur   REAL NOT NULL DEFAULT 0,
          cached     INTEGER NOT NULL DEFAULT 0,
          called_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_llm_calls_day ON llm_calls(called_at);
        CREATE INDEX IF NOT EXISTS idx_llm_calls_run ON llm_calls(run_id);
        """,
    ),
    (
        2,
        "add mlflow_trace_id to executions",
        "ALTER TABLE executions ADD COLUMN mlflow_trace_id TEXT;",
    ),
    (
        3,
        "add control_date to executions",
        "ALTER TABLE executions ADD COLUMN control_date TEXT;",
    ),
    (
        4,
        "audit: add ingested_paths_json to executions",
        "ALTER TABLE executions ADD COLUMN ingested_paths_json TEXT;",
    ),
    (
        5,
        "audit: add transformed_path to executions",
        "ALTER TABLE executions ADD COLUMN transformed_path TEXT;",
    ),
    (
        6,
        "audit: add processed_path to executions",
        "ALTER TABLE executions ADD COLUMN processed_path TEXT;",
    ),
    (
        7,
        "audit: add rules_snapshot_json to executions",
        "ALTER TABLE executions ADD COLUMN rules_snapshot_json TEXT;",
    ),
    (
        8,
        "auth: create server session and encrypted draft tables",
        """
        CREATE TABLE IF NOT EXISTS auth_sessions (
          id INTEGER PRIMARY KEY,
          session_id_hash TEXT NOT NULL UNIQUE,
          user_sub TEXT NOT NULL,
          user_email TEXT NOT NULL DEFAULT '',
          user_json TEXT NOT NULL,
          encrypted_token_set TEXT NOT NULL DEFAULT '',
          token_key_version TEXT NOT NULL DEFAULT 'v1',
          created_at DATETIME NOT NULL,
          last_activity_at DATETIME NOT NULL,
          idle_expires_at DATETIME NOT NULL,
          absolute_expires_at DATETIME NOT NULL,
          locked_at DATETIME,
          revoked_at DATETIME,
          revocation_reason TEXT,
          version INTEGER NOT NULL DEFAULT 1
        );
        CREATE INDEX IF NOT EXISTS ix_auth_sessions_active
          ON auth_sessions(session_id_hash, revoked_at);
        CREATE TABLE IF NOT EXISTS encrypted_drafts (
          id TEXT PRIMARY KEY,
          owner_sub TEXT NOT NULL,
          draft_type TEXT NOT NULL,
          schema_version INTEGER NOT NULL,
          nonce BLOB NOT NULL,
          ciphertext BLOB NOT NULL,
          key_version TEXT NOT NULL,
          created_at DATETIME NOT NULL,
          updated_at DATETIME NOT NULL,
          expires_at DATETIME NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_encrypted_drafts_owner_updated
          ON encrypted_drafts(owner_sub, updated_at);
        """,
    ),
    (9, "rerun provenance", "ALTER TABLE executions ADD COLUMN parent_run_id TEXT;"),
    (10, "rerun UUID reservation", "ALTER TABLE executions ADD COLUMN rerun_key TEXT;"),
    (11, "rerun principal scope", "ALTER TABLE executions ADD COLUMN rerun_owner TEXT;"),
    (12, "rerun request fingerprint", "ALTER TABLE executions ADD COLUMN rerun_request_fingerprint TEXT;"),
    (13, "rerun effective fingerprint", "ALTER TABLE executions ADD COLUMN rerun_fingerprint TEXT;"),
    (14, "pool submission failure", "ALTER TABLE executions ADD COLUMN submission_error TEXT;"),
    (
        15,
        "atomic user-scoped rerun reservations",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_execution_rerun_key ON executions(rerun_owner, rerun_key) WHERE rerun_key IS NOT NULL;",
    ),
    (
        16,
        "assistant and execution conversation modes",
        """
        CREATE TABLE IF NOT EXISTS chat_conversations (
          id VARCHAR(36) NOT NULL PRIMARY KEY,
          owner_id VARCHAR(512) NOT NULL,
          run_id VARCHAR(120),
          control_id VARCHAR(120),
          title VARCHAR(200) NOT NULL,
          model VARCHAR(50) NOT NULL,
          assistant_version VARCHAR(10),
          source_run_id VARCHAR(120),
          source_artifact_rel VARCHAR(512),
          source_sha256 VARCHAR(64),
          can_send_reason VARCHAR(50),
          created_at DATETIME NOT NULL,
          updated_at DATETIME NOT NULL,
          mode VARCHAR(20) NOT NULL DEFAULT 'execution',
          CONSTRAINT ck_chat_conv_mode CHECK (mode IS NOT NULL AND mode IN ('execution', 'assistant')),
          CONSTRAINT ck_chat_conv_execution_run CHECK (mode = 'assistant' OR run_id IS NOT NULL)
        );
        CREATE INDEX IF NOT EXISTS ix_chat_conversations_owner_id ON chat_conversations(owner_id);
        CREATE INDEX IF NOT EXISTS ix_chat_conversations_run_id ON chat_conversations(run_id);
        CREATE INDEX IF NOT EXISTS ix_chat_conv_owner_updated ON chat_conversations(owner_id, updated_at);
        CREATE INDEX IF NOT EXISTS ix_chat_conv_owner_run_updated ON chat_conversations(owner_id, run_id, updated_at);
        CREATE INDEX IF NOT EXISTS ix_chat_conv_owner_mode_updated ON chat_conversations(owner_id, mode, updated_at);
        """,
    ),
    (
        17,
        "durable private assistant operations and execution reservations",
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS assistant_operations (
          id TEXT PRIMARY KEY NOT NULL,
          owner_id TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          control_id TEXT NOT NULL,
          control_version TEXT NOT NULL,
          definition_sha TEXT NOT NULL,
          revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
          state TEXT NOT NULL DEFAULT 'draft'
            CHECK (state IN ('draft', 'prepared', 'submitted', 'expired')),
          sources_json TEXT NOT NULL DEFAULT '{}',
          snapshots_json TEXT NOT NULL DEFAULT '{}',
          control_date TEXT,
          preparation_json TEXT,
          preparation_fingerprint TEXT,
          capabilities_json TEXT NOT NULL DEFAULT '{}',
          warnings_json TEXT NOT NULL DEFAULT '[]',
          estimation_json TEXT NOT NULL DEFAULT '{}',
          expires_at TEXT,
          idempotency_key TEXT,
          request_fingerprint TEXT,
          run_id TEXT UNIQUE,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          prepared_at TEXT,
          submitted_at TEXT,
          submission_error TEXT,
          CHECK (state != 'prepared' OR
            (preparation_json IS NOT NULL AND preparation_fingerprint IS NOT NULL AND expires_at IS NOT NULL)),
          CHECK ((state = 'submitted' AND run_id IS NOT NULL AND idempotency_key IS NOT NULL
            AND request_fingerprint IS NOT NULL AND submitted_at IS NOT NULL) OR
            (state != 'submitted' AND run_id IS NULL AND idempotency_key IS NULL
            AND request_fingerprint IS NULL AND submitted_at IS NULL))
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ix_assistant_operations_owner_key
          ON assistant_operations(owner_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
        CREATE INDEX IF NOT EXISTS ix_assistant_operations_owner_updated
          ON assistant_operations(owner_id, updated_at DESC, id);
        CREATE INDEX IF NOT EXISTS ix_assistant_operations_owner_conversation
          ON assistant_operations(owner_id, conversation_id, updated_at DESC);
        """,
    ),
    (
        18,
        "private assistant chat acknowledgements and durable turns",
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS assistant_chat_acknowledgements (
          owner_id TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          notice_version TEXT NOT NULL,
          acknowledged_at TEXT NOT NULL,
          PRIMARY KEY (owner_id, conversation_id)
        );
        CREATE TABLE IF NOT EXISTS assistant_chat_turns (
          owner_id TEXT NOT NULL,
          request_id TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          request_sha TEXT NOT NULL,
          state TEXT NOT NULL CHECK (state IN ('pending', 'completed', 'ambiguous')),
          question TEXT NOT NULL,
          model TEXT NOT NULL,
          response_json TEXT,
          actions_json TEXT NOT NULL DEFAULT '[]',
          usage_json TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL,
          deadline_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (owner_id, request_id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ix_assistant_chat_active_conversation
          ON assistant_chat_turns(owner_id, conversation_id) WHERE state = 'pending';
        CREATE INDEX IF NOT EXISTS ix_assistant_chat_conversation
          ON assistant_chat_turns(owner_id, conversation_id, created_at);
        """,
    ),
    (
        19,
        "assistant chat turn diagnostic and sequence progression",
        """
        BEGIN IMMEDIATE;
        ALTER TABLE assistant_chat_turns ADD COLUMN diagnostic_json TEXT NOT NULL DEFAULT '{}';
        ALTER TABLE assistant_chat_turns ADD COLUMN sequence INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (20, "execution launcher name", "ALTER TABLE executions ADD COLUMN launched_by TEXT;"),
    (
        21,
        "durable control history",
        """
        CREATE TABLE IF NOT EXISTS history_events (
          event_id TEXT PRIMARY KEY,
          correlation_id TEXT NOT NULL,
          control_id TEXT NOT NULL,
          run_id TEXT,
          parent_run_id TEXT,
          control_version TEXT,
          action_type TEXT NOT NULL,
          occurred_at TEXT NOT NULL,
          author_id TEXT,
          author_label TEXT,
          origin TEXT NOT NULL CHECK (origin IN ('user', 'system')),
          result TEXT NOT NULL,
          description TEXT NOT NULL,
          metadata_json TEXT NOT NULL DEFAULT '{}',
          provenance TEXT NOT NULL DEFAULT 'current'
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_history_event_dedup
          ON history_events(correlation_id, action_type, result);
        CREATE INDEX IF NOT EXISTS idx_history_control_time
          ON history_events(control_id, occurred_at DESC, event_id DESC);
        """,
    ),
    (
        22,
        "planning step state per campaign",
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS planning_step_state (
          control_id TEXT NOT NULL,
          campaign_date TEXT NOT NULL,
          step_id TEXT NOT NULL,
          auto_status TEXT NOT NULL,
          auto_reason TEXT,
          manual_status TEXT,
          manual_reason TEXT,
          manual_author TEXT,
          manual_at TEXT,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (control_id, campaign_date, step_id)
        );
        CREATE INDEX IF NOT EXISTS ix_planning_step_state_control_campaign
          ON planning_step_state(control_id, campaign_date);
        """,
    ),
    (
        23,
        "launched_by_name column on executions",
        "ALTER TABLE executions ADD COLUMN launched_by_name TEXT;",
    ),
    (
        24,
        "index on executions launched_by",
        "CREATE INDEX IF NOT EXISTS ix_executions_launched_by ON executions(launched_by);",
    ),
    (
        25,
        "closing milestones table",
        """
        CREATE TABLE IF NOT EXISTS closing_milestones (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          period TEXT NOT NULL,
          label TEXT NOT NULL,
          due_date TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending',
          sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS ix_closing_milestones_period
          ON closing_milestones(period, sort_order ASC);
        """,
    ),
    (
        26,
        "control_schedules and control_occurrences tables",
        """
        CREATE TABLE IF NOT EXISTS control_schedules (
          control_id TEXT PRIMARY KEY,
          frequency TEXT NOT NULL,
          interval INTEGER NOT NULL DEFAULT 1,
          due_offset_days INTEGER NOT NULL DEFAULT 10,
          due_in_business_days INTEGER NOT NULL DEFAULT 1,
          default_period TEXT NOT NULL DEFAULT 'previous',
          default_owner_sub TEXT,
          default_owner_name TEXT,
          disposition_policy TEXT NOT NULL DEFAULT 'carry_over',
          disposition_validity_periods INTEGER,
          requires_validation INTEGER NOT NULL DEFAULT 0,
          active INTEGER NOT NULL DEFAULT 1,
          updated_at TEXT,
          updated_by TEXT
        );
        CREATE TABLE IF NOT EXISTS control_occurrences (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          control_id TEXT NOT NULL,
          period_key TEXT NOT NULL,
          period_start TEXT NOT NULL,
          period_end TEXT NOT NULL,
          due_at TEXT NOT NULL,
          owner_sub TEXT,
          owner_name TEXT,
          status TEXT NOT NULL DEFAULT 'planned',
          control_version TEXT,
          current_run_id TEXT,
          ko_total INTEGER,
          ko_unjudged INTEGER,
          waived_reason TEXT,
          closed_at TEXT,
          closed_by TEXT,
          validated_at TEXT,
          validated_by TEXT,
          created_at TEXT NOT NULL,
          UNIQUE(control_id, period_key)
        );
        CREATE INDEX IF NOT EXISTS ix_occ_owner ON control_occurrences(owner_sub);
        CREATE INDEX IF NOT EXISTS ix_occ_due ON control_occurrences(due_at);
        """,
    ),
    (
        27,
        "occurrence_id on executions and validity periods on dispositions",
        """
        CREATE TABLE IF NOT EXISTS _dummy_v27 (id INT);
        ALTER TABLE executions ADD COLUMN occurrence_id INTEGER REFERENCES control_occurrences(id);
        CREATE INDEX IF NOT EXISTS ix_exec_occ ON executions(occurrence_id);
        ALTER TABLE dispositions ADD COLUMN valid_from_period TEXT;
        ALTER TABLE dispositions ADD COLUMN valid_until_period TEXT;
        DROP TABLE _dummy_v27;
        """,
    ),
    (
        28,
        "occurrence_steps and control_planning_templates tables",
        """
        CREATE TABLE IF NOT EXISTS control_planning_templates (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          control_id TEXT NOT NULL,
          name TEXT NOT NULL,
          owner_sub TEXT,
          owner_name TEXT,
          offset_start_days INTEGER NOT NULL DEFAULT 0,
          offset_end_days INTEGER NOT NULL DEFAULT 5,
          sort_order INTEGER NOT NULL DEFAULT 0,
          trigger TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_tmpl_control ON control_planning_templates(control_id, sort_order ASC);
        CREATE TABLE IF NOT EXISTS occurrence_steps (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          occurrence_id INTEGER NOT NULL REFERENCES control_occurrences(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          owner_sub TEXT,
          owner_name TEXT,
          start_date TEXT,
          end_date TEXT,
          status TEXT NOT NULL DEFAULT 'pending',
          sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS ix_occ_steps_occ ON occurrence_steps(occurrence_id, sort_order ASC);
        CREATE INDEX IF NOT EXISTS ix_occ_steps_owner ON occurrence_steps(owner_sub);
        """,
    ),
    (
        29,
        "ensure history_events table exists",
        """
        CREATE TABLE IF NOT EXISTS history_events (
          event_id TEXT PRIMARY KEY,
          correlation_id TEXT NOT NULL,
          control_id TEXT NOT NULL,
          run_id TEXT,
          parent_run_id TEXT,
          control_version TEXT,
          action_type TEXT NOT NULL,
          occurred_at TEXT NOT NULL,
          author_id TEXT,
          author_label TEXT,
          origin TEXT NOT NULL CHECK (origin IN ('user', 'system')),
          result TEXT NOT NULL,
          description TEXT NOT NULL,
          metadata_json TEXT NOT NULL DEFAULT '{}',
          provenance TEXT NOT NULL DEFAULT 'current'
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_history_event_dedup
          ON history_events(correlation_id, action_type, result);
        CREATE INDEX IF NOT EXISTS idx_history_control_time
          ON history_events(control_id, occurred_at DESC, event_id DESC);
        """,
    ),
    (
        30,
        "campaign summary: add transform_metrics_json to executions",
        "ALTER TABLE executions ADD COLUMN transform_metrics_json TEXT;",
    ),
    (
        31,
        "campaign summary: add node_durations_json to executions",
        "ALTER TABLE executions ADD COLUMN node_durations_json TEXT;",
    ),
    (
        32,
        "run-local categorization evaluations and append-only revisions",
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS categorization_evaluations (
          run_id TEXT NOT NULL REFERENCES executions(run_id) ON DELETE RESTRICT,
          row_uid TEXT NOT NULL,
          initial_macro TEXT,
          initial_submacro TEXT,
          publication_json TEXT NOT NULL,
          business_macro TEXT,
          business_submacro TEXT,
          status TEXT NOT NULL CHECK (status IN ('new', 'accepted', 'rejected', 'to_follow')),
          reason TEXT,
          comment_code TEXT,
          version INTEGER NOT NULL CHECK (version >= 1),
          author TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (run_id, row_uid)
        );
        CREATE TABLE IF NOT EXISTS categorization_evaluation_revisions (
          run_id TEXT NOT NULL REFERENCES executions(run_id) ON DELETE RESTRICT,
          row_uid TEXT NOT NULL,
          version INTEGER NOT NULL CHECK (version >= 1),
          state_json TEXT NOT NULL,
          author TEXT NOT NULL,
          created_at TEXT NOT NULL,
          PRIMARY KEY (run_id, row_uid, version),
          FOREIGN KEY (run_id, row_uid)
            REFERENCES categorization_evaluations(run_id, row_uid) ON DELETE RESTRICT
        );
        """,
    ),
    (
        33,
        "execution_steps: progression par etape et sous-etape d'un run",
        """
        CREATE TABLE IF NOT EXISTS execution_steps (
          run_id     TEXT NOT NULL,
          step_key   TEXT NOT NULL,
          parent_key TEXT,
          ordinal    INTEGER NOT NULL DEFAULT 0,
          label      TEXT,
          status     TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'running', 'done', 'failed', 'skipped')),
          done       INTEGER NOT NULL DEFAULT 0,
          total      INTEGER,
          unit       TEXT,
          started_at TEXT,
          updated_at TEXT,
          ended_at   TEXT,
          message    TEXT,
          PRIMARY KEY (run_id, step_key)
        );
        CREATE INDEX IF NOT EXISTS ix_execution_steps_run
          ON execution_steps(run_id, ordinal)
        """,
    ),
    (
        34,
        "workflow CC&C / DATR : profils utilisateurs, etat de workflow par ligne, analyse et decisions",
        """
        CREATE TABLE IF NOT EXISTS user_profiles (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          email TEXT NOT NULL,
          profile TEXT NOT NULL CHECK (profile IN ('ccc', 'datr')),
          granted_by TEXT NOT NULL,
          granted_at TEXT NOT NULL,
          UNIQUE (email, profile)
        );
        CREATE TABLE IF NOT EXISTS categorization_workflow (
          run_id TEXT NOT NULL REFERENCES executions(run_id) ON DELETE RESTRICT,
          row_uid TEXT NOT NULL,
          workflow_state TEXT NOT NULL CHECK (workflow_state IN ('a_traiter', 'proposee_ccc', 'validee')),
          decision TEXT CHECK (decision IN ('ccc', 'app')),
          decided_by TEXT,
          decided_by_name TEXT,
          decided_at TEXT,
          author_name TEXT,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (run_id, row_uid)
        );
        CREATE TABLE IF NOT EXISTS categorization_workflow_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          run_id TEXT NOT NULL,
          row_uid TEXT NOT NULL,
          kind TEXT NOT NULL,
          actor TEXT NOT NULL,
          actor_name TEXT,
          actor_profile TEXT,
          detail_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_events_row
          ON categorization_workflow_events(run_id, row_uid, id);
        CREATE TABLE IF NOT EXISTS categorization_analyses (
          run_id TEXT PRIMARY KEY REFERENCES executions(run_id) ON DELETE RESTRICT,
          status TEXT NOT NULL CHECK (status IN ('ouverte', 'cloturee')),
          closed_by TEXT,
          closed_by_name TEXT,
          closed_at TEXT,
          reopened_by TEXT,
          reopened_by_name TEXT,
          reopened_at TEXT,
          reopen_reason TEXT
        )
        """,
    ),
    (
        35,
        "evaluations categorisation : proposition DATR, macro",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_macro TEXT;",
    ),
    (
        36,
        "evaluations categorisation : proposition DATR, sous-macro",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_submacro TEXT;",
    ),
    (
        37,
        "evaluations categorisation : proposition DATR, motif",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_reason TEXT;",
    ),
    (
        38,
        "evaluations categorisation : proposition DATR, commentaire standard",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_comment_code TEXT;",
    ),
    (
        39,
        "evaluations categorisation : proposition DATR, auteur",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_author TEXT;",
    ),
    (
        40,
        "evaluations categorisation : proposition DATR, date",
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_updated_at TEXT;",
    ),
    (
        41,
        "evaluations categorisation : lien ticket",
        "ALTER TABLE categorization_evaluations ADD COLUMN ticket_link TEXT;",
    ),
    (
        42,
        "evaluations categorisation : macro definitive",
        "ALTER TABLE categorization_evaluations ADD COLUMN final_macro TEXT;",
    ),
    (
        43,
        "evaluations categorisation : sous-macro definitive",
        "ALTER TABLE categorization_evaluations ADD COLUMN final_submacro TEXT;",
    ),
    (
        44,
        "evaluations categorisation : commentaire definitif",
        "ALTER TABLE categorization_evaluations ADD COLUMN final_comment TEXT;",
    ),
    (
        45,
        "evaluations categorisation : validateur",
        "ALTER TABLE categorization_evaluations ADD COLUMN validated_by TEXT;",
    ),
    (
        46,
        "evaluations categorisation : date de validation",
        "ALTER TABLE categorization_evaluations ADD COLUMN validated_at TEXT;",
    ),
    (
        47,
        "evaluations categorisation : reprise des statuts rejete et valide",
        """
        UPDATE categorization_evaluations
          SET datr_reason = reason, reason = NULL, status = 'new'
          WHERE status = 'rejected';
        UPDATE categorization_evaluations
          SET final_macro = coalesce(business_macro, initial_macro),
              final_submacro = coalesce(business_submacro, initial_submacro),
              final_comment = reason
          WHERE status = 'accepted' AND final_macro IS NULL
        """,
    ),
    (
        48,
        "evaluations categorisation : taches de modification en masse par filtre (suivi de progression)",
        """
        CREATE TABLE IF NOT EXISTS categorization_bulk_jobs (
          job_id TEXT PRIMARY KEY,
          run_id TEXT NOT NULL REFERENCES executions(run_id) ON DELETE RESTRICT,
          action TEXT NOT NULL CHECK (action IN ('ccc', 'decision')),
          status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
          total INTEGER NOT NULL CHECK (total >= 0),
          processed INTEGER NOT NULL DEFAULT 0 CHECK (processed >= 0),
          error_code TEXT,
          error_detail_json TEXT,
          author TEXT NOT NULL,
          created_at TEXT NOT NULL,
          started_at TEXT,
          updated_at TEXT NOT NULL,
          ended_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_categorization_bulk_jobs_run
          ON categorization_bulk_jobs(run_id, status)
        """,
    ),
    (
        49,
        "evaluations categorisation : exports complets en tache de fond (suivi de progression)",
        """
        CREATE TABLE IF NOT EXISTS categorization_export_jobs (
          job_id TEXT PRIMARY KEY,
          run_id TEXT NOT NULL REFERENCES executions(run_id) ON DELETE RESTRICT,
          status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
          total INTEGER NOT NULL CHECK (total >= 0),
          processed INTEGER NOT NULL DEFAULT 0 CHECK (processed >= 0),
          error_code TEXT,
          author TEXT NOT NULL,
          created_at TEXT NOT NULL,
          started_at TEXT,
          updated_at TEXT NOT NULL,
          ended_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_categorization_export_jobs_run
          ON categorization_export_jobs(run_id, author, status)
        """,
    ),
    (
        50,
        "dispositions : categorie du motif (donnee incorrecte, regle obsolete, exception autorisee)",
        # NULL sur les jugements anterieurs : leur motif reste le texte libre.
        """
        ALTER TABLE dispositions ADD COLUMN reason_category TEXT
        """,
    ),
    (
        51,
        "evaluations categorisation : proposition DATR, lien ticket KURE (distinct de celui du CC&C)",
        # NULL sur les evaluations anterieures : un ticket saisi avant par le DATR reste dans ticket_link.
        "ALTER TABLE categorization_evaluations ADD COLUMN datr_ticket_link TEXT;",
    ),
]
# Regex pour détecter les migrations ADD COLUMN et extraire table + colonne.
# Couvre : ALTER TABLE <t> ADD COLUMN <col> ...
_ADD_COLUMN_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)",
    re.IGNORECASE,
)
# ---------------------------------------------------------------------------
# Moteur
# ---------------------------------------------------------------------------
def _bootstrap(conn: sqlite3.Connection) -> None:
    """Crée la table de suivi des migrations si elle n'existe pas."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          version     INTEGER PRIMARY KEY,
          description TEXT NOT NULL,
          applied_at  TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.commit()
def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    return {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    """Retourne True si la colonne existe déjà dans la table."""
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(row[1] == column for row in rows)
def _apply_migration(conn: sqlite3.Connection, version: int, description: str, sql: str) -> None:
    """Exécute une migration de façon idempotente et TRANSACTIONNELLE.
    Pour les ``ALTER TABLE ... ADD COLUMN``, vérifie d'abord que la colonne
    n'existe pas encore — comportement défensif si la base est dans un état
    intermédiaire (ex. crash lors d'un précédent démarrage).
    Pour toutes les autres migrations, exécute chaque instruction SQL dans
    une transaction explicite (``with conn``) afin de garantir l'atomicité :
    si une instruction échoue, le ROLLBACK empêche que la version soit partiellement
    appliquée et enregistrée dans ``schema_migrations``.
    Note : ``executescript()`` de sqlite3 n'est PAS utilisé car il émet un
    COMMIT implicite AVANT son exécution, ce qui casse le contrôle transactionnel.
    """
    if version == 16:
        _apply_conversation_mode_migration(conn, version, description, sql)
        return
    m = _ADD_COLUMN_RE.match(sql.strip())
    if m:
        table, column = m.group(1), m.group(2)
        if _column_exists(conn, table, column):
            return  # déjà présente, ne rien faire
        with conn:
            conn.execute(sql.rstrip(";"))
            conn.execute(
                "INSERT INTO schema_migrations(version, description) VALUES (?, ?)",
                (version, description),
            )
    else:
        # Exécution statement par statement dans une transaction unique.
        # Convention : les fichiers de migration NE DOIVENT PAS contenir de `;`
        # dans des chaînes de caractères littérales (documenter dans migrations/README.md).
        with conn:
            for statement in sql.split(";"):
                stmt = statement.strip()
                if stmt:
                    conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations(version, description) VALUES (?, ?)",
                (version, description),
            )
def _apply_conversation_mode_migration(
    conn: sqlite3.Connection,
    version: int,
    description: str,
    sql: str,
) -> None:
    """Rebuild the parent without renaming it or cascading deletion of messages."""
    if conn.in_transaction:
        raise RuntimeError("Conversation migration requires an independent connection transaction.")
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    # SQLite cannot relax NOT NULL in place. FK enforcement must be suspended
    # outside the transaction; foreign_key_check still validates before commit.
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        with conn:
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='chat_conversations'").fetchone()
            if row is not None:
                column_info = conn.execute("PRAGMA table_info(chat_conversations)").fetchall()
                columns = [item[1] for item in column_info]
                schema_objects = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE tbl_name='chat_conversations' AND type IN ('index', 'trigger') AND sql IS NOT NULL"
                ).fetchall()
                definition = row[0].split("(", 1)[1].rsplit(")", 1)[0]
                definition, count = re.subn(
                    r'(\b|["`\[])run_id["`\]]?\s+(?:VARCHAR|TEXT)(?:\(\d+\))?\s+NOT\s+NULL',
                    "run_id VARCHAR(120)",
                    definition,
                    flags=re.IGNORECASE,
                )
                run_not_null = any(item[1] == "run_id" and item[3] for item in column_info)
                if count > 1 or (run_not_null and count != 1):
                    raise RuntimeError("Unsupported run_id column definition.")
                column_additions = []
                constraint_additions = []
                if "mode" not in columns:
                    column_additions.append("mode VARCHAR(20) NOT NULL DEFAULT 'execution'")
                else:
                    definition, mode_count = re.subn(
                        r'(\b|["`\[])mode["`\]]?\s+(?:VARCHAR|TEXT)(?:\(\d+\))?'
                        r"(?:\s+NOT\s+NULL)?(?:\s+DEFAULT\s+'(?:execution|assistant)')?",
                        "mode VARCHAR(20) NOT NULL DEFAULT 'execution'",
                        definition,
                        flags=re.IGNORECASE,
                    )
                    if mode_count != 1:
                        raise RuntimeError("Unsupported mode column definition.")
                for column, column_type in (
                    ("assistant_version", "VARCHAR(10)"),
                    ("source_run_id", "VARCHAR(120)"),
                    ("source_artifact_rel", "VARCHAR(512)"),
                    ("source_sha256", "VARCHAR(64)"),
                    ("can_send_reason", "VARCHAR(50)"),
                ):
                    if column not in columns:
                        column_additions.append(f"{column} {column_type}")
                if "ck_chat_conv_mode" not in definition:
                    constraint_additions.append(
                        "CONSTRAINT ck_chat_conv_mode CHECK (mode IS NOT NULL AND mode IN ('execution', 'assistant'))"
                    )
                if "ck_chat_conv_execution_run" not in definition:
                    constraint_additions.append("CONSTRAINT ck_chat_conv_execution_run CHECK (mode = 'assistant' OR run_id IS NOT NULL)")
                if column_additions:
                    definition = ", ".join(column_additions) + ", " + definition
                if constraint_additions:
                    definition = definition.rstrip() + ", " + ", ".join(constraint_additions)
                conn.execute(f'CREATE TABLE "chat_conversations_v16" ({definition})')
                quoted_columns = ", ".join('"' + column.replace('"', '""') + '"' for column in columns)
                conn.execute(f"INSERT INTO chat_conversations_v16 ({quoted_columns}) SELECT {quoted_columns} FROM chat_conversations")
                conn.execute("DROP TABLE chat_conversations")
                conn.execute("ALTER TABLE chat_conversations_v16 RENAME TO chat_conversations")
                for (object_sql,) in schema_objects:
                    conn.execute(object_sql)
            for statement in sql.split(";"):
                if statement.strip():
                    conn.execute(statement)
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.IntegrityError("Foreign key violation during conversation migration.")
            conn.execute(
                "INSERT INTO schema_migrations(version, description) VALUES (?, ?)",
                (version, description),
            )
    finally:
        conn.execute(f"PRAGMA foreign_keys={foreign_keys}")
def run_migrations(path: Path) -> None:
    """Applique toutes les migrations non encore appliquées à la base donnée.
    Appelé par ``db.initialize()`` au démarrage.
    Idempotent : peut être appelé plusieurs fois sans danger, y compris si
    un crash a laissé la base dans un état intermédiaire.
    Chaque migration est exécutée dans une transaction explicite via
    ``_apply_migration`` : un crash au milieu d'une migration déclenche
    un ROLLBACK et laisse la version NON enregistrée dans ``schema_migrations``,
    ce qui permet de la rejouer proprement au prochain démarrage.
    """
    import logging
    _log = logging.getLogger(__name__)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    _bootstrap(conn)
    applied = _applied_versions(conn)
    for version, description, sql in sorted(MIGRATIONS, key=lambda m: m[0]):
        if version in applied:
            continue
        try:
            _apply_migration(conn, version, description, sql)
            _log.info("Migration v%s appliquée : %s", version, description)
        except Exception as exc:
            _log.error(
                "Migration v%s échouée (%s) — la base reste dans son état précédent : %s",
                version,
                description,
                exc,
            )
            conn.close()
            raise
    conn.close()

