-- read_sponsor
SELECT tenant_id,sponsor_id FROM mission_control.run WHERE id=%s;

-- scope_transaction
SELECT set_config('mc.tenant_id',%s,true);

-- invite_reviewer
INSERT INTO mission_control.stage_request
(tenant_id,request_ref,run_id,address,attempt,reviewer,version,question,choices)
VALUES (%s,%s,%s,%s,1,%s,1,%s,%s);
