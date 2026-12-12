-- 15 §5.2. Recheck complete source scope before reading any sibling for a group preview.
CREATE FUNCTION mission_control.read_fork_source(p_run uuid,p_actor uuid,p_operation text,p_unit text,
  p_attempt integer,p_session integer,p_entry text,p_position bigint) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 -- A signed review is an exact source too: `<checkpoint>/review:<round>` at its resolved position, whose
 -- restore level is the reviewed snapshot (its heads and settled units), with no provider thread to copy.
 IF p_entry=p_unit||'/review:'||p_session THEN
 RETURN (SELECT jsonb_build_object('run_id',r.id,'line',r.id,'entry',p_entry,'position',rp.position,
   'address',u.address,'definition',u.stage,'attempt',p_attempt,'generation',rp.round,
   'point',jsonb_build_object('kind','reviewed snapshot','round',rp.round,'act',rp.act,'packet_hash',rp.packet_hash,
     'revisions',rp.revisions,'cutoff',rp.position,'held',rp.held,'settled',rp.settled),
   'scheduler',c.scheduler,'lock_hash',c.lock_hash,'graph',c.graph::jsonb,
   'graph_hash',c.graph_hash,'manifest_hash',c.manifest_hash,'configuration_hash',c.hash,
   'stage_configuration_hash',u.configuration_hash,'product_hash',u.product_hash,
   'price_pin',(SELECT jsonb_build_object('payer',payer,'version',policy_version,'ref',price_ref,'usd_per_token',usd_per_token::text)
     FROM mission_control.run_money_price WHERE run_id=r.id),'prior_heads',rp.heads)
 FROM mission_control.run r
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id AND c.tenant_id=r.tenant_id
 JOIN mission_control.unit u ON u.run_id=r.id AND u.address=p_unit AND u.kind='checkpoint' AND u.attempt=p_attempt
 JOIN mission_control.review_point rp ON rp.tenant_id=r.tenant_id AND rp.run_id=r.id AND rp.address=u.address
   AND rp.round=p_session AND rp.position=p_position
 WHERE r.id=p_run AND r.tenant_id=mission_control.current_tenant()
   AND mission_control.steering_authorized(r.id,p_actor,p_operation)
   AND mission_control.record_permitted(r.id,p_actor,''));
 END IF;
 RETURN (SELECT jsonb_build_object('run_id',r.id,'line',r.id,'entry',e.id,'position',e.position,
   'address',u.address,'definition',u.stage,'attempt',e.attempt,'generation',e.session,
   'point',e.facts,'scheduler',c.scheduler,'lock_hash',c.lock_hash,'graph',c.graph::jsonb,
   'graph_hash',c.graph_hash,'manifest_hash',c.manifest_hash,'configuration_hash',c.hash,
   'stage_configuration_hash',u.configuration_hash,'product_hash',u.product_hash,
   'price_pin',(SELECT jsonb_build_object('payer',payer,'version',policy_version,'ref',price_ref,'usd_per_token',usd_per_token::text)
     FROM mission_control.run_money_price WHERE run_id=r.id),'prior_heads',coalesce(heads.items,'[]'::jsonb))
 FROM mission_control.run r
 JOIN mission_control.effective_run_configuration c ON c.run_id=r.id AND c.tenant_id=r.tenant_id
 JOIN mission_control.unit u ON u.run_id=r.id AND u.address=p_unit
 JOIN mission_control.entry e ON e.run_id=r.id AND e.unit_address=u.address AND e.attempt=p_attempt
   AND e.session=p_session AND e.address||'/entry:'||e.seq=p_entry AND e.kind='point' AND e.state='closed' AND e.position=p_position
 JOIN mission_control.provider_checkpoint pc ON pc.tenant_id=r.tenant_id AND pc.run_id=r.id
   AND pc.unit_address=e.unit_address AND pc.attempt=e.attempt AND pc.session=e.session
   AND (pc.thread_id,pc.checkpoint_ns,pc.checkpoint_id)=
       (e.facts#>>'{handle,thread_id}',e.facts#>>'{handle,checkpoint_ns}',e.facts#>>'{handle,checkpoint_id}')
 LEFT JOIN LATERAL (
   SELECT jsonb_agg(to_jsonb(v) ORDER BY v.address,v.output) items FROM (
     SELECT DISTINCT ON(h.address,h.output) h.address,h.output,h.revision_id,o.attempt,o.hash,o.size,j.position,coalesce((SELECT d->'facts' FROM jsonb_array_elements(j.body->'decisions') d WHERE d->>'address'=h.address AND d->>'status'='accepted' LIMIT 1),'{}') facts
     FROM mission_control.accepted_head_history h JOIN mission_control.output_revision o
       ON o.tenant_id=h.tenant_id AND o.run_id=h.run_id AND o.revision_id=h.revision_id
     JOIN mission_control.run_journal j ON j.tenant_id=h.tenant_id AND j.run_id=h.run_id
       AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
     WHERE h.tenant_id=r.tenant_id AND h.run_id=r.id AND j.position<=p_position
     ORDER BY h.address,h.output,j.position DESC
   ) v
 ) heads ON true
 WHERE r.id=p_run AND r.tenant_id=mission_control.current_tenant()
   AND mission_control.steering_authorized(r.id,p_actor,p_operation)
   AND mission_control.record_permitted(r.id,p_actor,''));
END
$$;
