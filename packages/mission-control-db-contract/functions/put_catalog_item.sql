-- 08-agent-configuration, section 8, Function `put_catalog_item`.
CREATE FUNCTION mission_control.put_catalog_item(p_tenant_id uuid, p_ref text, p_hash text, p_document text, p_admitted boolean, p_runnable boolean, p_tool_definitions jsonb, p_definitions_hash text, p_operation text, p_audit_id uuid, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb, p_request_id text, p_replace boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_kind text := split_part(p_ref, ':', 1);
  v_item text := split_part(split_part(p_ref, ':', 2), '@', 1);
  v_version text := split_part(p_ref, '@', 2);
  v_document jsonb;
  v_row mission_control.catalog_item%ROWTYPE;
  v_created boolean;
  v_generation text;
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_ref IS NULL OR p_ref !~ '^[a-z][a-z0-9_]*:[a-z0-9][a-z0-9_-]{0,127}@(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' OR char_length(split_part(p_ref, '@', 2)) > 64 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'ref', 'ref', p_ref)::text;
  END IF;
  IF v_kind NOT IN ('schema', 'check', 'contract_profile', 'operator', 'effect', 'rubric', 'transfer_profile', 'provider', 'model', 'workflow', 'skill', 'mcp_server', 'hook', 'plugin', 'instruction_part', 'agent_profile', 'harness_profile', 'workflow_profile', 'content_type') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'kind', 'ref', p_ref)::text;
  END IF;
  IF p_authority->>'grant' = 'scoped' AND NOT mission_control.catalog_item_granted(
      p_tenant_id, (p_actor_chain->-1->>'principal')::uuid, v_kind, v_item) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_NOT_FOUND',
      DETAIL = json_build_object('ref', p_ref)::text;
  END IF;
  IF p_hash IS NULL OR p_hash !~ '^sha256:[0-9a-f]{64}$' OR p_hash <> 'sha256:' || encode(sha256(convert_to(p_document, 'UTF8')), 'hex') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'hash', 'ref', p_ref)::text;
  END IF;
  BEGIN
    IF octet_length(p_document) <= 1048576 THEN
      v_document := p_document::jsonb;
    END IF;
  EXCEPTION WHEN data_exception THEN
    v_document := NULL;
  END;
  IF jsonb_typeof(v_document) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'document', 'ref', p_ref)::text;
  END IF;
  IF v_document - ARRAY['ref','body'] <> '{}'::jsonb OR v_document->>'ref' IS DISTINCT FROM p_ref
     OR jsonb_typeof(v_document->'body') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'document', 'ref', p_ref)::text;
  END IF;
  IF p_admitted IS NULL OR p_runnable IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'flags', 'ref', p_ref)::text;
  END IF;
  IF v_kind = 'mcp_server' THEN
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
  ELSIF p_tool_definitions IS NOT NULL OR p_definitions_hash IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'definitions', 'ref', p_ref)::text;
  END IF;
  IF num_nonnulls(p_operation, p_audit_id, p_subject_id, p_actor_chain, p_authority, p_request_id) NOT IN (0, 6)
     OR p_replace IS NULL OR (p_replace AND p_subject_id IS NOT NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'act', DETAIL = '{"reason":"act"}';
  END IF;
  INSERT INTO mission_control.catalog_item (tenant_id, kind, item, version, version_key, ref, hash, document, state,
      admitted, runnable, tool_definitions, definitions_hash, publisher_id)
    VALUES (p_tenant_id, v_kind, v_item, v_version, mission_control.catalog_version_key(v_version), p_ref,
      p_hash, p_document, 'active', p_admitted, p_runnable, p_tool_definitions, p_definitions_hash, p_subject_id)
    -- Both unique indexes name the same version. A racing insert can encounter either.
    ON CONFLICT DO NOTHING;
  v_created := FOUND;
  IF v_created THEN
    IF p_subject_id IS NOT NULL THEN
      PERFORM mission_control.write_audit_row(p_audit_id, p_operation, p_request_id, p_subject_id, p_actor_chain,
        p_authority, NULL, NULL, NULL, 'item_put', jsonb_build_object('ref', p_ref, 'hash', p_hash), NULL);
    END IF;
  ELSE
    SELECT * INTO STRICT v_row FROM mission_control.catalog_item WHERE tenant_id = p_tenant_id AND ref = p_ref FOR UPDATE;
    IF p_replace AND (v_row.hash <> p_hash OR v_row.state <> 'active') THEN
      UPDATE mission_control.catalog_item SET hash = p_hash, document = p_document, state = 'active',
        state_changed_at = NULL, state_changed_by = NULL, admitted = p_admitted, runnable = p_runnable,
        tool_definitions = p_tool_definitions, definitions_hash = p_definitions_hash WHERE tenant_id = p_tenant_id AND ref = p_ref;
      v_created := true;
    ELSIF v_row.hash <> p_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC802', MESSAGE = 'ITEM_VERSION_EXISTS', DETAIL = json_build_object('ref', p_ref, 'hash', v_row.hash)::text;
    END IF;
  END IF;
  v_generation := CASE WHEN v_created THEN mission_control.bump_catalog_generation(p_tenant_id)::text ELSE coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text END;
  IF p_authority->>'grant' = 'scoped' THEN
    v_generation := mission_control.read_catalog_items(p_tenant_id,
      (p_actor_chain->-1->>'principal')::uuid, ARRAY[]::text[])->>'generation';
  END IF;
  RETURN jsonb_build_object('ref', p_ref, 'hash', p_hash, 'generation', v_generation, 'created', v_created);
END
$$;
