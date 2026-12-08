-- One pinned handoff per receiving generation. Retries reopen the original revision.
CREATE TABLE mission_control.memory_use (
 tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
 session integer NOT NULL, version bigint NOT NULL,
 PRIMARY KEY(run_id,address,attempt,session),
 FOREIGN KEY(run_id,address,attempt,version) REFERENCES mission_control.memory_version(run_id,address,attempt,version)
);
