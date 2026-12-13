-- 13-transfer-and-outputs, section 5.1: resolve a committed target observation for the originating attempt.
CREATE FUNCTION mission_control.read_candidate_operation(p_run_id uuid,p_address text,p_attempt integer,
  p_output text,p_revision integer,p_target text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
 SELECT jsonb_build_object('operation',c.receipt->'handle','key',c.registration_key,
      'target',c.target,'input_digest',c.receipt->'effect'->>'semanticPayloadDigest',
      'disposition',c.receipt->>'outcome','evidence_ref',c.receipt->>'digest',
      'served_revision',r.revision_id,'artifact',c.receipt->'nativeReceiptRef',
      'registration_state',c.receipt#>'{details,state}',
      'postconditions',c.receipt#>'{details,postconditions}')
 FROM output_revision r JOIN output_candidate c USING (tenant_id,revision_id)
 WHERE r.tenant_id=current_tenant() AND r.run_id=p_run_id AND r.address=p_address AND r.attempt=p_attempt AND r.output=p_output
   AND r.revision=p_revision AND c.target=p_target AND c.state='registered'
   AND c.receipt->>'outcome'='applied' AND c.receipt->'effect'->>'effectKey'=c.registration_key
   AND c.registration_key=r.revision_id::text || '/' || p_target AND c.intent->>'target'=p_target
   AND c.receipt->'details'->>'servedRevision'=r.revision_id::text
   AND c.receipt->'nativeReceiptRef'->>'digest'=r.hash
$$;
