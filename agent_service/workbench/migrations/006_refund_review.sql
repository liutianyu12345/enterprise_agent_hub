ALTER TABLE workbench_tasks DROP CONSTRAINT workbench_tasks_kind_check;
ALTER TABLE workbench_tasks ADD CONSTRAINT workbench_tasks_kind_check
    CHECK (kind IN ('template', 'change', 'refund'));

INSERT INTO workbench_tasks (
    id, applicant, reviewer, submission_key, template_id, template_version, template_name,
    parameters, reason, preflight, status, kind, created_at, updated_at
)
SELECT id, buyer, 'approver', gen_random_uuid(), 'delivery_stall_refund', 1, '物流停滞退款',
    '{}'::jsonb, buyer_request, '{}'::jsonb, status, 'refund', created_at, created_at
FROM workbench_support_refunds;

INSERT INTO workbench_events (task_id, actor, action, status, message, occurred_at)
SELECT id, buyer, 'SUBMITTED', status, '买家已提交物流停滞退款工单。', created_at
FROM workbench_support_refunds;

ALTER TABLE workbench_support_refunds DROP COLUMN status;
ALTER TABLE workbench_support_refunds ADD CONSTRAINT workbench_support_refunds_task_fk
    FOREIGN KEY (id) REFERENCES workbench_tasks(id) DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE workbench_support_turns
    ALTER COLUMN request_key DROP NOT NULL,
    ALTER COLUMN input DROP NOT NULL,
    ALTER COLUMN buyer_message DROP NOT NULL,
    ADD CHECK ((request_key IS NULL) = (buyer_message IS NULL) AND (input IS NULL) = (buyer_message IS NULL));

CREATE TABLE workbench_support_refund_ledger (
    order_id text PRIMARY KEY REFERENCES workbench_support_orders(id),
    refund_id uuid NOT NULL UNIQUE REFERENCES workbench_support_refunds(id),
    payment_id uuid NOT NULL UNIQUE,
    amount_cents integer NOT NULL CHECK (amount_cents > 0),
    created_at timestamptz NOT NULL DEFAULT now()
);
