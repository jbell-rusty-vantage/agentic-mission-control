-- 05-engine, section 8, Table `accepted_head`: the accepted revision of each output of a unit: the stand-in of 13's accepted head, with the columns step 2 needs.
CREATE TABLE mission_control.accepted_head (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL,
  address text NOT NULL,
  output text NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text,
  attempt integer NOT NULL,
  accepted_at timestamptz NOT NULL,
  PRIMARY KEY (run_id, address, output),
  FOREIGN KEY (run_id, address) REFERENCES mission_control.unit (run_id, address)
);
