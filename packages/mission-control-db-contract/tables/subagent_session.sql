-- One lifetime allocation in the caller's sealed stage attempt. Only work may allocate.
CREATE TABLE mission_control.subagent_session (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, profile text NOT NULL, profile_hash text NOT NULL,
  path text NOT NULL CHECK(path IN ('native','tool')), thread_id uuid NOT NULL,
  state text NOT NULL CHECK(state IN ('requested','running','waiting_caller','waiting_person','finished','closed')),
  exchange integer NOT NULL CHECK(exchange>0), created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(run_id,parent,attempt,session,name),
  FOREIGN KEY(run_id,parent,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt)
);
