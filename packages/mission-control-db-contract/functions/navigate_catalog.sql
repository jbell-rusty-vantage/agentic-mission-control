-- 21-search-navigation-and-authoring, one scoped MVCC snapshot per bounded page.
CREATE FUNCTION mission_control.navigate_catalog(p_tenant_id uuid, p_principal_id uuid, p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_head text;
  v_missing jsonb;
  v_reply jsonb;
  v_offset integer := coalesce((p_request->>'offset')::integer,0);
  v_limit integer := coalesce((p_request->>'limit')::integer,10);
BEGIN
  v_head := mission_control.read_catalog_items(p_tenant_id,p_principal_id,ARRAY[]::text[])->>'generation';
  IF v_limit NOT BETWEEN 1 AND 10 OR v_offset < 0 OR p_request->>'mode' NOT IN ('orient','find','describe') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC801', MESSAGE = 'ITEM_INVALID', DETAIL = '{"reason":"limit"}';
  END IF;
  SELECT jsonb_agg(m.ref ORDER BY m.ref COLLATE "C") INTO v_missing FROM (
    SELECT i.ref FROM mission_control.catalog_item i WHERE i.tenant_id=p_tenant_id
      AND i.admitted AND i.runnable AND i.state='active'
      AND mission_control.catalog_item_granted(p_tenant_id,p_principal_id,i.kind,i.item)
      AND NOT EXISTS (SELECT FROM mission_control.catalog_projection x WHERE x.tenant_id=i.tenant_id
        AND x.ref=i.ref AND x.hash=i.hash AND x.definitions_hash IS NOT DISTINCT FROM i.definitions_hash)
      ORDER BY i.ref COLLATE "C" LIMIT 8) m;
  IF v_missing IS NOT NULL THEN
    RETURN jsonb_build_object('missing',v_missing);
  END IF;
  WITH visible AS MATERIALIZED (
    SELECT x.entries FROM mission_control.catalog_item i JOIN mission_control.catalog_projection x
      ON (x.tenant_id,x.ref,x.hash)=(i.tenant_id,i.ref,i.hash)
      AND x.definitions_hash IS NOT DISTINCT FROM i.definitions_hash
    WHERE i.tenant_id=p_tenant_id AND i.state='active' AND i.admitted AND i.runnable
      AND mission_control.catalog_item_granted(p_tenant_id,p_principal_id,i.kind,i.item)
  ), entries AS (
    SELECT e,e->'component' AS c FROM visible, LATERAL jsonb_array_elements(entries) e
  ), found AS (
    SELECT c,e, ARRAY(SELECT t FROM jsonb_array_elements_text(e->'terms') t
      WHERE p_request->'terms' ? t ORDER BY t COLLATE "C") AS overlap FROM entries
    WHERE p_request->>'mode'='find' AND (p_request->>'kind' IS NULL OR c->>'kind'=p_request->>'kind')
      AND (p_request->>'provider' IS NULL OR e->>'provider'=p_request->>'provider')
  ), scored AS (
    SELECT *, CASE WHEN e->>'fold_ref'=p_request->>'fold' THEN 4
      WHEN p_request->>'normal'<>'' AND e->>'title'=p_request->>'normal' THEN 3
      WHEN p_request->>'normal'<>'' AND e->>'provider'=p_request->>'normal' THEN 2
      WHEN cardinality(overlap)>0 OR (p_request->>'browse')::boolean THEN 1 ELSE 0 END AS score FROM found
  ), ordered AS (
    SELECT c, CASE score WHEN 4 THEN 'exact ref' WHEN 3 THEN 'exact title' WHEN 2 THEN 'provider'
      ELSE coalesce(nullif(array_to_string(overlap,' '),''),'browse') END AS basis,
      row_number() OVER (ORDER BY score DESC, cardinality(overlap) DESC, (c->>'ref') COLLATE "C") AS n
      FROM scored WHERE score>0
  ), anchor AS (
    SELECT CASE WHEN p_request->>'after' IS NULL THEN 0 ELSE
      (SELECT n FROM ordered WHERE encode(sha256(convert_to((p_request->>'prefix') || to_json(c->>'ref')::text || ']', 'UTF8')), 'hex')=p_request->>'after') END AS pos
  ), page AS (
    SELECT c,basis,n FROM ordered,anchor WHERE n>pos ORDER BY n LIMIT v_limit
  )
  SELECT CASE p_request->>'mode'
    WHEN 'orient' THEN (SELECT jsonb_build_object('counts',coalesce(jsonb_object_agg(kind,num),'{}'::jsonb))
      FROM (SELECT c->>'kind' AS kind,count(*) AS num FROM entries GROUP BY 1) counts)
    WHEN 'find' THEN jsonb_build_object('total',(SELECT count(*) FROM ordered),'start',(SELECT pos FROM anchor),
      'rows',coalesce((SELECT jsonb_agg(jsonb_build_object('component',c,'basis',left(basis,160)) ORDER BY n) FROM page),'[]'::jsonb))
    WHEN 'describe' THEN (SELECT jsonb_build_object('component',c,'body',substr(e->>'body',v_offset+1,2000),
      'length',length(e->>'body')) FROM entries WHERE c->>'ref'=p_request->>'ref')
    END INTO v_reply;
  RETURN jsonb_build_object('generation',v_head,'reply',v_reply);
END
$$;

