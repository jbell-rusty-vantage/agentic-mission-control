-- Only a work process can open its own previously closed generation's handoff.
CREATE FUNCTION mission_control.pin_session_memory(p_run_id uuid,p_address text,p_attempt integer,p_session integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE tenant uuid:=mission_control.current_tenant(); note mission_control.entry%ROWTYPE; v bigint;
BEGIN
 IF NOT mission_control.steering_live(p_run_id,p_address,p_attempt,p_session) OR NOT EXISTS(
    SELECT 1 FROM mission_control.unit_attempt a WHERE a.tenant_id=tenant AND a.run_id=p_run_id AND
      a.address=p_address AND a.attempt=p_attempt) THEN RETURN NULL; END IF;
 IF EXISTS(SELECT 1 FROM mission_control.run_memory_policy p WHERE p.run_id=p_run_id AND NOT p.enabled) THEN
    RETURN NULL;
 END IF;
 SELECT e.* INTO note FROM mission_control.entry e WHERE e.tenant_id=tenant AND e.run_id=p_run_id
   AND e.unit_address=p_address AND e.attempt=p_attempt AND e.session=p_session-1 AND e.sub=''
   AND e.kind='relay' AND e.state='closed' AND e.body_hash IS NOT NULL ORDER BY e.position DESC LIMIT 1;
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO mission_control.memory_version VALUES(tenant,p_run_id,p_address,p_attempt,note.position,note.session,note.body_hash)
 ON CONFLICT DO NOTHING;
 INSERT INTO mission_control.memory_use VALUES(tenant,p_run_id,p_address,p_attempt,p_session,note.position)
 ON CONFLICT DO NOTHING;
 SELECT u.version INTO v FROM mission_control.memory_use u WHERE u.run_id=p_run_id AND u.address=p_address AND
    u.attempt=p_attempt AND u.session=p_session;
 RETURN (SELECT jsonb_build_object('version',m.version,'source_session',m.session,'hash',m.body_hash,
    'source',p_address,'attempt',p_attempt) FROM mission_control.memory_version m WHERE
    (m.run_id,m.address,m.attempt,m.version)=(p_run_id,p_address,p_attempt,v));
END
$$;
