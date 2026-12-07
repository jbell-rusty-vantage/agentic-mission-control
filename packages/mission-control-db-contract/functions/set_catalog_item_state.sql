-- 08-agent-configuration, section 8, Function `set_catalog_item_state`.
CREATE FUNCTION mission_control.set_catalog_item_state(p_tenant_id uuid, p_ref text, p_state text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_row mission_control.catalog_item%ROWTYPE;
  v_changed boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
  IF p_state IS NULL OR p_state NOT IN ('retired', 'revoked') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'state', 'ref', p_ref)::text;
  END IF;
  IF num_nonnulls(p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) <> 5 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  SELECT * INTO v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC803', MESSAGE = 'ITEM_NOT_FOUND', DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF v_row.state = 'revoked' AND p_state = 'retired' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC804', MESSAGE = 'ITEM_STATE_REFUSED',
      DETAIL = json_build_object('ref', p_ref, 'from', v_row.state, 'to', p_state)::text;
  END IF;
  v_changed := v_row.state <> p_state;
  IF v_changed THEN
    UPDATE mission_control.catalog_item SET state = p_state, state_changed_at = now(), state_changed_by = p_subject_id
      WHERE tenant_id = p_tenant_id AND ref = p_ref;
    PERFORM mission_control.write_audit_row(p_audit_id, CASE WHEN p_state = 'retired' THEN 'retire_item' ELSE 'revoke_item' END, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'item_' || p_state, jsonb_build_object('ref', p_ref), NULL);
    v_generation := mission_control.bump_catalog_generation(p_tenant_id)::text;
  ELSE
    v_generation := coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text;
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'state', p_state, 'generation', v_generation, 'changed', v_changed);
END
$$;
