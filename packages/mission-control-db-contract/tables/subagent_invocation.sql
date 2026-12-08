-- The caller's session and verified child subpath fence a provider's tool-call ID.
CREATE TABLE mission_control.subagent_invocation (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, actor text NOT NULL, call_id text NOT NULL, digest text NOT NULL,
  reply jsonb NOT NULL, PRIMARY KEY(run_id,parent,attempt,session,actor,call_id),
  FOREIGN KEY(run_id,parent,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt)
);
