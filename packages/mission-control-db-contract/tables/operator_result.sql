-- 12 §8. Shared only within the tenant and application owning the sealed inputs.
CREATE TABLE mission_control.operator_result (
  tenant_id uuid NOT NULL,
  cache_key text NOT NULL CHECK (cache_key ~ '^sha256:[0-9a-f]{64}$'),
  pin text NOT NULL,
  inputs jsonb NOT NULL,
  params_hash text NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  attempt integer NOT NULL,
  holder uuid NOT NULL,
  expires_at timestamptz NOT NULL,
  state text NOT NULL CHECK (state IN ('claimed','committed','refused')),
  result_hash text,
  failure jsonb,
  PRIMARY KEY (tenant_id,cache_key),
  FOREIGN KEY (run_id,address,attempt) REFERENCES mission_control.unit_attempt (run_id,address,attempt)
);
