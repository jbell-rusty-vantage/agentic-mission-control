-- Before a session exists, resolve only the random enrolment token hash or credential ID.
CREATE FUNCTION mission_control.find_ceremony_person(p_kind text,p_value text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
 SELECT jsonb_build_object('id',p.id,'tenant',p.tenant_id,'application',t.application,'name',p.issuer_subject,
    'issuer',p.issuer,'passkey',k.id,'public_key',k.public_key,'counter',k.counter)
 FROM principal p JOIN tenant t ON t.id=p.tenant_id
 LEFT JOIN person_passkey k ON p_kind='credential' AND k.person=p.id AND k.credential=p_value
 WHERE p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now()) AND p.kind='person'
 AND ((p_kind='credential' AND k.id IS NOT NULL) OR (p_kind='enrol' AND EXISTS
    (SELECT 1 FROM person_enrolment e WHERE e.token_hash=p_value AND e.person=p.id AND NOT e.used AND e.expires_at>now())))
 AND (SELECT count(*) FROM person_challenge f WHERE f.person=p.id AND NOT f.accepted AND f.used_at>now()-interval '15 minutes')<10
$$;
