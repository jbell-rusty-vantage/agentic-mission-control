-- Offline installation only. The recipient has already enrolled a passkey.
CREATE FUNCTION mission_control.update_person_operations(p_tenant uuid,p_person uuid,p_before text[],p_after text[]) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE old_ops text[];
BEGIN
 SELECT operations INTO old_ops FROM principal p WHERE p.id=p_person AND p.tenant_id=p_tenant
 AND p.kind='person' AND p.revoked_at IS NULL AND EXISTS(SELECT 1 FROM person_passkey WHERE person=p.id) FOR UPDATE;
 IF NOT FOUND OR old_ops IS NULL OR p_before IS NULL OR p_after IS NULL OR cardinality(p_after)>128 OR
  p_after IS DISTINCT FROM ARRAY(SELECT DISTINCT op FROM unnest(p_after) op ORDER BY op COLLATE "C") OR
  EXISTS(SELECT FROM unnest(p_after) op WHERE op IS NULL OR op !~ '^[a-z][a-z0-9_]{0,63}$')
 THEN RETURN 'unavailable'; END IF;
 IF old_ops=p_after THEN RETURN 'unchanged'; END IF;
 IF old_ops<>p_before THEN RETURN 'conflict'; END IF;
 UPDATE principal SET operations=p_after WHERE tenant_id=p_tenant AND id=p_person;
 INSERT INTO person_grant_revision(tenant_id,person,old_operations,new_operations) VALUES(p_tenant,p_person,old_ops,p_after);
 RETURN 'updated';
END $$;
