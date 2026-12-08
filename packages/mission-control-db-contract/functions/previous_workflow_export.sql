-- An owner can bind only a previous accepted, guarded result in the same durable workflow.
CREATE FUNCTION mission_control.previous_workflow_export(p_workflow uuid,p_owner uuid,p_export text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('run',s.run_id,'terminal_position',s.terminal_position,'address',v.address,'output',v.output,
  'revision_id',v.revision_id,'revision',v.revision,'attempt',v.attempt,'hash',v.hash,'size',v.size,'media_type',v.media_type)
 FROM workflow w JOIN export_selection s ON s.workflow_id=w.id JOIN output_revision v ON v.revision_id=s.revision_id
 WHERE w.tenant_id=current_tenant() AND w.id=p_workflow AND w.owner_id=p_owner AND s.export_name=p_export
 AND selected_effect_line(s.run_id) ORDER BY s.seq DESC LIMIT 1
$$;
