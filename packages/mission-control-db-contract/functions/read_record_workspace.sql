-- The bounded historical projection used by a declared records binding.
CREATE FUNCTION mission_control.read_record_workspace(p_run_id uuid,p_reader uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('source_run',r.id,'cutoff',r.position,'result',r.result,
    'accepted',r.accepted,'granted_by',g.granted_by,'granted_at',g.granted_at,
    'units',(SELECT coalesce(jsonb_agg(to_jsonb(u) ORDER BY u.address),'[]'::jsonb) FROM
       (SELECT u.address,u.status,u.attempt,u.reason,a.settlement FROM unit u LEFT JOIN unit_attempt a ON a.run_id=u.run_id AND a.address=u.address AND a.attempt=u.attempt WHERE u.run_id=r.id ORDER BY u.address LIMIT 100) u),
    'units_more',EXISTS(SELECT 1 FROM unit WHERE run_id=r.id OFFSET 100),
    'entries',page.items,'more',page.more)
 FROM run r JOIN record_reader_grant g ON g.run_id=r.id AND g.reader=p_reader
 JOIN principal p ON p.id=g.reader AND p.tenant_id=r.tenant_id
 CROSS JOIN LATERAL (
    SELECT coalesce(jsonb_agg(item ORDER BY pos) FILTER (WHERE n<=100),'[]'::jsonb) AS items,
      count(*)>100 AS more FROM (
       SELECT e.position pos,row_number() OVER (ORDER BY e.position) n,
       jsonb_strip_nulls(jsonb_build_object('position',e.position,'address',e.address||'/entry:'||e.seq,
        'kind',e.kind,'state',e.state,'output',e.facts->'name','code',e.facts->'code',
        'settlement',e.facts->'settlement','status',e.facts->'status','reason',e.facts->'reason','body_hash',e.body_hash)) AS item
       FROM entry e WHERE e.run_id=r.id AND e.position<=r.position AND e.kind IN
        ('fault','plan_delivered','output_submitted','output_refused','session_ended')
        AND e.data_class IS NULL AND e.terms IS NULL ORDER BY e.position LIMIT 101
      ) visible
 ) page
 WHERE r.id=p_run_id AND r.status='ended' AND r.tenant_id=current_tenant()
   AND g.purpose='archive' AND g.prefix='' AND p.revoked_at IS NULL
   AND (p.expires_at IS NULL OR p.expires_at>now())
$$;
