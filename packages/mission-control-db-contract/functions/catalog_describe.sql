-- 21-search-navigation-and-authoring, the drill-down (owner, 2026-12-09): one visible index row by
-- its ref, a bounded slice of its body, and one bounded page of the rows under it.
CREATE FUNCTION mission_control.catalog_describe(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
  v_offset integer := coalesce((p_request->>'offset')::integer, 0);
  v_children integer := coalesce((p_request->>'children_offset')::integer, 0);
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  IF v_offset < 0 OR v_children < 0 OR p_request->>'ref' IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"after"}';
  END IF;
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  RETURN jsonb_build_object('generation', v_head, 'reply', (WITH visible AS MATERIALIZED (
    SELECT d.* FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
      AND (d.doc_ref = p_request->>'ref' OR d.parent_ref = p_request->>'ref')
  )
  SELECT jsonb_build_object(
    'doc', jsonb_build_object('ref', v.doc_ref, 'item', v.item_ref, 'parent', v.parent_ref,
      'family', v.family, 'kind', v.kind, 'title', v.title, 'summary', v.summary, 'hash', v.hash,
      'definitions_hash', v.definitions_hash, 'facets', v.facets - 'title_key'),
    'body', substr(v.body, v_offset + 1, 2000),
    'length', length(v.body),
    'children_total', (SELECT count(*) FROM visible c WHERE c.parent_ref = v.doc_ref),
    'children', coalesce((SELECT jsonb_agg(jsonb_build_object('ref', c.doc_ref, 'family', c.family,
        'kind', c.kind, 'title', c.title, 'summary', left(c.summary, 160)) ORDER BY c.doc_ref COLLATE "C")
      FROM (SELECT * FROM visible c WHERE c.parent_ref = v.doc_ref ORDER BY c.doc_ref COLLATE "C"
        OFFSET v_children LIMIT 20) c), '[]'::jsonb))
  FROM visible v WHERE v.doc_ref = p_request->>'ref'));
END
$$;
