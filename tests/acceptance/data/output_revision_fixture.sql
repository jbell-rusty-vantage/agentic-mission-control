-- append_entries
SELECT mission_control.append_entries(%s,'write',1,1,NULL,%s,%s);

-- scope_client
SELECT set_config('mc.tenant_id',%s,false);

-- seed_tenant
INSERT INTO mission_control.tenant (id,application,slug) VALUES (%s,'fixture','s1');

-- seed_run
INSERT INTO mission_control.run
(tenant_id,id,workflow_id,configuration_hash,root_run_id,status,sponsor_id,started_at,created_at)
VALUES (%s,%s,%s,%s,%s,'active',%s,now(),now());

-- seed_unit
INSERT INTO mission_control.unit
(tenant_id,run_id,address,stage,kind,parent,scope,configuration_hash,status,attempt,updated_at)
VALUES (%s,%s,'write','write','agent','','',%s,'running',1,now());

-- seed_attempt
INSERT INTO mission_control.unit_attempt
(tenant_id,run_id,address,attempt,plan,plan_hash,configuration_hash,repair_turns,queue_class,admitted_at)
VALUES (%s,%s,'write',1,'{}',%s,%s,1,'agent',now());

-- read_historical_body
SELECT body_hash,body_inline FROM mission_control.entry
WHERE run_id=%s AND key='submission:historical';

-- count_revisions
SELECT count(*) FROM mission_control.output_revision;

-- work_role
SET ROLE mc_unit;

-- read_revisions
SELECT revision_id,revision,hash FROM mission_control.output_revision
WHERE run_id=%s ORDER BY revision;

-- count_outcomes
SELECT count(*) FROM mission_control.submit_outcome;

-- read_dispositions
SELECT outcome, count(*), count(revision_id)
FROM mission_control.submit_outcome GROUP BY outcome ORDER BY outcome;

-- mark_settled
UPDATE mission_control.unit SET status='accepted' WHERE run_id=%s AND address='write';
