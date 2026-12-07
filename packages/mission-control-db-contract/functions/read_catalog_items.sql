-- 08-agent-configuration, section 8, Function `read_catalog_items`.
CREATE FUNCTION mission_control.read_catalog_items(p_tenant_id uuid, p_owner_id uuid, p_refs text[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF p_refs IS NULL OR EXISTS (SELECT FROM unnest(p_refs) AS refs(ref) WHERE ref IS NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'refs', 'ref', NULL)::text;
  END IF;
  IF cardinality(p_refs) > 2000 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'too_many', 'ref', NULL)::text;
  END IF;
  IF p_owner_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID',
      DETAIL = json_build_object('reason', 'owner', 'ref', NULL)::text;
  END IF;
  RETURN (WITH resolved AS MATERIALIZED (
    SELECT ref, mission_control.resolve_catalog_ref(p_tenant_id, ref) AS exact FROM (SELECT DISTINCT unnest(p_refs) AS ref) refs
  )
  SELECT jsonb_build_object(
    'generation', coalesce((SELECT generation FROM mission_control.catalog_head WHERE tenant_id = p_tenant_id), 0)::text,
    'resolved', coalesce((SELECT jsonb_object_agg(ref, exact) FROM resolved), '{}'::jsonb),
    'items', coalesce((SELECT jsonb_object_agg(i.ref, jsonb_build_object(
      'ref', i.ref, 'hash', i.hash, 'state', i.state, 'admitted', i.admitted, 'runnable', i.runnable,
      'granted', mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item),
      'document', i.document, 'tool_definitions', i.tool_definitions, 'definitions_hash', i.definitions_hash,
      'footprint', i.footprint, 'publisher_id', i.publisher_id))
      FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id AND i.ref IN (SELECT exact FROM resolved)), '{}'::jsonb)));
END
$$;
