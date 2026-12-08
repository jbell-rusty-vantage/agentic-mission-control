-- Store only a current claim's observation. Completed receipts are immutable.
CREATE FUNCTION mission_control.finish_export_delivery(p_key uuid,p_claim uuid,p_state text,p_receipt jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
BEGIN
 IF p_state IS NULL OR p_state NOT IN ('delivered','refused','reconciling')
 OR jsonb_typeof(p_receipt) IS DISTINCT FROM 'object' OR octet_length(p_receipt::text)>1048576
 THEN RETURN false; END IF;
 UPDATE export_delivery SET state=p_state,receipt=p_receipt,claim_id=NULL,retry_at=clock_timestamp()+interval '10 seconds'
 WHERE tenant_id=current_tenant() AND key=p_key AND claim_id=p_claim AND state IN ('pending','reconciling');
 RETURN FOUND;
END $$;
