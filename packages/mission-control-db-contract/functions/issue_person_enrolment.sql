-- Offline installer. A capability can enroll a new scoped person once. No credential is issued by this function.
CREATE FUNCTION mission_control.issue_person_enrolment(p_tenant uuid,p_person uuid,p_issuer text,p_name text,p_operations text[],p_items text[],p_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM tenant WHERE id=p_tenant) OR p_operations IS NULL OR cardinality(p_operations)=0
    OR p_items IS NULL OR p_hash !~ '^[a-f0-9]{64}$' THEN RETURN false; END IF;
 INSERT INTO principal(id,tenant_id,kind,issuer,issuer_subject,operations,catalog_items,written_by)
    VALUES(p_person,p_tenant,'person',p_issuer,p_name,p_operations,p_items,'installer')
    ON CONFLICT(id) DO NOTHING;
 PERFORM 1 FROM principal WHERE id=p_person AND tenant_id=p_tenant AND kind='person' AND issuer=p_issuer
    AND issuer_subject=p_name AND operations=p_operations AND catalog_items=p_items AND revoked_at IS NULL FOR UPDATE;
 IF NOT FOUND OR EXISTS(SELECT 1 FROM person_passkey WHERE person=p_person) THEN RETURN false; END IF;
 UPDATE person_enrolment SET used=true WHERE person=p_person AND NOT used;
 INSERT INTO person_enrolment(tenant_id,person,token_hash,expires_at) VALUES(p_tenant,p_person,p_hash,now()+interval '24 hours');
 RETURN true;
END $$;
