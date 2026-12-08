CREATE FUNCTION mission_control.enrol_person_passkey(p_person uuid,p_token_hash text,p_credential text,p_public_key text,p_counter bigint) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE result uuid;
BEGIN
 UPDATE person_enrolment SET used=true WHERE tenant_id=current_tenant() AND person=p_person AND token_hash=p_token_hash AND NOT used AND expires_at>now();
 IF NOT FOUND THEN RETURN NULL; END IF;
 INSERT INTO person_passkey(tenant_id,person,credential,public_key,counter)
 VALUES(current_tenant(),p_person,p_credential,p_public_key,p_counter) RETURNING id INTO result;
 RETURN result;
END $$;
