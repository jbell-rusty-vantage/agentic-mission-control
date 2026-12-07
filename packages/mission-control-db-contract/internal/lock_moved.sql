-- 08-agent-configuration, section 8, Function `lock_moved`.
CREATE FUNCTION mission_control.lock_moved(p_tenant_id uuid, p_owner_id uuid, p_entries jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF jsonb_typeof(p_entries) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'entries', DETAIL = '{"reason":"entries"}';
  END IF;
  RETURN (SELECT coalesce(jsonb_agg(e.key ORDER BY e.key COLLATE "C"), '[]'::jsonb)
    FROM jsonb_each(p_entries) e
    LEFT JOIN mission_control.catalog_item i ON i.tenant_id = p_tenant_id AND i.ref = e.value->>'exact'
    WHERE mission_control.resolve_catalog_ref(p_tenant_id, e.value->>'written') IS DISTINCT FROM e.value->>'exact'
       OR i.ref IS NULL OR i.hash IS DISTINCT FROM e.value->>'hash' OR i.state <> 'active'
       OR NOT i.admitted OR NOT i.runnable OR NOT mission_control.catalog_item_granted(p_tenant_id, p_owner_id, i.kind, i.item));
END
$$;
