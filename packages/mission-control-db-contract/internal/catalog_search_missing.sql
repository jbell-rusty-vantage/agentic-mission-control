-- 21-search-navigation-and-authoring, the search index (owner, 2026-12-09): up to eight visible,
-- runnable items whose current pin has no index rows yet; the caller indexes them and asks again.
CREATE FUNCTION mission_control.catalog_search_missing(p_tenant_id uuid, p_principal_id uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN (SELECT jsonb_agg(m.ref ORDER BY m.ref COLLATE "C") FROM (
    SELECT i.ref FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
      AND i.admitted AND i.runnable AND i.state = 'active'
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
      AND NOT EXISTS (SELECT FROM mission_control.catalog_search_doc d WHERE d.tenant_id = i.tenant_id
        AND d.doc_ref = i.ref AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash)
      ORDER BY i.ref COLLATE "C" LIMIT 8) m);
END
$$;
