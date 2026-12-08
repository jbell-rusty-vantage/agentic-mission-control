-- Reopen a run's frozen selections and destination observations, including unchanged results.
CREATE FUNCTION mission_control.read_export_deliveries(p_run uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object('export',s.export_name,'target',s.target,'pin',s.pin,
  'revision_id',s.revision_id,'candidate_revision_id',s.origin_revision_id,'claims_revision_id',s.claims_id,
  'terminal_position',s.terminal_position,'changed',s.changed,'hash',s.hash,'guards',s.guards,'key',d.key,
  'state',coalesce(d.state,'unchanged'),'receipt',d.receipt) ORDER BY s.seq),'[]'::jsonb)
 FROM export_selection s LEFT JOIN export_delivery d ON d.selection=s.seq
 WHERE s.tenant_id=current_tenant() AND s.run_id=p_run
$$;
