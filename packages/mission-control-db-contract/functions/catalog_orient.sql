-- 21-search-navigation-and-authoring, the top level (owner, 2026-12-09): what the caller can search
-- at one scoped snapshot: each family and kind with its count, and the values of each filter.
CREATE FUNCTION mission_control.catalog_orient(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  RETURN (WITH visible AS MATERIALIZED (
    SELECT d.family, d.kind, d.parent_ref, d.facets FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
  )
  SELECT jsonb_build_object('generation', v_head, 'reply', jsonb_build_object(
    'kinds', coalesce((SELECT jsonb_agg(jsonb_build_object('family', family, 'kind', kind, 'count', n)
      ORDER BY family COLLATE "C", kind COLLATE "C") FROM (SELECT family, kind, count(*) AS n FROM visible
      GROUP BY 1, 2) k), '[]'::jsonb),
    'collections', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT facets->>'collection' AS v, count(*) AS n FROM visible
      WHERE facets->>'collection' IS NOT NULL GROUP BY 1 LIMIT 200) c), '[]'::jsonb),
    'providers', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT facets->>'provider' AS v, count(*) AS n FROM visible
      WHERE facets->>'provider' IS NOT NULL GROUP BY 1 LIMIT 200) p), '[]'::jsonb),
    'servers', coalesce((SELECT jsonb_agg(jsonb_build_object('value', v, 'count', n) ORDER BY v COLLATE "C")
      FROM (SELECT parent_ref AS v, count(*) AS n FROM visible WHERE kind = 'tool'
      GROUP BY 1 LIMIT 200) s), '[]'::jsonb))));
END
$$;
