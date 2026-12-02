CREATE TABLE workbench_applicants (
    username text PRIMARY KEY CHECK (
        username ~ '^[a-z][a-z0-9_]{2,23}$' AND username NOT IN ('applicant', 'approver', 'system')
    ),
    password_salt bytea NOT NULL CHECK (octet_length(password_salt) = 16),
    password_hash bytea NOT NULL CHECK (octet_length(password_hash) = 32),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
