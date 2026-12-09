-- 21-search-navigation-and-authoring, the one search (owner, 2026-12-09): weighted full-text search
-- over the visible index at one scoped snapshot, narrowed by family, kind and facets, grouped by
-- item when asked, a collection's flood collapsed, one bounded page. No extension is used.
-- 2.0.1 (owner, 2026-12-09): a word of three or more characters that matches no lexeme's start
-- still finds a row whose title, summary or keywords hold it inside a word ("site" in
-- "website"), ranked below every full-text match.
CREATE FUNCTION mission_control.catalog_find(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
  v_reply jsonb;
  v_limit integer := coalesce((p_request->>'limit')::integer, 10);
  v_group text := coalesce(p_request->>'group', 'none');
  v_collapse boolean := coalesce((p_request->>'collapse')::boolean, true);
  v_browse boolean := coalesce((p_request->>'browse')::boolean, false);
  v_and tsquery;
  v_or tsquery;
  v_q tsquery;
  v_term text;
  v_parts text[] := ARRAY[]::text[];
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id, p_principal_id, ARRAY[]::text[])->>'generation';
  IF v_limit NOT BETWEEN 1 AND 10 OR v_group NOT IN ('none', 'item')
    OR jsonb_typeof(coalesce(p_request->'terms', '[]'::jsonb)) <> 'array'
    OR jsonb_array_length(coalesce(p_request->'terms', '[]'::jsonb)) > 32 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"limit"}';
  END IF;
  v_missing := mission_control.catalog_search_missing(p_tenant_id, p_principal_id);
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing', v_missing);
  END IF;
  -- Each word matches as a prefix of a stemmed lexeme; a word that is only punctuation or a stop
  -- word adds nothing. `v_and` needs every word, `v_or` any.
  FOR v_term IN SELECT regexp_replace(t, '[^[:alnum:]]', '', 'g')
      FROM jsonb_array_elements_text(coalesce(p_request->'terms', '[]'::jsonb)) t LOOP
    CONTINUE WHEN v_term = '';
    v_q := to_tsquery('english'::regconfig, v_term || ':*');
    CONTINUE WHEN numnode(v_q) = 0;  -- a stop word: neither a lexeme nor a part of a word
    IF char_length(v_term) >= 3 THEN
      v_parts := v_parts || lower(v_term);
    END IF;
    v_and := CASE WHEN v_and IS NULL THEN v_q ELSE v_and && v_q END;
    v_or := CASE WHEN v_or IS NULL THEN v_q ELSE v_or || v_q END;
  END LOOP;
  WITH visible AS MATERIALIZED (
    SELECT d.* FROM mission_control.catalog_item i
    JOIN mission_control.catalog_search_doc d ON d.tenant_id = i.tenant_id AND d.item_ref = i.ref
      AND d.hash = i.hash AND d.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id = p_tenant_id AND i.state = 'active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id, p_principal_id, i.kind, i.item)
  ), filtered AS (
    SELECT v.* FROM visible v
    WHERE (p_request->'families' IS NULL OR jsonb_typeof(p_request->'families') = 'null'
        OR p_request->'families' ? v.family)
      AND (p_request->'kinds' IS NULL OR jsonb_typeof(p_request->'kinds') = 'null'
        OR p_request->'kinds' ? v.kind)
      AND (p_request->>'collection' IS NULL OR v.facets->>'collection' = p_request->>'collection')
      AND (p_request->>'provider' IS NULL OR v.facets->>'provider' = p_request->>'provider')
      AND (p_request->>'server' IS NULL OR (v.kind = 'tool' AND v.parent_ref = p_request->>'server'))
      AND (p_request->>'uses' IS NULL OR v.facets->'uses' ? (p_request->>'uses'))
  ), scored AS (
    SELECT f.*,
      CASE WHEN lower(f.doc_ref) = p_request->>'fold' THEN 5
        WHEN coalesce(p_request->>'normal', '') <> '' AND f.facets->>'title_key' = p_request->>'normal' THEN 4
        WHEN v_and IS NOT NULL AND f.terms @@ v_and THEN 3
        WHEN v_or IS NOT NULL AND f.terms @@ v_or THEN 2
        WHEN v_browse THEN 1
        WHEN cardinality(v_parts) > 0 AND EXISTS (SELECT FROM unnest(v_parts) w
          WHERE strpos(lower(f.title || ' ' || f.summary || ' ' || f.keywords), w) > 0) THEN 1
        ELSE 0 END AS score,
      CASE WHEN v_or IS NULL THEN 0 ELSE ts_rank_cd(f.terms, v_or, 1) END AS rank
    FROM filtered f
  ), matched AS (
    SELECT s.*, count(*) OVER (PARTITION BY s.item_ref) AS hits,
      row_number() OVER (PARTITION BY s.item_ref ORDER BY s.score DESC, s.rank DESC, s.doc_ref COLLATE "C") AS in_item
    FROM scored s WHERE s.score > 0
  ), grouped AS (
    SELECT m.*, row_number() OVER (PARTITION BY m.facets->>'collection'
      ORDER BY m.score DESC, m.rank DESC, m.doc_ref COLLATE "C") AS in_collection
    FROM matched m WHERE v_group = 'none' OR m.in_item = 1
  ), shown AS (
    SELECT g.* FROM grouped g
    WHERE NOT v_collapse OR g.facets->>'collection' IS NULL OR g.in_collection <= 3
  ), ordered AS (
    SELECT sh.*, CASE sh.score WHEN 5 THEN 'exact ref' WHEN 4 THEN 'exact title'
        WHEN 3 THEN 'all words' WHEN 2 THEN 'some words'
        WHEN 1 THEN CASE WHEN v_browse THEN 'browse' ELSE 'inside a word' END END AS basis,
      row_number() OVER (ORDER BY sh.score DESC, sh.rank DESC, sh.doc_ref COLLATE "C") AS n
    FROM shown sh
  ), anchor AS (
    SELECT CASE WHEN p_request->>'after' IS NULL THEN 0 ELSE
      (SELECT o.n FROM ordered o WHERE encode(sha256(convert_to((p_request->>'prefix')
        || to_json(o.doc_ref)::text || ']', 'UTF8')), 'hex') = p_request->>'after') END AS pos
  ), page AS (
    SELECT o.* FROM ordered o, anchor a WHERE o.n > a.pos ORDER BY o.n LIMIT v_limit
  )
  SELECT jsonb_build_object(
    'total', (SELECT count(*) FROM ordered),
    'start', (SELECT pos FROM anchor),
    'rows', coalesce((SELECT jsonb_agg(jsonb_build_object('ref', p.doc_ref, 'item', p.item_ref,
        'parent', p.parent_ref, 'family', p.family, 'kind', p.kind, 'title', p.title,
        'summary', left(p.summary, 300), 'basis', p.basis, 'hash', p.hash,
        'definitions_hash', p.definitions_hash, 'hits', CASE WHEN v_group = 'item' THEN p.hits ELSE 1 END,
        'collection', p.facets->>'collection') ORDER BY p.n) FROM page p), '[]'::jsonb),
    'counts', coalesce((SELECT jsonb_agg(jsonb_build_object('family', family, 'kind', kind, 'count', c)
        ORDER BY family COLLATE "C", kind COLLATE "C")
      FROM (SELECT family, kind, count(*) AS c FROM matched GROUP BY 1, 2) k), '[]'::jsonb),
    'collapsed', coalesce((SELECT jsonb_agg(jsonb_build_object('collection', collection, 'more', c)
        ORDER BY collection COLLATE "C")
      FROM (SELECT facets->>'collection' AS collection, count(*) AS c FROM grouped
        WHERE v_collapse AND facets->>'collection' IS NOT NULL AND in_collection > 3 GROUP BY 1) h), '[]'::jsonb))
  INTO v_reply;
  RETURN jsonb_build_object('generation', v_head, 'reply', v_reply);
END
$$;
