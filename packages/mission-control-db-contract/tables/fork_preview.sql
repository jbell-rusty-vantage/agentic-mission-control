-- 15 §5.2. Scope and expiration of a fork preview; the canonical bytes reside in custody.
CREATE TABLE mission_control.fork_preview (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  actor uuid NOT NULL,
  request_id text NOT NULL,
  request_hash text NOT NULL,
  plan_hash text NOT NULL,
  expires_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id,id),
  UNIQUE (tenant_id,actor,request_id)
);
