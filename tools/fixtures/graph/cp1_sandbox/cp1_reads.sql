-- as_owner
SET ROLE mc_owner;

-- tenant
SELECT set_config('mc.tenant_id', $1, false);

-- run_configuration
SELECT tenant_id, stage_configurations FROM mission_control.effective_run_configuration WHERE run_id=$1;

-- sandbox_rows
SELECT * FROM mission_control.sandbox WHERE run_id=$1 ORDER BY created_at;

-- exit_events
SELECT host, outcome, secrets, fixture, at FROM mission_control.exit_event WHERE sandbox_id=$1 ORDER BY at;

-- sandbox_count
SELECT count(*) AS n FROM mission_control.sandbox;
