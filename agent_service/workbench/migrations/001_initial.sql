CREATE TABLE workbench_sessions (
    token_hash bytea PRIMARY KEY,
    username text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX workbench_sessions_expiry ON workbench_sessions (expires_at);

CREATE TABLE workbench_tasks (
    id uuid PRIMARY KEY,
    applicant text NOT NULL,
    reviewer text NOT NULL CHECK (reviewer <> applicant),
    submission_key uuid NOT NULL,
    template_id text NOT NULL,
    template_version integer NOT NULL,
    template_name text NOT NULL,
    parameters jsonb NOT NULL,
    reason text NOT NULL,
    preflight jsonb NOT NULL,
    status text NOT NULL CHECK (status IN (
        'PENDING_APPROVAL', 'QUEUED', 'RUNNING', 'SUCCEEDED', 'REJECTED',
        'FAILED', 'TIMED_OUT', 'NEEDS_CONFIRMATION'
    )),
    run_count smallint NOT NULL DEFAULT 0 CHECK (run_count BETWEEN 0 AND 1),
    worker_token uuid,
    lease_until timestamptz,
    deadline_at timestamptz,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    UNIQUE (applicant, submission_key),
    CHECK ((status = 'RUNNING') = (worker_token IS NOT NULL)),
    CHECK ((worker_token IS NULL) = (lease_until IS NULL)),
    CHECK ((run_count = 0) = (started_at IS NULL))
);
CREATE INDEX workbench_tasks_applicant_created ON workbench_tasks (applicant, created_at DESC, id DESC);
CREATE INDEX workbench_tasks_reviewer_status ON workbench_tasks (reviewer, status, created_at DESC);
CREATE INDEX workbench_tasks_ready ON workbench_tasks (updated_at, id) WHERE status = 'QUEUED';
CREATE INDEX workbench_tasks_active_deadline ON workbench_tasks (deadline_at) WHERE status IN ('QUEUED', 'RUNNING');

CREATE TABLE workbench_reviews (
    task_id uuid PRIMARY KEY REFERENCES workbench_tasks(id),
    reviewer text NOT NULL,
    approved boolean NOT NULL,
    comment text NOT NULL CHECK (char_length(btrim(comment)) BETWEEN 1 AND 500),
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE workbench_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id uuid NOT NULL REFERENCES workbench_tasks(id),
    actor text NOT NULL,
    action text NOT NULL,
    status text NOT NULL,
    message text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX workbench_events_task_cursor ON workbench_events (task_id, id);
