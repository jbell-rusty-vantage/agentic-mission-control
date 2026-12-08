-- An immutable session handoff from the same unit and attempt at a recorded cutoff.
CREATE TABLE mission_control.memory_version (
 tenant_id uuid NOT NULL, run_id uuid NOT NULL, address text NOT NULL, attempt integer NOT NULL,
 version bigint NOT NULL, session integer NOT NULL, body_hash text NOT NULL,
 PRIMARY KEY(run_id,address,attempt,version),
 FOREIGN KEY(run_id,address,attempt) REFERENCES mission_control.unit_attempt(run_id,address,attempt)
);
