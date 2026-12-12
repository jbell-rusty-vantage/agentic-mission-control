-- 08-agent-configuration, section 8, Function `approve_item_definitions`.
CREATE FUNCTION mission_control.approve_item_definitions(p_tenant_id uuid, p_ref text, p_tool_definitions jsonb, p_definitions_hash text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text) RETURNS jsonb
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
    IF jsonb_typeof(p_tool_definitions) IS DISTINCT FROM 'array' OR p_definitions_hash IS NULL
       OR p_definitions_hash !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(p_tool_definitions) d
       WHERE CASE WHEN jsonb_typeof(d) <> 'object' THEN true ELSE
         d - ARRAY['name', 'description', 'input_schema'] <> '{}'::jsonb
         OR jsonb_typeof(d->'name') IS DISTINCT FROM 'string' OR jsonb_typeof(d->'description') IS DISTINCT FROM 'string'
         OR jsonb_typeof(d->'input_schema') IS DISTINCT FROM 'object' END) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
    END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) <> 6 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  SELECT * INTO v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'MC803', MESSAGE = 'ITEM_NOT_FOUND', DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF v_row.kind <> 'mcp_server' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC805', MESSAGE = 'ITEM_KIND_MISMATCH', DETAIL = json_build_object('ref', p_ref, 'kind', v_row.kind)::text;
  END IF;
  IF v_row.state = 'revoked' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC804', MESSAGE = 'ITEM_STATE_REFUSED',
      DETAIL = json_build_object('ref', p_ref, 'from', v_row.state, 'to', v_row.state)::text;
  END IF;
  v_changed := v_row.definitions_hash IS DISTINCT FROM p_definitions_hash;
  IF v_changed THEN
    UPDATE mission_control.catalog_item SET tool_definitions = p_tool_definitions,
      definitions_hash = p_definitions_hash, definitions_changed_at = now(), definitions_changed_by = p_subject_id
      WHERE tenant_id = p_tenant_id AND ref = p_ref;
    PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'definitions_approved', jsonb_build_object('ref', p_ref, 'definitions_hash', p_definitions_hash), NULL);
    v_generation := mission_control.bump_catalog_generation(p_tenant_id)::text;
  ELSE
    v_generation := coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text;
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'definitions_hash', p_definitions_hash, 'generation', v_generation, 'changed', v_changed);
END
$$;
