-- A new selection with unchanged bytes can have zero destination intents.
CREATE TABLE mission_control.export_delivery (
 tenant_id uuid NOT NULL, selection bigint PRIMARY KEY REFERENCES mission_control.export_selection(seq),
 key uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(), state text NOT NULL DEFAULT 'pending'
    CHECK (state IN ('pending','reconciling','delivered','refused')),
 claim_id uuid, retry_at timestamptz NOT NULL DEFAULT now(), receipt jsonb
);
