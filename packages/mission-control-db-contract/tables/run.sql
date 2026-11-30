-- 05-engine, section 8, Table `run`: one row for each run: its status, its end and the counter of its journal's positions.
CREATE TABLE mission_control.run (
  tenant_id uuid NOT NULL,
  id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  configuration_hash text NOT NULL CHECK (configuration_hash ~ '^sha256:[0-9a-f]{64}$'),
  parent_run_id uuid REFERENCES mission_control.run (id),
  root_run_id uuid NOT NULL REFERENCES mission_control.run (id),
  status text NOT NULL CHECK (status IN ('pending', 'active', 'paused', 'ended')),
  result text CHECK (result IN ('completed', 'failed', 'stopped')),
  accepted boolean,
  sponsor_id uuid,
  position bigint NOT NULL DEFAULT 0 CHECK (position >= 0),
  created_at timestamptz NOT NULL,
  started_at timestamptz,
  ended_at timestamptz,
  PRIMARY KEY (id),
  CHECK ((result IS NULL) = (status <> 'ended')),
  CHECK ((accepted IS NULL) = (status <> 'ended')),
  CHECK ((sponsor_id IS NULL) = (status = 'pending')),
  CHECK ((started_at IS NULL) = (status = 'pending')),
  CHECK ((ended_at IS NULL) = (status <> 'ended'))
);
CREATE INDEX run_tenant_status ON mission_control.run (tenant_id, status);
