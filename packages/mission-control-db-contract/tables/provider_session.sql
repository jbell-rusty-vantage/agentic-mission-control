-- 06-provider-port-and-deep-agents-adapter, section 8, Table `provider_session`: one row for each session the checkpoint store has driven: its newest driver.
CREATE TABLE mission_control.provider_session (
  tenant_id uuid NOT NULL,
  thread_id text NOT NULL CHECK (char_length(thread_id) <= 64),
  driver_drive integer NOT NULL CHECK (driver_drive >= 1),
  driver_attempt integer NOT NULL CHECK (driver_attempt >= 1),
  claimed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, thread_id)
);
