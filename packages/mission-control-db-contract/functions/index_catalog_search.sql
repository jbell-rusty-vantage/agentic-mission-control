-- 21-search-navigation-and-authoring, the search index (owner, 2026-12-09): replace the index rows
-- of one visible item version, after checking the caller's grant and both immutable hashes.
CREATE FUNCTION mission_control.index_catalog_search(p_tenant_id uuid, p_principal_id uuid, p_ref text, p_hash text, p_definitions_hash text, p_docs jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_tenant_id IS NULL OR p_tenant_id IS DISTINCT FROM mission_control.current_tenant() THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'tenant', DETAIL = '{"reason":"tenant"}';
  END IF;
  IF NOT EXISTS (SELECT FROM mission_control.catalog_item i WHERE i.tenant_id = p_tenant_id
    AND i.ref = p_ref AND i.hash = p_hash AND i.definitions_hash IS NOT DISTINCT FROM p_definitions_hash
    AND i.admitted AND i.runnable AND i.state = 'active'
    AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item) FOR SHARE) THEN
    RETURN false;
  END IF;
  IF p_docs->>'version' IS DISTINCT FROM '3' OR jsonb_typeof(p_docs->'docs') IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"search_version"}';
  END IF;
  IF EXISTS (SELECT e->>'doc_ref' FROM jsonb_array_elements(p_docs->'docs') e GROUP BY 1 HAVING count(*) > 1)
    OR (SELECT count(*) FROM jsonb_array_elements(p_docs->'docs') e WHERE e->>'doc_ref' = p_ref) <> 1 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"search_duplicate"}';
  END IF;
  -- One indexer at a time for an item; a second finds the rows written and changes nothing.
  PERFORM pg_advisory_xact_lock(hashtextextended(p_tenant_id::text || ' ' || p_ref, 0));
  IF EXISTS (SELECT FROM mission_control.catalog_search_doc d WHERE d.tenant_id = p_tenant_id
    AND d.doc_ref = p_ref AND d.hash = p_hash AND d.definitions_hash IS NOT DISTINCT FROM p_definitions_hash) THEN
    RETURN true;
  END IF;
  DELETE FROM mission_control.catalog_search_doc WHERE tenant_id = p_tenant_id AND item_ref = p_ref;
  INSERT INTO mission_control.catalog_search_doc (tenant_id, doc_ref, item_ref, hash, definitions_hash,
      parent_ref, family, kind, title, summary, body, keywords, facets)
    SELECT p_tenant_id, d.doc_ref, p_ref, p_hash, p_definitions_hash,
      CASE WHEN d.doc_ref = p_ref THEN NULL ELSE coalesce(d.parent_ref, p_ref) END,
      d.family, d.kind, d.title, coalesce(d.summary, ''), coalesce(d.body, ''),
      coalesce(d.keywords, ''), coalesce(d.facets, '{}'::jsonb)
    FROM jsonb_to_recordset(p_docs->'docs') AS d(doc_ref text, parent_ref text, family text, kind text,
      title text, summary text, body text, keywords text, facets jsonb);
  RETURN true;
END
$$;
