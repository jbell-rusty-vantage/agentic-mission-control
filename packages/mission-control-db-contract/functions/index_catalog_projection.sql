-- 21-search-navigation-and-authoring, fill the derived index only for the current visible pin.
CREATE FUNCTION mission_control.index_catalog_projection(p_tenant_id uuid, p_principal_id uuid, p_ref text, p_hash text, p_definitions_hash text, p_entries jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF NOT EXISTS (SELECT FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
    AND i.ref = p_ref AND i.hash = p_hash AND i.definitions_hash IS NOT DISTINCT FROM p_definitions_hash
    AND i.admitted AND i.runnable AND i.state = 'active'
    AND mission_control.catalog_item_granted(p_tenant_id,p_principal_id,i.kind,i.item) FOR SHARE) THEN
    RETURN false;
  END IF;
  IF p_entries->>'version' IS DISTINCT FROM '2' OR jsonb_typeof(p_entries->'entries') IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"projection_version"}';
  END IF;
  IF EXISTS (SELECT e->'component'->>'ref' FROM jsonb_array_elements(p_entries->'entries') AS e
      GROUP BY 1 HAVING count(*) > 1) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"projection_duplicate"}';
  END IF;
  INSERT INTO mission_control.catalog_projection (tenant_id,ref,hash,definitions_hash,entries)
    VALUES (p_tenant_id,p_ref,p_hash,p_definitions_hash,p_entries->'entries')
    ON CONFLICT (tenant_id,ref) DO UPDATE SET hash=EXCLUDED.hash,
      definitions_hash=EXCLUDED.definitions_hash, entries=EXCLUDED.entries
    WHERE (catalog_projection.hash,catalog_projection.definitions_hash)
      IS DISTINCT FROM (EXCLUDED.hash,EXCLUDED.definitions_hash);
  RETURN true;
END
$$;
