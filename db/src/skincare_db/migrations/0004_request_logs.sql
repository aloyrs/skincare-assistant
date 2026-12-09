-- One row per question asked. Written by the API server (PR 12);
-- read by the eval reports and the dashboard (PR 23).

CREATE TABLE request_logs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz NOT NULL DEFAULT now(),

    question        text NOT NULL,
    status          text NOT NULL DEFAULT 'ok'
                    CHECK (status IN ('ok', 'refused', 'no_match', 'error')),

    model           text,                -- Claude model that answered
    input_tokens    integer CHECK (input_tokens >= 0),
    output_tokens   integer CHECK (output_tokens >= 0),
    cost_usd        numeric(10, 6) CHECK (cost_usd >= 0),
    latency_ms      integer CHECK (latency_ms >= 0),

    tools_used      text[] NOT NULL DEFAULT '{}',
    cache_hit       boolean NOT NULL DEFAULT false,
    error           text
);

-- The dashboard and reports read recent rows first.
CREATE INDEX request_logs_created_at_idx ON request_logs (created_at);
