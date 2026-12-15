-- 04-launch, section 8, Function `decide_launch(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> TABLE (repeated boolean,
-- decision_id uuid, decision_kind text, sponsor_id uuid)`: internal; the Launch gate's part of 05's start_run,
-- in its transaction: the decision order, the launch decision, the approval used, the run's principal, the
-- audit row and the event `launch.decided` (left unpositioned: start_run's last statement numbers it).
CREATE FUNCTION mission_control.decide_launch(p_run_id uuid, p_decision_id uuid, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text)
RETURNS TABLE (repeated boolean, decision_id uuid, decision_kind text, sponsor_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
#variable_conflict use_column
DECLARE
  v_status text;
  v_result text;
  v_hash text;
  v_a mission_control.approval%ROWTYPE;
  v_effective text;
  v_changed integer;
  v_parent mission_control.launch_decision%ROWTYPE;
  v_policy mission_control.launch_policy_rule%ROWTYPE;
BEGIN
  -- Guard 1.
  IF p_decision_id IS NULL OR p_audit_id IS NULL OR p_subject_id IS NULL
     OR jsonb_typeof(p_actor_chain) IS DISTINCT FROM 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR jsonb_typeof(p_authority) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'start_invalid',
      DETAIL = json_build_object('run_id', p_run_id)::text;
  END IF;
  -- Guard 2: the run's row, locked first (the order of locks).
  SELECT r.status, r.result, r.configuration_hash INTO v_status, v_result, v_hash
  FROM mission_control.run r WHERE r.id = p_run_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'RUN_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'run_id', p_run_id)::text;
  END IF;
  -- Guard 3.
  IF v_status IN ('active', 'paused') THEN
    RETURN QUERY SELECT true, d.id, d.kind, d.sponsor_id
      FROM mission_control.launch_decision d WHERE d.run_id = p_run_id;
    RETURN;
  END IF;
  IF v_status = 'ended' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'RUN_NOT_PENDING',
      DETAIL = json_build_object('reason', 'ended', 'run_id', p_run_id, 'run_result', v_result)::text;
  END IF;
  -- Only the atomic covered reservation can authorize a child without a new person decision.
  SELECT d.* INTO v_parent FROM mission_control.stage_call s JOIN mission_control.launch_decision d
    ON d.id=s.parent_decision_id AND d.run_id=s.run_id
    WHERE s.callee_run_id=p_run_id AND s.run_id=p_subject_id AND NOT s.cancel_requested;
  IF FOUND THEN
    IF EXISTS(SELECT FROM effective_run_configuration c WHERE c.run_id=p_run_id
      AND jsonb_path_exists(c.graph::jsonb,'$.exports[*].publish[*]')) THEN
      RAISE EXCEPTION USING ERRCODE='MC400', MESSAGE='APPROVAL_REQUIRED',
        DETAIL=json_build_object('reason','no_approval','configuration_hash',v_hash)::text;
    END IF;
    INSERT INTO mission_control.launch_decision(id,tenant_id,run_id,kind,configuration_hash,
      approval_id,parent_run_id,sponsor_id,request_id) VALUES(p_decision_id,mission_control.current_tenant(),
      p_run_id,'covered',v_hash,v_parent.approval_id,v_parent.run_id,v_parent.sponsor_id,p_request_id);
    INSERT INTO mission_control.principal(id,tenant_id,kind,issuer,issuer_subject,written_by,created_at)
      VALUES(p_run_id,mission_control.current_tenant(),'run','mission-control/run',p_run_id::text,'start_run',now());
    PERFORM mission_control.write_audit_row(p_audit_id,p_operation,p_request_id,p_subject_id,p_actor_chain,
      p_authority,p_decision_id,NULL,NULL,'started',jsonb_build_object('run_id',p_run_id),NULL);
    PERFORM mission_control.append_event(p_run_id,'','launch.decided','',0,jsonb_build_object(
      'approval',v_parent.approval_id,'launch_decision',p_decision_id,'parent_decision',v_parent.id));
    RETURN QUERY SELECT false,p_decision_id,'covered'::text,v_parent.sponsor_id;
    RETURN;
  END IF;
  -- Guard 4 is the offer's, from build step 13.
  -- An explicit answer takes precedence. Never apply a policy to a refused or revoked run.
  -- reading: "the run's sealed hash" is the run's configuration_hash, the effective run configuration's whole hash
  SELECT * INTO v_a FROM mission_control.approval a WHERE a.run_id = p_run_id AND a.kind = 'one_start';
  IF FOUND THEN
    v_effective := mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now());
  END IF;
  IF v_effective='pending' AND p_operation='launch_start'
     AND operation_granted_in(p_authority->'operations',p_operation) THEN
    v_policy:=mission_control.launch_delegation(p_run_id,p_subject_id,p_actor_chain,p_authority);
    IF v_policy.rule_id IS NOT NULL THEN
      -- Close the unanswered offer without inventing a human answer.
      UPDATE mission_control.approval SET state='lapsed' WHERE id=v_a.id AND state='pending';
      IF NOT FOUND THEN RAISE EXCEPTION 'launch offer changed' USING ERRCODE='40001'; END IF;
      INSERT INTO mission_control.launch_decision(id,tenant_id,run_id,kind,configuration_hash,
        rule_id,policy_version,sponsor_id,request_id)
        VALUES(p_decision_id,current_tenant(),p_run_id,'policy',v_hash,
          v_policy.rule_id,v_policy.version,p_subject_id,p_request_id);
      INSERT INTO mission_control.principal(id,tenant_id,kind,issuer,issuer_subject,written_by,created_at)
        VALUES(p_run_id,current_tenant(),'run','mission-control/run',p_run_id::text,'start_run',now());
      PERFORM mission_control.write_audit_row(p_audit_id,p_operation,p_request_id,p_subject_id,p_actor_chain,
        p_authority,p_decision_id,v_policy.rule_id,v_policy.version,'started',
        jsonb_build_object('run_id',p_run_id,'configuration_hash',v_hash,'act',v_policy.conditions->>'act'),NULL);
      PERFORM mission_control.append_event(p_run_id,'','launch.decided','',0,
        jsonb_build_object('launch_decision',p_decision_id,'rule_id',v_policy.rule_id,'policy_version',v_policy.version));
      RETURN QUERY SELECT false,p_decision_id,'policy'::text,p_subject_id;
      RETURN;
    END IF;
  END IF;
  IF v_effective IS DISTINCT FROM 'approved' OR v_a.configuration_hash IS DISTINCT FROM v_hash THEN
    -- A5 step 3 f: start_refusal, from the run's one-start approval.
    IF v_a.id IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REQUIRED',
        DETAIL = json_build_object('reason', 'no_approval', 'configuration_hash', v_hash)::text;
    ELSIF v_effective = 'lapsed' AND v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSIF v_effective = 'lapsed' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    ELSIF v_effective = 'revoked' AND v_a.answer = 'no' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', 'declined', 'approval_id', v_a.id, 'answered_by', v_a.answered_by,
          'answered_at', v_a.answered_at)::text;
    ELSIF v_effective = 'revoked' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', 'revoked', 'approval_id', v_a.id, 'revoked_by', v_a.revoked_by,
          'revoked_at', v_a.revoked_at)::text;
    ELSIF v_effective = 'used' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
        DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
    ELSIF v_effective = 'approved' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
        DETAIL = json_build_object('reason', 'configuration', 'approved_hash', v_a.configuration_hash,
          'named_hash', v_hash)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REQUIRED',
        DETAIL = json_build_object('reason', 'pending', 'approval_id', v_a.id,
          'configuration_hash', v_hash)::text;
    END IF;
  END IF;

  -- Writes, in the caller's transaction (A5 steps g to k).
  INSERT INTO mission_control.launch_decision (id, tenant_id, run_id, kind, configuration_hash, approval_id,
    sponsor_id, request_id, decided_at)
  VALUES (p_decision_id, mission_control.current_tenant(), p_run_id, 'person', v_hash, v_a.id,
    v_a.answered_by, p_request_id, now());
  UPDATE mission_control.approval SET state = 'used', used_at = now()
  WHERE id = v_a.id AND state = 'approved';
  GET DIAGNOSTICS v_changed = ROW_COUNT;
  IF v_changed = 0 THEN
    SELECT * INTO v_a FROM mission_control.approval a WHERE a.id = v_a.id;
    IF v_a.state = 'revoked' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
        DETAIL = json_build_object('reason', CASE WHEN v_a.answer = 'no' THEN 'declined' ELSE 'revoked' END,
          'approval_id', v_a.id, 'answered_by', v_a.answered_by, 'answered_at', v_a.answered_at,
          'revoked_by', v_a.revoked_by, 'revoked_at', v_a.revoked_at)::text;
    ELSIF v_a.state = 'used' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
        DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
    ELSE
      -- reading: any other state found again is read as lapsed, `unused`
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  INSERT INTO mission_control.principal (id, tenant_id, kind, issuer, issuer_subject, written_by, created_at)
  VALUES (p_run_id, mission_control.current_tenant(), 'run', 'mission-control/run', p_run_id::text, 'start_run', now());
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, p_decision_id, NULL, NULL, 'started', jsonb_build_object('run_id', p_run_id), NULL);
  -- calls: 07-record
  PERFORM mission_control.append_event(p_run_id, '', 'launch.decided', '', 0,
    jsonb_build_object('approval', v_a.id, 'launch_decision', p_decision_id));
  RETURN QUERY SELECT false, p_decision_id, 'person'::text, v_a.answered_by;
END
$$;
