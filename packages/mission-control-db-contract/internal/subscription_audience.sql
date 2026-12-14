-- Recreate a reader's projection key from current authority, including grant replacement.
CREATE FUNCTION mission_control.subscription_audience(p_run uuid,p_reader uuid,p_prefix text,p_view jsonb)
RETURNS bytea LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
  SELECT sha256(convert_to(jsonb_build_array(
    current_tenant(),r.id,r.workflow_id,r.configuration_hash,p_reader,p_prefix,p_view,
    p.created_at,p.operations,p.expires_at,
    budget_authorized(r.id,p_reader,p_view->>'budget_operation'),
    -- Terms may arrive on close. Retire the affected projection even when the
    -- close itself must be omitted. Never rotate an unrelated sibling's marks.
    (SELECT max(c.position) FROM record_change c
      WHERE c.run_id=r.id AND c.tenant_id=r.tenant_id AND c.withdrawn_kinds IS NOT NULL
        AND p_view->'kinds' ?| c.withdrawn_kinds
        AND (p_prefix='' OR c.address=p_prefix OR starts_with(c.address,p_prefix||'/'))
        AND cardinality(string_to_array(c.address,'/'))-cardinality(string_to_array(p_prefix,'/'))
            <=(p_view->>'depth')::integer),
    (SELECT jsonb_agg(jsonb_build_array(g.prefix,g.granted_at,g.granted_by) ORDER BY g.prefix)
       FROM record_reader_grant g WHERE g.run_id=r.id AND g.tenant_id=r.tenant_id
       AND g.reader=p_reader AND g.purpose='live'
       AND (g.prefix='' OR g.prefix=p_prefix OR starts_with(p_prefix,g.prefix||'/'))),
    (SELECT jsonb_agg(a.id ORDER BY a.id) FROM approval a WHERE a.tenant_id=r.tenant_id
       AND a.run_id=r.id AND a.answered_by=p_reader AND a.state IN ('approved','used'))
  )::text,'UTF8'))
  FROM run r JOIN principal p ON p.id=p_reader AND p.tenant_id=r.tenant_id AND p.kind='person'
  WHERE r.tenant_id=current_tenant() AND r.id=p_run
$$;
