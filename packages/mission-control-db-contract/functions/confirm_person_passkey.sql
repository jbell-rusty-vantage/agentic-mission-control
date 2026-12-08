CREATE FUNCTION mission_control.confirm_person_passkey(p_key uuid,p_person uuid,p_challenge text,p_purpose text,p_count bigint,p_success boolean,p_act uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE k person_passkey%ROWTYPE;
BEGIN
 SELECT * INTO k FROM person_passkey WHERE id=p_key AND person=p_person AND tenant_id=current_tenant() FOR UPDATE;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM principal p WHERE p.id=p_person AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>now())) THEN RETURN false; END IF;
 INSERT INTO person_challenge(tenant_id,hash,person,purpose,accepted) VALUES(current_tenant(),p_challenge,p_person,p_purpose,
     p_success AND (k.counter=0 OR p_count>k.counter)) ON CONFLICT DO NOTHING;
 IF NOT FOUND OR NOT p_success OR (k.counter>0 AND p_count<=k.counter) THEN RETURN false; END IF;
 IF p_purpose='confirm' THEN
    UPDATE person_page_act SET passkey=p_key WHERE id=p_act AND person=p_person AND tenant_id=current_tenant() AND expires_at>now() AND reply IS NULL;
    IF NOT FOUND THEN RETURN false; END IF;
 END IF;
 UPDATE person_passkey SET counter=p_count WHERE id=k.id;
 RETURN true;
END $$;
