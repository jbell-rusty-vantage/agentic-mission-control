-- A group owns one selection generation across all its signed and reserved destinations.
CREATE TABLE mission_control.fork_group(
 tenant_id uuid NOT NULL, id uuid PRIMARY KEY,
 source_run uuid NOT NULL REFERENCES mission_control.run(id), actor uuid NOT NULL, act uuid NOT NULL,
 plan_hash text NOT NULL, plan jsonb NOT NULL, signed_destinations jsonb NOT NULL,
 selected uuid, generation integer NOT NULL DEFAULT 1, selection_act uuid, created_at timestamptz NOT NULL DEFAULT now()
);
