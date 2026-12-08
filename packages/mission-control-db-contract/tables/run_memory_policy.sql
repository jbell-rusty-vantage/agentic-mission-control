-- Freeze stage-memory access for each sealed run. Historical seals default to enabled.
CREATE TABLE mission_control.run_memory_policy (
 tenant_id uuid NOT NULL, run_id uuid PRIMARY KEY REFERENCES mission_control.effective_run_configuration(run_id),
 enabled boolean NOT NULL
);
