-- Read a single durable command receipt while the worker is offline.
CREATE FUNCTION mission_control.read_command(p_run_id uuid,p_actor uuid,p_sender uuid,p_id text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT coalesce((SELECT jsonb_build_object('state',CASE WHEN c.disposition='stale' THEN 'MCF02' ELSE c.disposition END,
   'actor',c.actor,'request_id',c.request_id,'kind',c.kind,'digest',c.digest,'received',c.received,
   'seen',c.seen,'applied',c.applied,'boundary',c.boundary,'target',jsonb_build_object(
       'run_id',r.id,'address',c.address,'attempt',c.attempt,'generation',c.generation))
   FROM mission_control.addressed_command c JOIN mission_control.run r ON r.id=c.run_id AND r.tenant_id=c.tenant_id
   JOIN mission_control.principal p ON p.id=p_actor AND p.tenant_id=c.tenant_id
   WHERE c.run_id=p_run_id AND c.tenant_id=current_tenant() AND c.actor=p_sender AND c.request_id=p_id
     AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())
     AND (p.id=r.sponsor_id OR (p.id=c.actor AND mission_control.steering_authorized(r.id,p.id,'accept_command')))),
   '{"state":"unavailable"}'::jsonb)
$$;
