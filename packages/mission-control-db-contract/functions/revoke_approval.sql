-- 04-launch, section 8, Function `revoke_approval(p_approval_id uuid, p_reason text, p_operation text, p_audit_id uuid,
-- p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: tenant-scoped; a
-- person revokes an approval, with its audit row and the event `approval.revoked` with its one position.
-- Idempotent on p_approval_id; returns the row as approval_view.sql returns it.
CREATE FUNCTION mission_control.revoke_approval(p_approval_id uuid, p_reason text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_run_id uuid;
  v_a mission_control.approval%ROWTYPE;
  v_last jsonb;
  v_result jsonb;
BEGIN
  -- The order of locks: the approval's run row first, then the approval's row.
  SELECT run_id INTO v_run_id FROM mission_control.approval WHERE id = p_approval_id;
  IF v_run_id IS NOT NULL THEN
    PERFORM 1 FROM mission_control.run WHERE id = v_run_id FOR UPDATE;
  END IF;
  SELECT * INTO v_a FROM mission_control.approval WHERE id = p_approval_id FOR UPDATE;
  -- Guard 1.
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_NOT_PENDING',
      DETAIL = json_build_object('reason', 'unknown', 'approval_id', p_approval_id)::text;
  END IF;
  -- Guard 2: as guard 3 of record_approval.
  IF jsonb_typeof(p_actor_chain) = 'array' THEN
    v_last := p_actor_chain -> -1;
  END IF;
  IF v_last IS NULL OR v_last ->> 'kind' IS DISTINCT FROM 'person' OR p_subject_id IS NULL
     OR v_last ->> 'principal' IS DISTINCT FROM p_subject_id::text
     OR NOT EXISTS (
       SELECT 1 FROM mission_control.principal
       WHERE id = p_subject_id AND kind = 'person' AND revoked_at IS NULL
         AND (expires_at IS NULL OR expires_at > now())) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC499', MESSAGE = 'actor_not_person',
      DETAIL = json_build_object('subject_id', p_subject_id)::text;
  END IF;
  -- Guard 3.
  -- reading: lapse_reason names `unanswered` for `pending` and `unused` otherwise
  IF mission_control.approval_effective_state(v_a.kind, v_a.state, v_a.lapses_at, now()) = 'lapsed' THEN
    IF v_a.state = 'pending' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unanswered', 'approval_id', v_a.id, 'opened_at', v_a.opened_at)::text;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_LAPSED',
        DETAIL = json_build_object('reason', 'unused', 'approval_id', v_a.id, 'answered_at', v_a.answered_at)::text;
    END IF;
  END IF;
  -- Guard 4.
  -- reading: APPROVAL_USED has no reason; its detail carries its three keys alone
  IF v_a.state = 'used' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC400', MESSAGE = 'APPROVAL_USED',
      DETAIL = json_build_object('approval_id', v_a.id, 'run_id', v_a.run_id, 'used_at', v_a.used_at)::text;
  END IF;

  IF v_a.state <> 'revoked' THEN
    UPDATE mission_control.approval SET state = 'revoked', revoked_at = now(), revoked_by = p_subject_id
    WHERE id = p_approval_id;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'revoked',
      jsonb_build_object('approval_id', p_approval_id, 'reason', p_reason), NULL);
  END IF;
  SELECT to_jsonb(v) INTO v_result FROM (
    SELECT a.id AS approval_id, a.kind,
           mission_control.approval_effective_state(a.kind, a.state, a.lapses_at, now()) AS state,
           a.state AS stored_state, a.run_id, a.workflow_id, a.configuration_hash, a.plan_hash,
           a.renderer_version, a.short_code, a.opened_at, a.lapses_at, a.answered_by, a.answered_at,
           a.answer, a.used_at, a.revoked_by, a.revoked_at
    FROM mission_control.approval a WHERE a.id = p_approval_id) v;
  -- reading: a standing approval names no run; its event is 17's, so the event and its position are written for a one-start row only
  IF v_a.state <> 'revoked' AND v_a.run_id IS NOT NULL THEN
    -- calls: 07-record
    PERFORM mission_control.append_event(v_a.run_id, '', 'approval.revoked', '', 0,
      jsonb_build_object('approval', p_approval_id));
    -- The last statement (calls: 05-engine).
    UPDATE mission_control.run_journal SET position = mission_control.take_positions(v_a.run_id, 1)
    WHERE run_id = v_a.run_id AND tx = txid_current() AND position IS NULL;
  END IF;
  RETURN v_result;
END
$$;
