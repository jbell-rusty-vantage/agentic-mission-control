-- Called under the scope and attempt locks at the native session boundary.
CREATE FUNCTION mission_control.budget_wait_condition(p_run uuid,p_address text,p_attempt integer,p_session integer,p_wait text,p_condition text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE account mission_control.run_money_account%ROWTYPE; hold mission_control.budget_waiter%ROWTYPE;
  spent numeric; point jsonb; saved jsonb; pos bigint;
BEGIN
  SELECT * INTO account FROM mission_control.run_money_account WHERE run_id=p_run FOR UPDATE;
  IF NOT FOUND THEN RETURN; END IF;
  IF p_condition='resumed' THEN
    SELECT * INTO hold FROM mission_control.budget_waiter WHERE run_id=p_run AND address=p_address
      AND attempt=p_attempt AND session=p_session AND wait_id=p_wait AND state='released' FOR UPDATE;
    IF FOUND THEN
      pos:=mission_control.command_event(p_run,p_address,p_attempt,'budget.readmitted',
         jsonb_build_object('task',hold.task,'generation',hold.generation,'wake',hold.wake));
      UPDATE mission_control.budget_waiter SET state='consumed',consumed=pos WHERE task=hold.task;
    END IF;
    RETURN;
  END IF;
  SELECT coalesce(sum(amount_usd),0) INTO spent FROM mission_control.money_posting WHERE run_id=p_run;
  IF p_condition<>'paused' OR account.maximum_usd>spent THEN RETURN; END IF;
  SELECT coalesce(max(generation),0)+1 INTO hold.generation FROM mission_control.budget_waiter
    WHERE run_id=p_run AND address=p_address AND attempt=p_attempt;
  SELECT jsonb_build_object('key',key,'position',position,'facts',facts) INTO point FROM mission_control.entry
    WHERE run_id=p_run AND unit_address=p_address AND attempt=p_attempt AND session=p_session AND sub=''
      AND kind='point' AND state='closed' ORDER BY seq DESC LIMIT 1;
  SELECT jsonb_build_object('plan_hash',a.plan_hash,'configuration_hash',a.configuration_hash,
      'placements',a.sessions->-1->'placements','point',point) INTO saved
    FROM mission_control.unit_attempt a WHERE a.run_id=p_run AND a.address=p_address AND a.attempt=p_attempt;
  saved:=saved||jsonb_build_object('workspace_hash',(SELECT snapshot_hash FROM mission_control.budget_workspace
    WHERE run_id=p_run AND address=p_address AND attempt=p_attempt AND session=p_session AND wait_id=p_wait));
  hold.task:=gen_random_uuid(); hold.origin:=gen_random_uuid(); hold.expires_at:=now()+interval '30 days';
  hold.display:=jsonb_build_object('task',hold.task,'origin',hold.origin,'generation',hold.generation,
    'account',p_run,'payer',account.payer,'metric','USD','account_version',account.version,
    'ceiling',account.maximum_usd::text,'minimum_exclusive',spent::text,'address',p_address,
    'attempt',p_attempt,'session',p_session,'saved',saved,'expires_at',hold.expires_at);
  hold.display_hash:='sha256:'||encode(sha256(convert_to(hold.display::text,'UTF8')),'hex');
  pos:=mission_control.command_event(p_run,p_address,p_attempt,'budget.waiting',
    jsonb_build_object('task',hold.task,'origin',hold.origin,'generation',hold.generation,'display_hash',hold.display_hash));
  INSERT INTO mission_control.stage_request(tenant_id,request_ref,run_id,address,attempt,reviewer,version,question,choices,request_kind)
    VALUES(account.tenant_id,hold.task,p_run,p_address,p_attempt,account.payer,hold.generation,
      'Raise the displayed run USD ceiling to re-admit this unit?', '["raise_budget"]','budget');
  INSERT INTO mission_control.budget_waiter(tenant_id,task,origin,run_id,address,attempt,session,wait_id,generation,
    display,display_hash,expires_at,state,opened) VALUES(account.tenant_id,hold.task,hold.origin,p_run,p_address,
    p_attempt,p_session,p_wait,hold.generation,hold.display,hold.display_hash,hold.expires_at,'parked',pos);
END $$;
