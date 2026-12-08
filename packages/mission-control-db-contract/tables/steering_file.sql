-- Immutable file granted by its uploader to an exact command destination.
CREATE TABLE mission_control.steering_file (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  attempt integer NOT NULL,
  generation integer NOT NULL,
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  ref text NOT NULL,
  hash text NOT NULL,
  PRIMARY KEY (run_id,address,attempt,generation,actor,ref),
  FOREIGN KEY (tenant_id,hash) REFERENCES mission_control.blob(tenant_id,hash)
);
