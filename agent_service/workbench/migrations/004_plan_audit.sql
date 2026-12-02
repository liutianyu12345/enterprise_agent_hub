CREATE FUNCTION workbench_freeze_plan_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'workbench plan versions are append-only';
END;
$$;
CREATE TRIGGER workbench_plan_version_immutable
    BEFORE UPDATE OR DELETE ON workbench_plan_versions
    FOR EACH ROW EXECUTE FUNCTION workbench_freeze_plan_version();

CREATE TABLE workbench_plan_attempts (
    task_id uuid NOT NULL REFERENCES workbench_changes(task_id),
    version integer NOT NULL CHECK (version > 0),
    planning_token uuid NOT NULL,
    attempt integer NOT NULL CHECK (attempt BETWEEN 1 AND 3),
    material jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (task_id, version, planning_token, attempt)
);

CREATE TABLE workbench_change_reconciliations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id uuid NOT NULL,
    version integer NOT NULL,
    actor text NOT NULL,
    observation jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (task_id, version) REFERENCES workbench_plan_versions(task_id, version)
);
CREATE INDEX workbench_reconciliations_task ON workbench_change_reconciliations (task_id, id DESC);
