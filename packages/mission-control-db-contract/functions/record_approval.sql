-- 04-launch, section 8, Function `record_approval(p_approval_id uuid, p_answer text, p_configuration_hash text,
-- p_plan_hash text, p_renderer_version integer, p_lapses_at timestamptz, p_operation text, p_audit_id uuid,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: tenant-scoped; a person's answer to an
-- approval, the first committed answer winning; returns the row as approval_view.sql returns it.
CREATE FUNCTION mission_control.record_approval(p_approval_id uuid, p_answer text, p_configuration_hash text, p_plan_hash text, p_renderer_version integer, p_lapses_at timestamptz, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_run_id uuid;
  v_a mission_control.approval%ROWTYPE;
  v_last jsonb;
  v_yes integer;
  v_state text;
  v_result jsonb;
BEGIN
  -- Guard 1.
  -- reading: guard 1 reads no row, so it is made before the locks
  IF p_answer IS NULL OR p_answer NOT IN ('yes', 'no')
     OR coalesce(p_configuration_hash, '') !~ c_hash OR coalesce(p_plan_hash, '') !~ c_hash THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'approval_invalid',
      DETAIL = json_build_object('approval_id', p_approval_id)::text;
  END IF;
  -- The order of locks: the approval's run row first, then the approval's row.
  SELECT run_id INTO v_run_id FROM mission_control.approval WHERE id = p_approval_id;
  IF v_run_id IS NOT NULL THEN
    PERFORM 1 FROM mission_control.run WHERE id = v_run_id FOR UPDATE;
  END IF;
  SELECT * INTO v_a FROM mission_control.approval WHERE id = p_approval_id FOR UPDATE;
  -- Guard 2.
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'approval_id', p_approval_id)::text;
  END IF;
  -- reading: the row a standing approval renews (a standing row: no run) is locked with the locks, after the
  -- approval's own row and before any guard or write, so that every row this function writes is locked in one
  -- place in 04's order (the run, the approval, then the row it renews)
  IF v_a.kind = 'standing' AND v_a.renews IS NOT NULL THEN
    PERFORM 1 FROM mission_control.approval WHERE id = v_a.renews FOR UPDATE;
  END IF;
  -- Guard 3.
  IF jsonb_typeof(p_actor_chain) = 'array' THEN
    v_last := p_actor_chain -> -1;
  END IF;
  IF v_last IS NULL OR v_last ->> 'kind' IS DISTINCT FROM 'person' OR p_subject_id IS NULL
     OR v_last ->> 'principal' IS DISTINCT FROM p_subject_id::text
     OR NOT EXISTS (
       SELECT 1 FROM mission_control.principal
       WHERE id = p_subject_id AND kind = 'person' AND revoked_at IS NULL
         AND (expires_at IS NULL OR expires_at > now())) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'approver_not_person',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 4: the repeat, judged before the state.
  IF v_a.approvals @> jsonb_build_array(jsonb_build_object('request_id', p_request_id,
       'principal', p_subject_id, 'answer', p_answer)) THEN
    SELECT to_jsonb(v) INTO v_result FROM (
      SELECT a.id AS approval_id, a.kind,
             mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
             a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
             a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
             a.answer, a.used_at, a.revoked_by, a.revoked_at
      FROM mission_control.approval a WHERE a.id = p_approval_id) v;
    RETURN v_result;
  END IF;
  -- Guard 5.
  -- reading: lapse_reason names `unanswered` for `pending` and `unused` otherwise (`approved`, and `active` for standing)
  IF mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now()) = 'lapsed' THEN
    IF v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  -- Guard 6.
  IF v_a.state <> 'pending' AND v_a.answer IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'answered', 'approval_id', v_a.id, 'answer', v_a.answer,
        'answered_by', v_a.answered_by, 'answered_at', v_a.answered_at)::text;
  END IF;
  IF v_a.state <> 'pending' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_REVOKED',
      DETAIL = json_build_object('reason', 'revoked', 'approval_id', v_a.id, 'revoked_by', v_a.revoked_by,
        'revoked_at', v_a.revoked_at)::text;
  END IF;
  -- Guard 7.
  IF p_configuration_hash IS DISTINCT FROM
     (CASE WHEN v_a.kind = 'standing' THEN v_a.stable_hash ELSE v_a.configuration_hash END) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
      DETAIL = json_build_object('reason', 'configuration',
        'approved_hash', CASE WHEN v_a.kind = 'standing' THEN v_a.stable_hash ELSE v_a.configuration_hash END,
        'named_hash', p_configuration_hash)::text;
  END IF;
  -- Guard 8.
  IF p_plan_hash IS DISTINCT FROM v_a.plan_hash OR p_renderer_version IS DISTINCT FROM v_a.renderer_version THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'CONFIGURATION_MISMATCH',
      DETAIL = json_build_object('reason', 'plan', 'named_plan_hash', p_plan_hash,
        'named_renderer_version', p_renderer_version, 'plan_hash', v_a.plan_hash,
        'renderer_version', v_a.renderer_version)::text;
  END IF;
  -- Guard 9.
  IF p_answer = 'yes' AND (p_lapses_at IS NULL OR p_lapses_at <= now() OR p_lapses_at > now() + interval '366 days') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'lapses_at_too_late',
      DETAIL = json_build_object('lapses_at', p_lapses_at)::text;
  END IF;

  -- Writes 1 and 2: the entry, and the first answer.
  v_a.approvals := v_a.approvals || jsonb_build_array(jsonb_build_object('principal', p_subject_id,
    'answer', p_answer, 'at', now(), 'configuration_hash', p_configuration_hash, 'plan_hash', p_plan_hash,
    'renderer_version', p_renderer_version, 'level', 1, 'request_id', p_request_id));
  v_state := v_a.state;
  IF p_answer = 'yes' THEN
    -- Write 3: the yes entries of level 1 reach required->'1'.
    SELECT count(*) INTO v_yes FROM jsonb_array_elements(v_a.approvals) e
    WHERE e.value ->> 'answer' = 'yes' AND (e.value ->> 'level') = '1';
    IF v_yes >= (v_a.required ->> '1')::integer THEN
      v_state := CASE WHEN v_a.kind = 'standing' THEN 'active' ELSE 'approved' END;
      v_a.lapses_at := p_lapses_at;
      -- reading: the renewed row moves to `lapsed` only from `active`, the one move 04's machine gives it
      -- ("active --> lapsed: ... its renewal becomes active"); a row already `lapsed`, or `revoked`, is left
      IF v_a.kind = 'standing' AND v_a.renews IS NOT NULL THEN
        UPDATE mission_control.approval SET state = 'lapsed'
        WHERE id = v_a.renews AND kind = 'standing' AND state = 'active';
      END IF;
    END IF;
  ELSE
    -- Write 4.
    v_state := 'revoked';
  END IF;
  UPDATE mission_control.approval SET
    approvals = v_a.approvals,
    answer = coalesce(answer, p_answer),
    answered_at = coalesce(answered_at, now()),
    answered_by = coalesce(answered_by, p_subject_id),
    state = v_state,
    lapses_at = v_a.lapses_at,
    revoked_at = CASE WHEN p_answer = 'no' THEN now() ELSE revoked_at END,
    revoked_by = CASE WHEN p_answer = 'no' THEN p_subject_id ELSE revoked_by END
  WHERE id = p_approval_id;
  -- Write 5.
  PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
    p_authority, NULL, NULL, NULL, CASE WHEN p_answer = 'yes' THEN 'approved' ELSE 'declined' END,
    jsonb_build_object('approval_id', p_approval_id, 'answer', p_answer,
      'configuration_hash', p_configuration_hash, 'plan_hash', p_plan_hash,
      'renderer_version', p_renderer_version), NULL);
  SELECT to_jsonb(v) INTO v_result FROM (
    SELECT a.id AS approval_id, a.kind,
           mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
           a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
           a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
           a.answer, a.used_at, a.revoked_by, a.revoked_at
    FROM mission_control.approval a WHERE a.id = p_approval_id) v;
  RETURN v_result;
END
$$;
