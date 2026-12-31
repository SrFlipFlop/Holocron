"""SQLite schema and upgrade composition; no dependency on workers or HTTP views."""
import sqlite3

from .urls import work_identity_for_url

CONSULTATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS consultations (
    id INTEGER PRIMARY KEY,
    question TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting',
    answer TEXT,
    uncertainty TEXT,
    citations_json TEXT NOT NULL DEFAULT '[]',
    disagreement INTEGER NOT NULL DEFAULT 0,
    weak_evidence INTEGER NOT NULL DEFAULT 0,
    model TEXT,
    created_at TEXT NOT NULL,
    answered_at TEXT
);
"""

JOBS_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    item_id INTEGER UNIQUE REFERENCES source_items(id),
    status TEXT NOT NULL DEFAULT 'waiting',
    created_at TEXT NOT NULL,
    lease_until TEXT, last_error TEXT,
    priority INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT, claim_token TEXT, refresh_requested INTEGER NOT NULL DEFAULT 0,
    acquisition_scope TEXT NOT NULL DEFAULT 'restricted',
    blocked_host TEXT, blocked_host_reason TEXT, blocked_host_approvable INTEGER NOT NULL DEFAULT 0,
    blocked_size_limit INTEGER, blocked_size_declared INTEGER, next_max_bytes INTEGER,
    task_type TEXT NOT NULL DEFAULT 'source_analysis',
    topic TEXT, inputs TEXT,
    consultation_id INTEGER UNIQUE REFERENCES consultations(id),
    exercise_id INTEGER UNIQUE REFERENCES exercises(id),
    UNIQUE(topic, inputs),
    CHECK ((task_type='source_analysis' AND item_id IS NOT NULL AND topic IS NULL AND consultation_id IS NULL AND exercise_id IS NULL)
        OR (task_type='topic_compilation' AND item_id IS NULL AND topic IS NOT NULL AND inputs IS NOT NULL AND consultation_id IS NULL AND exercise_id IS NULL)
        OR (task_type='consultation' AND item_id IS NULL AND topic IS NULL AND inputs IS NULL AND consultation_id IS NOT NULL AND exercise_id IS NULL)
        OR (task_type='exercise' AND item_id IS NULL AND topic IS NULL AND inputs IS NULL AND consultation_id IS NULL AND exercise_id IS NOT NULL))
);
"""

CORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_pause (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    reason TEXT NOT NULL,
    retry_at TEXT
);
CREATE TABLE IF NOT EXISTS source_items (
    id INTEGER PRIMARY KEY,
    canonical_url TEXT NOT NULL UNIQUE,
    original_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'captured',
    created_at TEXT NOT NULL,
    arxiv_id TEXT,
    arxiv_version TEXT,
    doi TEXT,
    canonical_link TEXT,
    title_fingerprint TEXT,
    primary_outbound_url TEXT,
    author TEXT
);
CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES source_items(id),
    original_url TEXT NOT NULL,
    note TEXT NOT NULL,
    provenance TEXT NOT NULL DEFAULT 'manual capture',
    captured_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topic_drafts (
    id INTEGER PRIMARY KEY,
    topic TEXT NOT NULL,
    inputs TEXT NOT NULL,
    claims TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(topic, inputs)
);
""" + CONSULTATIONS_SCHEMA + JOBS_SCHEMA + """
CREATE TABLE IF NOT EXISTS source_versions (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES source_items(id),
    title TEXT NOT NULL,
    publisher TEXT NOT NULL,
    published_at TEXT,
    observed_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    extraction_version TEXT NOT NULL,
    canonical_link TEXT,
    title_fingerprint TEXT,
    primary_outbound_url TEXT,
    author TEXT,
    UNIQUE(item_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES source_versions(id),
    ordinal INTEGER NOT NULL,
    text TEXT NOT NULL,
    UNIQUE(version_id, ordinal)
);
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL UNIQUE REFERENCES source_versions(id),
    brief_summary TEXT NOT NULL,
    detailed_summary TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS takeaways (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    text TEXT NOT NULL,
    passage_ordinal INTEGER NOT NULL,
    supported INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS capture_batches (
    id INTEGER PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS capture_batch_entries (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES capture_batches(id),
    ordinal INTEGER NOT NULL,
    submitted_url TEXT NOT NULL,
    outcome TEXT NOT NULL,
    item_id INTEGER REFERENCES source_items(id),
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS source_associations (
    id INTEGER PRIMARY KEY,
    origin_item_id INTEGER NOT NULL REFERENCES source_items(id),
    target_item_id INTEGER NOT NULL REFERENCES source_items(id),
    relation TEXT NOT NULL DEFAULT 'direct_source_recovery',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(origin_item_id, target_item_id)
);
CREATE TABLE IF NOT EXISTS recovery_drafts (
    item_id INTEGER PRIMARY KEY REFERENCES source_items(id),
    target_url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    attribution TEXT NOT NULL DEFAULT '',
    coverage TEXT NOT NULL DEFAULT 'excerpt',
    source_text TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    client_token TEXT NOT NULL DEFAULT '',
    client_seq INTEGER NOT NULL DEFAULT 0,
    confirm_token TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS recovery_confirmations (
    confirm_token TEXT PRIMARY KEY,
    origin_item_id INTEGER NOT NULL REFERENCES source_items(id),
    target_item_id INTEGER NOT NULL REFERENCES source_items(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recovery_confirmations_origin ON recovery_confirmations(origin_item_id);
CREATE INDEX IF NOT EXISTS idx_captures_item_provenance ON captures(item_id, provenance);
CREATE INDEX IF NOT EXISTS idx_source_associations_target_relation ON source_associations(target_item_id, relation);
CREATE INDEX IF NOT EXISTS idx_capture_batch_entries_batch_ordinal ON capture_batch_entries(batch_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_takeaways_analysis_ordinal ON takeaways(analysis_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_claims_analysis_id ON claims(analysis_id);
"""

RUNTIME_TABLE = """
CREATE TABLE IF NOT EXISTS runtime_settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    analysis_enabled INTEGER NOT NULL DEFAULT 0,
    discovery_enabled INTEGER NOT NULL DEFAULT 0,
    auto_approve_personal_links INTEGER NOT NULL DEFAULT 1,
    respect_personal_robots INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT 'gpt-6.2-sol',
    provider TEXT NOT NULL DEFAULT 'chatgpt',
    agy_model TEXT NOT NULL DEFAULT '',
    agy_consented_at TEXT,
    allowed_hosts TEXT NOT NULL DEFAULT '',
    plan_consented_at TEXT,
    hosts_approved_at TEXT,
    updated_at TEXT,
    last_analysis_at TEXT,
    last_analysis_status TEXT,
    last_analysis_error TEXT,
    last_discovery_at TEXT,
    last_discovery_status TEXT,
    last_discovery_error TEXT,
    mcp_enabled INTEGER NOT NULL DEFAULT 0,
    mcp_token_hash TEXT NOT NULL DEFAULT '',
    reading_budget_minutes INTEGER NOT NULL DEFAULT 15
)
"""

PERSONAL_HOSTS_TABLE = """
CREATE TABLE IF NOT EXISTS personal_approved_hosts (
    host TEXT PRIMARY KEY,
    approved_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
)
"""

ACTIVITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS processing_attempts (
    id INTEGER PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id),
    item_id INTEGER REFERENCES source_items(id),
    source_version_id INTEGER REFERENCES source_versions(id),
    task_type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'inference',
    status TEXT NOT NULL,
    outcome TEXT,
    provider TEXT,
    model TEXT,
    billing_mode TEXT NOT NULL DEFAULT 'unknown',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    claim_token TEXT,
    provider_event_id TEXT,
    usage_origin TEXT NOT NULL DEFAULT 'unavailable',
    usage_unit TEXT,
    input_quantity INTEGER,
    output_quantity INTEGER,
    total_quantity INTEGER,
    cached_input_quantity INTEGER,
    reasoning_output_quantity INTEGER,
    estimate_input_quantity INTEGER,
    estimate_output_quantity INTEGER,
    estimate_unit TEXT,
    cost_usd REAL,
    cost_origin TEXT NOT NULL DEFAULT 'unavailable',
    usage_note TEXT,
    rate_limit_note TEXT,
    retry_at TEXT,
    observed_retry_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_processing_attempts_provider_event
    ON processing_attempts(provider, provider_event_id)
    WHERE provider IS NOT NULL AND provider_event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_processing_attempts_started_at
    ON processing_attempts(started_at);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_task_type
    ON processing_attempts(task_type);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_job_id
    ON processing_attempts(job_id);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_job_status
    ON processing_attempts(job_id, status);
CREATE INDEX IF NOT EXISTS idx_processing_attempts_stage_claim
    ON processing_attempts(stage, claim_token);
"""

SOCIAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS pasted_posts (
    id INTEGER PRIMARY KEY,
    post_id INTEGER REFERENCES source_items(id),
    article_id INTEGER REFERENCES source_items(id),
    permalink TEXT NOT NULL,
    title TEXT NOT NULL,
    attribution TEXT NOT NULL,
    commentary TEXT NOT NULL,
    coverage TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    CHECK(post_id IS NOT NULL OR article_id IS NOT NULL),
    CHECK(post_id <> article_id)
);
CREATE INDEX IF NOT EXISTS pasted_post_item ON pasted_posts(post_id);
CREATE INDEX IF NOT EXISTS pasted_article_item ON pasted_posts(article_id);
CREATE TABLE IF NOT EXISTS social_post_contexts (
    item_id INTEGER PRIMARY KEY REFERENCES source_items(id),
    platform TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    commentary TEXT NOT NULL DEFAULT '',
    commentary_coverage TEXT NOT NULL DEFAULT 'excerpt',
    observed_at TEXT NOT NULL,
    resolution_state TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    context_kind TEXT NOT NULL DEFAULT 'social',
    discovery_method TEXT NOT NULL DEFAULT ''
);
"""

PAGE_VERSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS page_versions (
 id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES knowledge_pages(id),
 body TEXT NOT NULL, citations TEXT NOT NULL, human_edited INTEGER NOT NULL,
 proposal_id INTEGER UNIQUE REFERENCES proposals(id), created_at TEXT NOT NULL,
 draft_id INTEGER UNIQUE REFERENCES topic_drafts(id),
 CHECK ((proposal_id IS NULL) <> (draft_id IS NULL))
);
"""

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
 id INTEGER PRIMARY KEY, analysis_id INTEGER NOT NULL UNIQUE REFERENCES analyses(id),
 topic TEXT NOT NULL, body TEXT NOT NULL, base_version INTEGER,
 claims TEXT NOT NULL, findings TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS knowledge_pages (id INTEGER PRIMARY KEY, topic TEXT NOT NULL UNIQUE);
""" + PAGE_VERSIONS_SCHEMA + """
CREATE TABLE IF NOT EXISTS draft_reviews (
 id INTEGER PRIMARY KEY, draft_id INTEGER NOT NULL REFERENCES topic_drafts(id),
 decision TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_draft_reviews ON draft_reviews(draft_id,id);
CREATE TABLE IF NOT EXISTS review_decisions (
 id INTEGER PRIMARY KEY, proposal_id INTEGER NOT NULL REFERENCES proposals(id),
 decision TEXT NOT NULL, topic TEXT NOT NULL, body TEXT NOT NULL,
 findings TEXT NOT NULL, citations TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topic_choices (
 item_id INTEGER PRIMARY KEY REFERENCES source_items(id), topic TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topic_aliases (
 original TEXT PRIMARY KEY, topic TEXT NOT NULL
);
CREATE VIEW IF NOT EXISTS grouped_pages AS
 SELECT p.id, p.topic AS title, COALESCE(alias.topic,p.topic) AS topic
 FROM knowledge_pages p LEFT JOIN topic_aliases alias ON alias.original=p.topic;
CREATE VIEW IF NOT EXISTS grouped_proposals AS
 SELECT p.id, p.analysis_id, p.status, COALESCE(d.citations,p.claims) AS citations, v.item_id, v.title,
        COALESCE(t.topic, alias.topic, d.topic, p.topic) AS topic
 FROM proposals p JOIN analyses a ON a.id=p.analysis_id JOIN source_versions v ON v.id=a.version_id
 LEFT JOIN review_decisions d ON d.id=(SELECT id FROM review_decisions WHERE proposal_id=p.id ORDER BY id DESC LIMIT 1)
 LEFT JOIN topic_aliases alias ON alias.original=COALESCE(d.topic,p.topic)
 LEFT JOIN topic_choices t ON t.item_id=v.item_id;
CREATE VIEW IF NOT EXISTS topic_memberships AS
 SELECT topic, item_id FROM grouped_proposals
 UNION
 SELECT COALESCE(t.topic,kp.topic), sv.item_id FROM grouped_pages kp
 JOIN page_versions pv ON pv.id=(SELECT id FROM page_versions WHERE page_id=kp.id ORDER BY id DESC LIMIT 1)
 JOIN json_each(pv.citations) c
 JOIN source_versions sv ON sv.id=json_extract(c.value, '$.version')
 LEFT JOIN topic_choices t ON t.item_id=sv.item_id;
CREATE INDEX IF NOT EXISTS idx_page_versions_page_id ON page_versions(page_id, id);
CREATE INDEX IF NOT EXISTS idx_review_decisions_proposal_id ON review_decisions(proposal_id, id);
"""

DISCOVERY_SCHEMA = """
CREATE TABLE IF NOT EXISTS discovery_sources (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE,
 terms_url TEXT NOT NULL, owner TEXT NOT NULL DEFAULT 'owner',
 kind TEXT NOT NULL DEFAULT 'feed', auth_method TEXT NOT NULL DEFAULT 'none',
 interval INTEGER NOT NULL, keywords TEXT NOT NULL, approved_at TEXT NOT NULL,
 next_poll TEXT NOT NULL, last_success TEXT, etag TEXT, last_modified TEXT,
 cursor TEXT, last_error TEXT, failures INTEGER NOT NULL DEFAULT 0,
 lease_until TEXT, claim_token TEXT
);
CREATE TABLE IF NOT EXISTS discoveries (
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES discovery_sources(id),
 native_id TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES source_items(id),
 title TEXT NOT NULL, excerpt TEXT NOT NULL, author TEXT NOT NULL,
 published_at TEXT, updated_at TEXT, observed_at TEXT NOT NULL,
 relevance TEXT NOT NULL, novelty TEXT NOT NULL,
 UNIQUE(source_id, native_id)
);
CREATE INDEX IF NOT EXISTS idx_discoveries_item_id ON discoveries(item_id, id);
"""

KEV_SCHEMA = '''
CREATE TABLE IF NOT EXISTS kev_revisions (
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES discovery_sources(id),
 cve TEXT NOT NULL, fingerprint TEXT NOT NULL, version_id INTEGER NOT NULL REFERENCES source_versions(id),
 catalog_version TEXT NOT NULL, released_at TEXT NOT NULL, observed_at TEXT NOT NULL,
 record TEXT NOT NULL, UNIQUE(source_id,cve,observed_at)
);
'''

LEARNING_SCHEMA = """
-- Owner judgments: one row per subject and marked state; absence means unmarked.
-- Sources are keyed by source item (stable across source versions). Topics are
-- keyed by name and resolved through topic_aliases on read, like draft reviews.
CREATE TABLE IF NOT EXISTS learning_progress (
 id INTEGER PRIMARY KEY,
 subject_kind TEXT NOT NULL,
 item_id INTEGER REFERENCES source_items(id),
 topic TEXT,
 state TEXT NOT NULL CHECK(state IN ('explored','understood','applied')),
 marked_at TEXT NOT NULL,
 CHECK ((subject_kind='source' AND item_id IS NOT NULL AND topic IS NULL)
     OR (subject_kind='topic' AND item_id IS NULL AND topic IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_progress_source
 ON learning_progress(item_id, state) WHERE subject_kind='source';
CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_progress_topic
 ON learning_progress(topic, state) WHERE subject_kind='topic';
-- Append-only activity history, separate from the owner's current judgments.
CREATE TABLE IF NOT EXISTS learning_activity (
 id INTEGER PRIMARY KEY,
 subject_kind TEXT NOT NULL,
 item_id INTEGER REFERENCES source_items(id),
 topic TEXT,
 event TEXT NOT NULL,
 state TEXT,
 created_at TEXT NOT NULL,
 CHECK ((subject_kind='source' AND item_id IS NOT NULL AND topic IS NULL)
     OR (subject_kind='topic' AND item_id IS NULL AND topic IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_learning_activity_item ON learning_activity(item_id, id);
CREATE INDEX IF NOT EXISTS idx_learning_activity_topic ON learning_activity(topic, id);
CREATE TRIGGER IF NOT EXISTS learning_activity_no_update BEFORE UPDATE ON learning_activity
BEGIN SELECT RAISE(ABORT, 'learning activity is append-only'); END;
CREATE TRIGGER IF NOT EXISTS learning_activity_no_delete BEFORE DELETE ON learning_activity
BEGIN SELECT RAISE(ABORT, 'learning activity is append-only'); END;
-- Recall prompts are identified by their evidence (page, cited version, passage,
-- claim text) so an unchanged citation keeps its prompt and flag across revisions.
CREATE TABLE IF NOT EXISTS recall_prompts (
 id INTEGER PRIMARY KEY,
 page_id INTEGER NOT NULL REFERENCES knowledge_pages(id),
 version_id INTEGER NOT NULL REFERENCES source_versions(id),
 passage_id INTEGER NOT NULL REFERENCES passages(id),
 claim TEXT NOT NULL,
 prompt TEXT NOT NULL,
 created_at TEXT NOT NULL,
 flagged_at TEXT,
 UNIQUE(page_id, version_id, passage_id, claim)
);
-- Private, append-only attempts pinned to the page revision they were taken from.
CREATE TABLE IF NOT EXISTS recall_attempts (
 id INTEGER PRIMARY KEY,
 prompt_id INTEGER NOT NULL REFERENCES recall_prompts(id),
 page_version_id INTEGER NOT NULL REFERENCES page_versions(id),
 claim_key INTEGER NOT NULL,
 subject_kind TEXT NOT NULL,
 item_id INTEGER REFERENCES source_items(id),
 topic TEXT,
 outcome TEXT NOT NULL CHECK(outcome IN ('answered','skipped')),
 answer TEXT,
 created_at TEXT NOT NULL,
 CHECK ((subject_kind='source' AND item_id IS NOT NULL AND topic IS NULL)
     OR (subject_kind='topic' AND item_id IS NULL AND topic IS NOT NULL)),
 CHECK ((outcome='answered') = (answer IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_recall_attempts_item ON recall_attempts(item_id, id);
CREATE INDEX IF NOT EXISTS idx_recall_attempts_topic ON recall_attempts(topic, id);
CREATE TRIGGER IF NOT EXISTS recall_attempts_no_update BEFORE UPDATE ON recall_attempts
BEGIN SELECT RAISE(ABORT, 'recall attempts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS recall_attempts_no_delete BEFORE DELETE ON recall_attempts
BEGIN SELECT RAISE(ABORT, 'recall attempts are append-only'); END;
"""

SCHEDULE_COLUMNS = {'timezone': "TEXT NOT NULL DEFAULT 'UTC'", 'hours_start': "TEXT NOT NULL DEFAULT '00:00'",
           'hours_end': "TEXT NOT NULL DEFAULT '00:00'", 'workload_cap': 'INTEGER'}

def initialize_scheduling(connection):
    nested = connection.in_transaction
    if nested:
        connection.execute('SAVEPOINT scheduling_initialize')
    else:
        connection.execute('BEGIN IMMEDIATE')
    try:
        present = {row[1] for row in connection.execute('PRAGMA table_info(runtime_settings)')}
        for name, definition in SCHEDULE_COLUMNS.items():
            if name not in present:
                connection.execute(f'ALTER TABLE runtime_settings ADD COLUMN {name} {definition}')
        new_auth_pause = not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_auth_pause'"
        ).fetchone()
        connection.execute(
            'CREATE TABLE IF NOT EXISTS provider_auth_pause (id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL)'
        )
        if new_auth_pause and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_pause'"
        ).fetchone():
            connection.execute(
                "INSERT OR IGNORE INTO provider_auth_pause(id,reason) "
                "SELECT id,reason FROM provider_pause "
                "WHERE reason LIKE 'Provider HTTP 401%' OR reason LIKE 'Provider HTTP 403%'"
            )
        connection.execute('CREATE TABLE IF NOT EXISTS process_now (job_id INTEGER PRIMARY KEY REFERENCES jobs(id))')
        connection.execute(
            'CREATE TABLE IF NOT EXISTS analysis_admissions '
            '(id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), admitted_at TEXT NOT NULL)'
        )
        if 'claim_token' not in {row[1] for row in connection.execute('PRAGMA table_info(analysis_admissions)')}:
            connection.execute('ALTER TABLE analysis_admissions ADD COLUMN claim_token TEXT')
        connection.execute('CREATE INDEX IF NOT EXISTS admission_time ON analysis_admissions(admitted_at)')
        connection.execute(
            'CREATE INDEX IF NOT EXISTS idx_analysis_admissions_claim_token '
            'ON analysis_admissions(claim_token) WHERE claim_token IS NOT NULL'
        )
        connection.execute(
            'CREATE TABLE IF NOT EXISTS automatic_failures '
            '(job_id INTEGER PRIMARY KEY REFERENCES jobs(id), failures INTEGER NOT NULL)'
        )
        if nested:
            connection.execute('RELEASE SAVEPOINT scheduling_initialize')
        else:
            connection.commit()
    except Exception:
        if nested:
            connection.execute('ROLLBACK TO SAVEPOINT scheduling_initialize')
            connection.execute('RELEASE SAVEPOINT scheduling_initialize')
        elif connection.in_transaction:
            connection.rollback()
        raise

def initialize_runtime(connection):
    """Ensure durable runtime settings and status storage exists with safe defaults."""
    connection.execute(RUNTIME_TABLE)
    connection.execute(PERSONAL_HOSTS_TABLE)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(runtime_settings)")}
    if "explanation_depth" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN explanation_depth TEXT NOT NULL DEFAULT 'fuller'")
    if "auto_approve_personal_links" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN auto_approve_personal_links INTEGER NOT NULL DEFAULT 1")
    if "respect_personal_robots" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN respect_personal_robots INTEGER NOT NULL DEFAULT 0")
    if "mcp_enabled" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN mcp_enabled INTEGER NOT NULL DEFAULT 0")
    if "mcp_token_hash" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN mcp_token_hash TEXT NOT NULL DEFAULT ''")
    if "reading_budget_minutes" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN reading_budget_minutes INTEGER NOT NULL DEFAULT 15")
    if "provider" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN provider TEXT NOT NULL DEFAULT 'chatgpt'")
    if "agy_model" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN agy_model TEXT NOT NULL DEFAULT ''")
    if "agy_consented_at" not in columns:
        connection.execute("ALTER TABLE runtime_settings ADD COLUMN agy_consented_at TEXT")
    connection.execute("INSERT OR IGNORE INTO runtime_settings (id) VALUES (1)")
    initialize_scheduling(connection)

def initialize_activity(connection):
    """Ensure durable processing attempt and usage tables exist."""
    connection.executescript(ACTIVITY_SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(processing_attempts)")}
    if "observed_retry_at" not in columns:
        connection.execute("ALTER TABLE processing_attempts ADD COLUMN observed_retry_at TEXT")

def initialize_social(connection):
    """Ensure social_post_contexts exists and conservatively migrate legacy rows."""
    connection.executescript(SOCIAL_SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(social_post_contexts)")}
    missing = {
        "commentary_coverage": "TEXT NOT NULL DEFAULT 'excerpt'",
        "context_kind": "TEXT NOT NULL DEFAULT 'social'",
        "discovery_method": "TEXT NOT NULL DEFAULT ''",
    }
    if any(col not in columns for col in missing):
        started = not connection.in_transaction
        if started:
            connection.execute("BEGIN IMMEDIATE")
        else:
            connection.execute("SAVEPOINT social_commentary_coverage_migration")
        try:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(social_post_contexts)")}
            for col, decl in missing.items():
                if col not in columns:
                    connection.execute(f"ALTER TABLE social_post_contexts ADD COLUMN {col} {decl}")
                    if col == "commentary_coverage":
                        connection.execute(
                            "UPDATE social_post_contexts SET commentary_coverage = 'truncated' WHERE length(commentary) >= 40000"
                        )
        except Exception:
            if started:
                connection.rollback()
            else:
                connection.execute("ROLLBACK TO SAVEPOINT social_commentary_coverage_migration")
                connection.execute("RELEASE SAVEPOINT social_commentary_coverage_migration")
            raise
        else:
            if started:
                connection.commit()
            else:
                connection.execute("RELEASE SAVEPOINT social_commentary_coverage_migration")

HN_SCHEMA = '''
CREATE TABLE IF NOT EXISTS hn_sources (
 source_id INTEGER PRIMARY KEY REFERENCES discovery_sources(id), story_limit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS hn_stories (
 source_id INTEGER NOT NULL REFERENCES discovery_sources(id), native_id TEXT NOT NULL,
 story_url TEXT NOT NULL, linked_url TEXT, context TEXT NOT NULL,
 PRIMARY KEY(source_id,native_id)
);
'''

EXERCISES_SCHEMA = """
-- Suggested practical exercises for a learning subject and an owner goal (#76).
-- The goal and evidence are snapshotted when requested; result_json holds the
-- validated suggestion. Reflections are private and never leave this database.
CREATE TABLE IF NOT EXISTS exercises (
 id INTEGER PRIMARY KEY,
 subject_kind TEXT NOT NULL,
 item_id INTEGER REFERENCES source_items(id),
 topic TEXT,
 goal_id INTEGER NOT NULL REFERENCES priorities(id),
 goal_title TEXT NOT NULL,
 goal_description TEXT NOT NULL DEFAULT '',
 evidence_json TEXT NOT NULL DEFAULT '[]',
 status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting','suggested','insufficient')),
 result_json TEXT,
 explanation TEXT,
 model TEXT,
 created_at TEXT NOT NULL,
 answered_at TEXT,
 completed_at TEXT,
 CHECK ((subject_kind='source' AND item_id IS NOT NULL AND topic IS NULL)
     OR (subject_kind='topic' AND item_id IS NULL AND topic IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_exercises_item ON exercises(item_id, id);
CREATE INDEX IF NOT EXISTS idx_exercises_topic ON exercises(topic, id);
CREATE TABLE IF NOT EXISTS exercise_reflections (
 exercise_id INTEGER PRIMARY KEY REFERENCES exercises(id),
 body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 4000),
 updated_at TEXT NOT NULL
);
"""

PRIORITIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS priorities (
 id INTEGER PRIMARY KEY,
 kind TEXT NOT NULL CHECK(kind IN ('interest','project','goal','question')),
 title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
 description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 2000),
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_priorities_state ON priorities(archived_at, kind, id);
"""

# Optional revisits (#75): at most one row per subject; dismissing deletes it.
# Request/postpone/dismiss are recorded in learning_activity, never here.
REVISITS_SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_revisits (
 id INTEGER PRIMARY KEY,
 subject_kind TEXT NOT NULL,
 item_id INTEGER REFERENCES source_items(id),
 topic TEXT,
 due_at TEXT NOT NULL,
 requested_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 CHECK ((subject_kind='source' AND item_id IS NOT NULL AND topic IS NULL)
     OR (subject_kind='topic' AND item_id IS NULL AND topic IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_revisits_source ON learning_revisits(item_id) WHERE subject_kind='source';
CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_revisits_topic ON learning_revisits(topic) WHERE subject_kind='topic';
CREATE INDEX IF NOT EXISTS idx_learning_revisits_due ON learning_revisits(due_at);
"""

# Generated ratings and owner corrections are stored independently: recalculation rewrites only
# rating_assessments, while rating_corrections changes only through explicit owner action.
RATINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS rating_assessments (
 item_id INTEGER NOT NULL REFERENCES source_items(id),
 dimension TEXT NOT NULL CHECK(dimension IN ('quality','novelty','alignment','usefulness')),
 score INTEGER CHECK(score IS NULL OR score BETWEEN 1 AND 5),
 reason TEXT NOT NULL,
 evidence_json TEXT NOT NULL DEFAULT '[]',
 fingerprint TEXT NOT NULL,
 computed_at TEXT NOT NULL,
 PRIMARY KEY(item_id, dimension)
);
CREATE TABLE IF NOT EXISTS rating_corrections (
 item_id INTEGER NOT NULL REFERENCES source_items(id),
 dimension TEXT NOT NULL CHECK(dimension IN ('quality','novelty','alignment','usefulness')),
 score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5),
 note TEXT NOT NULL DEFAULT '' CHECK(length(note) <= 500),
 corrected_at TEXT NOT NULL,
 PRIMARY KEY(item_id, dimension)
);
"""

# Reading selections (#71): one unsuperseded selection per period (local day) at a time; items keep the
# rank, estimate, ranking components and explanation shown to the owner, and when they were opened.
READING_SCHEMA = """
CREATE TABLE IF NOT EXISTS reading_selections (
 id INTEGER PRIMARY KEY,
 period TEXT NOT NULL,
 budget_minutes INTEGER NOT NULL CHECK(budget_minutes BETWEEN 1 AND 1440),
 total_minutes INTEGER NOT NULL CHECK(total_minutes >= 0),
 candidate_count INTEGER NOT NULL CHECK(candidate_count >= 0),
 notes_json TEXT NOT NULL DEFAULT '[]',
 created_at TEXT NOT NULL,
 superseded_at TEXT,
 refill_pending INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reading_selections_state ON reading_selections(superseded_at, id);
CREATE TABLE IF NOT EXISTS reading_selection_items (
 selection_id INTEGER NOT NULL REFERENCES reading_selections(id),
 item_id INTEGER NOT NULL REFERENCES source_items(id),
 rank INTEGER NOT NULL CHECK(rank >= 1),
 minutes INTEGER NOT NULL CHECK(minutes >= 1),
 words INTEGER NOT NULL CHECK(words >= 0),
 partial INTEGER NOT NULL CHECK(partial IN (0,1)),
 over_budget INTEGER NOT NULL DEFAULT 0 CHECK(over_budget IN (0,1)),
 score REAL NOT NULL,
 components_json TEXT NOT NULL,
 explanation_json TEXT NOT NULL,
 opened_at TEXT,
 PRIMARY KEY(selection_id, item_id),
 UNIQUE(selection_id, rank)
);
CREATE INDEX IF NOT EXISTS idx_reading_selection_items_item ON reading_selection_items(item_id, opened_at);
"""

# Reading feedback (#72): current owner feedback per item (a "more/less like this" reaction and/or a
# dismissal) kept apart from the append-only history of every explicit choice. Feedback never touches
# source content, rating corrections or priorities.
READING_FEEDBACK_SCHEMA = """
CREATE TABLE IF NOT EXISTS reading_feedback (
 item_id INTEGER PRIMARY KEY REFERENCES source_items(id),
 reaction TEXT CHECK(reaction IS NULL OR reaction IN ('more','less')),
 reacted_at TEXT,
 dismissed_at TEXT,
 CHECK(reaction IS NOT NULL OR dismissed_at IS NOT NULL),
 CHECK((reaction IS NULL) = (reacted_at IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_reading_feedback_reacted ON reading_feedback(reacted_at) WHERE reaction IS NOT NULL;
CREATE TABLE IF NOT EXISTS reading_feedback_events (
 id INTEGER PRIMARY KEY,
 item_id INTEGER NOT NULL REFERENCES source_items(id),
 action TEXT NOT NULL CHECK(action IN ('more','less','clear','dismiss','restore')),
 selection_id INTEGER REFERENCES reading_selections(id),
 created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reading_feedback_events_item ON reading_feedback_events(item_id, id);
"""


DUPLICATES_SCHEMA = """
CREATE TABLE IF NOT EXISTS duplicate_candidates (
    id INTEGER PRIMARY KEY,
    item_a_id INTEGER NOT NULL REFERENCES source_items(id),
    item_b_id INTEGER NOT NULL REFERENCES source_items(id),
    primary_item_id INTEGER NOT NULL REFERENCES source_items(id),
    confidence TEXT NOT NULL CHECK(confidence IN ('deterministic', 'high', 'medium')),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'merged', 'dismissed')),
    created_at TEXT NOT NULL,
    decided_at TEXT,
    CHECK(item_a_id < item_b_id),
    CHECK(primary_item_id = item_a_id OR primary_item_id = item_b_id),
    UNIQUE(item_a_id, item_b_id)
);
CREATE INDEX IF NOT EXISTS idx_duplicate_candidates_status ON duplicate_candidates(status, id);
CREATE INDEX IF NOT EXISTS idx_duplicate_candidates_a ON duplicate_candidates(item_a_id, status);
CREATE INDEX IF NOT EXISTS idx_duplicate_candidates_b ON duplicate_candidates(item_b_id, status);
CREATE TABLE IF NOT EXISTS duplicate_convergences (
    id INTEGER PRIMARY KEY,
    secondary_item_id INTEGER NOT NULL REFERENCES source_items(id),
    primary_item_id INTEGER NOT NULL REFERENCES source_items(id),
    mode TEXT NOT NULL CHECK(mode IN ('auto', 'manual')),
    confidence TEXT NOT NULL CHECK(confidence IN ('deterministic', 'high', 'medium')),
    reason TEXT NOT NULL,
    prior_item_status TEXT NOT NULL,
    prior_job_status TEXT,
    converged_at TEXT NOT NULL,
    reverted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_duplicate_convergences_secondary ON duplicate_convergences(secondary_item_id, id);
CREATE INDEX IF NOT EXISTS idx_duplicate_convergences_primary ON duplicate_convergences(primary_item_id, id);
"""


def initialize_connection(connection):
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(CORE_SCHEMA + REVIEW_SCHEMA + DISCOVERY_SCHEMA + HN_SCHEMA + KEV_SCHEMA + LEARNING_SCHEMA + PRIORITIES_SCHEMA + EXERCISES_SCHEMA + REVISITS_SCHEMA + RATINGS_SCHEMA + READING_SCHEMA + READING_FEEDBACK_SCHEMA + DUPLICATES_SCHEMA)
    initialize_runtime(connection)
    initialize_activity(connection)
    initialize_social(connection)
    if connection.in_transaction:
        connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("BEGIN IMMEDIATE")
    try:
        if not any(row[1] == "draft_id" for row in connection.execute("PRAGMA table_info(page_versions)")):
            # Keep version IDs and the topic_memberships view intact across the rebuild.
            connection.execute("CREATE TEMP TABLE saved_pages AS SELECT * FROM page_versions")
            connection.execute("DROP TABLE page_versions")
            connection.execute(PAGE_VERSIONS_SCHEMA)
            columns = "id,page_id,body,citations,human_edited,proposal_id,created_at"
            connection.execute(f"INSERT INTO page_versions ({columns}) SELECT {columns} FROM saved_pages")
            connection.execute("DROP TABLE saved_pages")
            connection.execute("CREATE INDEX idx_page_versions_page_id ON page_versions(page_id,id)")
        version_columns = {row[1] for row in connection.execute("PRAGMA table_info(source_versions)")}
        if "coverage" not in version_columns:
            connection.execute("ALTER TABLE source_versions ADD COLUMN coverage TEXT NOT NULL DEFAULT 'excerpt'")
            connection.execute("UPDATE source_versions SET coverage='abstract-only' WHERE extraction_version='arxiv-abstract-v1'")
        if "content_fingerprint" not in version_columns:
            connection.execute("ALTER TABLE source_versions ADD COLUMN content_fingerprint TEXT")
            connection.execute("UPDATE source_versions SET content_fingerprint=fingerprint")
        if "provenance" not in version_columns:
            connection.execute("ALTER TABLE source_versions ADD COLUMN provenance TEXT NOT NULL DEFAULT 'fetched'")
        if "provenance_note" not in version_columns:
            connection.execute("ALTER TABLE source_versions ADD COLUMN provenance_note TEXT NOT NULL DEFAULT ''")
        for name, declaration in (
            ("canonical_link", "TEXT"),
            ("title_fingerprint", "TEXT"),
            ("primary_outbound_url", "TEXT"),
            ("author", "TEXT"),
        ):
            if name not in version_columns:
                connection.execute(f"ALTER TABLE source_versions ADD COLUMN {name} {declaration}")
        if "outbound_links_json" not in version_columns:
            connection.execute("ALTER TABLE source_versions ADD COLUMN outbound_links_json TEXT NOT NULL DEFAULT '[]'")
        selection_columns = {row[1] for row in connection.execute("PRAGMA table_info(reading_selections)")}
        if "refill_pending" not in selection_columns:
            # Set when a dismissal frees time in today's selection; the next view fills it (#72).
            connection.execute("ALTER TABLE reading_selections ADD COLUMN refill_pending INTEGER NOT NULL DEFAULT 0")
        analysis_columns = {row[1] for row in connection.execute("PRAGMA table_info(analyses)")}
        if "explanation_depth" not in analysis_columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN explanation_depth TEXT")
        if "primary_source_json" not in analysis_columns:
            connection.execute("ALTER TABLE analyses ADD COLUMN primary_source_json TEXT")
        review_columns = {row[1] for row in connection.execute("PRAGMA table_info(review_decisions)")}
        if "citations" not in review_columns:
            connection.execute("ALTER TABLE review_decisions ADD COLUMN citations TEXT NOT NULL DEFAULT '[]'")
        draft_columns = {row[1] for row in connection.execute("PRAGMA table_info(recovery_drafts)")}
        for name, declaration in {
            "revision": "INTEGER NOT NULL DEFAULT 0",
            "active": "INTEGER NOT NULL DEFAULT 1",
            "client_token": "TEXT NOT NULL DEFAULT ''",
            "client_seq": "INTEGER NOT NULL DEFAULT 0",
            "confirm_token": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if name not in draft_columns:
                connection.execute(f"ALTER TABLE recovery_drafts ADD COLUMN {name} {declaration}")
        job_columns = [row[1] for row in connection.execute("PRAGMA table_info(jobs)")]
        if not {"task_type", "consultation_id", "exercise_id"}.issubset(job_columns):
            # Rebuild to allow topic subjects, consultations and exercises. Keep primary keys referenced by history.
            connection.execute(JOBS_SCHEMA.replace("EXISTS jobs", "EXISTS upgraded_jobs"))
            names = ", ".join(job_columns)
            connection.execute(f"INSERT INTO upgraded_jobs ({names}) SELECT {names} FROM jobs")
            connection.execute("DROP TABLE jobs")
            connection.execute("ALTER TABLE upgraded_jobs RENAME TO jobs")
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("Broken reference during job migration")
        job_columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        for name, declaration in (
            ("blocked_size_limit", "INTEGER"),
            ("blocked_size_declared", "INTEGER"),
            ("next_max_bytes", "INTEGER"),
        ):
            if name not in job_columns:
                connection.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")
        item_columns = {row[1] for row in connection.execute("PRAGMA table_info(source_items)")}
        for name, declaration in (
            ("arxiv_id", "TEXT"),
            ("arxiv_version", "TEXT"),
            ("doi", "TEXT"),
            ("canonical_link", "TEXT"),
            ("title_fingerprint", "TEXT"),
            ("primary_outbound_url", "TEXT"),
            ("author", "TEXT"),
        ):
            if name not in item_columns:
                connection.execute(f"ALTER TABLE source_items ADD COLUMN {name} {declaration}")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_source_items_arxiv_id "
            "ON source_items(arxiv_id) WHERE arxiv_id IS NOT NULL"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_source_items_doi "
            "ON source_items(doi) WHERE doi IS NOT NULL"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_source_items_canonical_link "
            "ON source_items(canonical_link) WHERE canonical_link IS NOT NULL"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_source_items_title_fingerprint "
            "ON source_items(title_fingerprint) WHERE title_fingerprint IS NOT NULL"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_source_items_primary_outbound_url "
            "ON source_items(primary_outbound_url) WHERE primary_outbound_url IS NOT NULL"
        )
        backfill_rows = connection.execute(
            "SELECT id, canonical_url, arxiv_id, arxiv_version, doi FROM source_items "
            "WHERE (arxiv_id IS NULL AND lower(canonical_url) LIKE '%arxiv.org/%') "
            "OR (doi IS NULL AND lower(canonical_url) LIKE '%doi.org/%')"
        ).fetchall()
        for row_id, raw_canon, cur_arxiv, cur_ver, cur_doi in backfill_rows:
            try:
                ident = work_identity_for_url(raw_canon)
            except ValueError:
                continue
            new_arxiv = cur_arxiv or ident.arxiv_id
            new_ver = cur_ver or ident.arxiv_version
            new_doi = cur_doi or ident.doi
            if (new_arxiv, new_ver, new_doi) != (cur_arxiv, cur_ver, cur_doi):
                connection.execute(
                    "UPDATE source_items SET arxiv_id = ?, arxiv_version = ?, doi = ? WHERE id = ?",
                    (new_arxiv, new_ver, new_doi, row_id),
                )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status_lease ON jobs(status, lease_until)")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_claim_token ON jobs(claim_token) WHERE claim_token IS NOT NULL"
        )
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")
