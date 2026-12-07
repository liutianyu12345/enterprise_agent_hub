CREATE TABLE workbench_support_orders (
    id text PRIMARY KEY,
    buyer text NOT NULL,
    title text NOT NULL,
    paid_cents integer NOT NULL CHECK (paid_cents > 0),
    delivery_status text NOT NULL CHECK (delivery_status IN ('IN_TRANSIT', 'DELIVERED')),
    last_event text NOT NULL,
    last_event_at timestamptz NOT NULL,
    UNIQUE (buyer, id)
);

INSERT INTO workbench_support_orders (id, buyer, title, paid_cents, delivery_status, last_event, last_event_at)
VALUES
    ('O-1001', 'applicant', '无线鼠标', 12900, 'IN_TRANSIT', '包裹已离开华北转运中心', now() - interval '4 days'),
    ('O-1002', 'applicant', '桌面收纳盒', 8900, 'IN_TRANSIT', '包裹已到达本地配送站', now() - interval '2 hours');

CREATE TABLE workbench_support_conversations (
    buyer text PRIMARY KEY,
    selected_order_id text,
    pending_action text CHECK (pending_action IN ('tracking', 'refund_info', 'refund')),
    FOREIGN KEY (buyer, selected_order_id) REFERENCES workbench_support_orders(buyer, id)
);

CREATE TABLE workbench_support_turns (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    buyer text NOT NULL REFERENCES workbench_support_conversations(buyer),
    request_key uuid NOT NULL,
    input jsonb NOT NULL,
    buyer_message text NOT NULL,
    reply jsonb NOT NULL,
    UNIQUE (buyer, request_key)
);
CREATE INDEX workbench_support_turns_history ON workbench_support_turns (buyer, id DESC);

CREATE TABLE workbench_support_refunds (
    id uuid PRIMARY KEY,
    buyer text NOT NULL,
    order_id text NOT NULL UNIQUE,
    amount_cents integer NOT NULL CHECK (amount_cents > 0),
    status text NOT NULL DEFAULT 'PENDING_APPROVAL',
    policy_version text NOT NULL,
    buyer_request text NOT NULL,
    evidence jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (buyer, order_id) REFERENCES workbench_support_orders(buyer, id)
);
