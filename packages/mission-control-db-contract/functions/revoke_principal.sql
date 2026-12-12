-- 04-launch, section 8, Function `revoke_principal(p_principal_id uuid, p_operation text, p_audit_id uuid, p_subject_id uuid,
-- p_actor_chain jsonb, p_authority jsonb, p_request_id text) -> jsonb`: tenant-scoped; a person revokes a
-- principal of the tenant once, with its audit row. Idempotent on p_principal_id.
CREATE FUNCTION mission_control.revoke_principal(p_principal_id uuid, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_last jsonb;
  v_revoked_at timestamptz;
  v_found boolean;
BEGIN
  -- Guard 1: the last actor is a person, the subject is it, and it is a live person row of the tenant.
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
  -- Write 1: the row in the tenant; none: nothing, {"found": false}.
  SELECT true, revoked_at INTO v_found, v_revoked_at FROM mission_control.principal
  WHERE id = p_principal_id FOR UPDATE;
  IF v_found IS NULL THEN
    RETURN jsonb_build_object('found', false);
  END IF;
  -- Write 2: not yet revoked; write 3: already revoked, nothing.
  IF v_revoked_at IS NULL THEN
    UPDATE mission_control.principal SET revoked_at = now(), revoked_by = p_subject_id
    WHERE id = p_principal_id;
    v_revoked_at := now();
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id,
      p_actor_chain, p_authority, NULL, NULL, NULL, 'principal_revoked',
      jsonb_build_object('principal_id', p_principal_id), NULL);
  END IF;
  RETURN jsonb_build_object('found', true, 'principal_id', p_principal_id, 'revoked_at', v_revoked_at);
END
$$;
