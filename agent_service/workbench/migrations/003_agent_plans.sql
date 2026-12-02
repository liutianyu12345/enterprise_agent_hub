ALTER TABLE workbench_tasks DROP CONSTRAINT workbench_tasks_status_check;
ALTER TABLE workbench_tasks ADD CONSTRAINT workbench_tasks_status_check CHECK (status IN (
    'CLARIFICATION', 'VALIDATING', 'NEEDS_REVIEW', 'RETURNED',
    'PENDING_APPROVAL', 'QUEUED', 'RUNNING', 'SUCCEEDED', 'REJECTED',
    'FAILED', 'TIMED_OUT', 'NEEDS_CONFIRMATION'
));
ALTER TABLE workbench_tasks ADD COLUMN kind text NOT NULL DEFAULT 'template' CHECK (kind IN ('template', 'change'));
ALTER TABLE workbench_tasks ADD COLUMN tenant text NOT NULL DEFAULT 'demo';

CREATE TABLE workbench_changes (
    task_id uuid PRIMARY KEY REFERENCES workbench_tasks(id),
    inputs jsonb NOT NULL,
    intent jsonb NOT NULL DEFAULT '{}'::jsonb,
    questions jsonb NOT NULL DEFAULT '[]'::jsonb,
    current_version integer,
    requested_by text NOT NULL,
    planning_token uuid,
    planning_until timestamptz,
    diagnosis jsonb,
    CHECK ((planning_token IS NULL) = (planning_until IS NULL))
);
CREATE INDEX workbench_tasks_validating ON workbench_tasks (updated_at, id) WHERE status = 'VALIDATING';

CREATE TABLE workbench_plan_versions (
    task_id uuid NOT NULL REFERENCES workbench_changes(task_id),
    version integer NOT NULL CHECK (version > 0),
    digest text NOT NULL CHECK (length(digest) = 64),
    material jsonb NOT NULL,
    executable boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (task_id, version),
    UNIQUE (task_id, version, digest)
);
ALTER TABLE workbench_changes ADD FOREIGN KEY (task_id, current_version)
    REFERENCES workbench_plan_versions(task_id, version);

ALTER TABLE workbench_reviews ADD COLUMN version integer NOT NULL DEFAULT 0;
ALTER TABLE workbench_reviews ADD COLUMN plan_digest text;
ALTER TABLE workbench_reviews ADD COLUMN decision text;
UPDATE workbench_reviews SET decision = CASE WHEN approved THEN 'approve' ELSE 'reject' END;
ALTER TABLE workbench_reviews ALTER COLUMN decision SET NOT NULL;
ALTER TABLE workbench_reviews ADD CHECK (decision IN ('approve', 'reject', 'return') AND approved = (decision = 'approve'));
ALTER TABLE workbench_reviews ADD CHECK (
    (version = 0 AND plan_digest IS NULL) OR (version > 0 AND plan_digest IS NOT NULL)
);
ALTER TABLE workbench_reviews DROP CONSTRAINT workbench_reviews_pkey;
ALTER TABLE workbench_reviews ADD PRIMARY KEY (task_id, version);
ALTER TABLE workbench_reviews ADD FOREIGN KEY (task_id, version, plan_digest)
    REFERENCES workbench_plan_versions(task_id, version, digest);

CREATE TABLE workbench_test_resources (
    tenant text NOT NULL,
    environment text NOT NULL,
    service text NOT NULL,
    replicas integer NOT NULL CHECK (replicas >= 1),
    replica_quota integer NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    monitoring boolean NOT NULL,
    events jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant, environment, service)
);
INSERT INTO workbench_test_resources (tenant, environment, service, replicas, replica_quota, monitoring, events)
VALUES ('demo', 'staging', 'order-service', 2, 8, true,
        '[{"reason":"FailedScheduling","count":1,"message":"样本事件记录了一次调度失败"}]');

CREATE TABLE workbench_change_executions (
    task_id uuid PRIMARY KEY,
    version integer NOT NULL,
    plan_digest text NOT NULL,
    tenant text NOT NULL,
    handler text,
    status text NOT NULL CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'TIMED_OUT', 'NEEDS_CONFIRMATION')),
    result jsonb,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    FOREIGN KEY (task_id, version, plan_digest) REFERENCES workbench_plan_versions(task_id, version, digest)
);

CREATE TABLE workbench_diagnostics (
    id uuid PRIMARY KEY,
    tenant text NOT NULL,
    applicant text NOT NULL,
    prompt text NOT NULL,
    report jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
