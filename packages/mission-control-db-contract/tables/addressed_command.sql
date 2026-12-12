-- One request per actor. Applied commands are the worker's durable, replayable mailbox.
CREATE TABLE mission_control.addressed_command (
  tenant_id uuid NOT NULL,
  run_id uuid NOT NULL REFERENCES mission_control.run(id),
  address text NOT NULL,
  attempt integer NOT NULL,
  generation integer NOT NULL,
  actor uuid NOT NULL REFERENCES mission_control.principal(id),
  request_id text NOT NULL,
  -- The operation the command was accepted under, whose right its sender must still hold (2.1.0).
  operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_]{0,39}$'),
  kind text NOT NULL CHECK (kind IN ('tell','add_context','interrupt','relay','pause','resume','stop','raise_budget')),
  payload jsonb NOT NULL,
  digest text NOT NULL,
  received bigint NOT NULL,
  seen bigint,
  applied bigint,
  disposition text NOT NULL CHECK (disposition IN ('accepted','applied','stopped','stale','revoked','unsupported_target')),
  claimant uuid,
  driver integer[],
  expires_at timestamptz,
  boundary text,
  PRIMARY KEY (tenant_id,actor,request_id)
);
CREATE INDEX addressed_command_delivery ON mission_control.addressed_command(run_id,address,attempt,generation,received);
