-- 14 §8. One signed winner at each displayed round, replayable by the original request.
CREATE TABLE mission_control.checkpoint_resolution (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  round integer NOT NULL CHECK(round > 0),
  actor uuid NOT NULL,
  request_id text NOT NULL,
  argument_hash text NOT NULL,
  receipt jsonb NOT NULL,
  PRIMARY KEY (tenant_id,run_id,address,round),
  UNIQUE(tenant_id,actor,request_id)
);
