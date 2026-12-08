-- Stage, show or complete an immutable request. Re-dispatch after an ambiguous result uses the same request id.
CREATE FUNCTION mission_control.person_act(p_mode text,p_person uuid,p_actor uuid,p_id uuid,p_request text,p_name text,p_fields jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE a person_page_act%ROWTYPE;
BEGIN
 IF p_mode='request' THEN
   INSERT INTO person_page_act(tenant_id,person,creator,request_id,operation,fields)
    VALUES(current_tenant(),p_person,p_actor,p_request,p_name,p_fields)
    ON CONFLICT(tenant_id,creator,request_id) DO NOTHING;
   SELECT * INTO a FROM person_page_act WHERE tenant_id=current_tenant() AND creator=p_actor AND request_id=p_request;
   IF a.operation<>p_name OR a.fields<>p_fields OR a.person<>p_person THEN RETURN jsonb_build_object('state','conflict'); END IF;
 ELSE
   SELECT * INTO a FROM person_page_act WHERE tenant_id=current_tenant() AND id=p_id AND person=p_person AND person=p_actor;
   IF NOT FOUND OR a.expires_at<=now() THEN RETURN NULL; END IF;
   IF p_mode='finish' THEN
     UPDATE person_page_act SET reply=coalesce(reply,p_fields) WHERE id=a.id AND passkey IS NOT NULL RETURNING * INTO a;
     IF NOT FOUND THEN RETURN NULL; END IF;
   END IF;
 END IF;
 RETURN jsonb_build_object('state',CASE WHEN a.reply IS NULL THEN 'pending' ELSE 'settled' END,
    'id',a.id,'person',a.person,'operation',a.operation,'fields',a.fields,'passkey',a.passkey,'reply',a.reply);
END $$;
