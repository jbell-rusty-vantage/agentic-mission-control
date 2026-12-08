-- Each child relay pins its own thread, source summary and receiving generation.
CREATE TABLE mission_control.subagent_window (
  tenant_id uuid NOT NULL, run_id uuid NOT NULL, parent text NOT NULL, attempt integer NOT NULL,
  session integer NOT NULL, name text NOT NULL, generation integer NOT NULL CHECK(generation>1),
  thread_id uuid NOT NULL, summary_hash text NOT NULL, source_exchange integer NOT NULL,
  PRIMARY KEY(run_id,parent,attempt,session,name,generation),
  FOREIGN KEY(run_id,parent,attempt,session,name) REFERENCES mission_control.subagent_session(run_id,parent,attempt,session,name)
);
