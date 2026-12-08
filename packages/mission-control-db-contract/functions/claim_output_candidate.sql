-- 13 §8 / 23 §7. Claim one ready registration. A lost worker's lease expires.
CREATE FUNCTION mission_control.claim_output_candidate(p_target text, p_claim_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE job mission_control.output_candidate%ROWTYPE;
BEGIN
  SELECT c.* INTO job FROM mission_control.output_candidate c
   WHERE c.target=p_target AND c.state IN ('pending','reconciling') AND c.retry_at<=clock_timestamp()
   ORDER BY c.retry_at,c.revision_id FOR UPDATE SKIP LOCKED LIMIT 1;
  IF NOT FOUND THEN RETURN NULL; END IF;
  UPDATE mission_control.output_candidate SET claim_id=p_claim_id,state='reconciling',
         retry_at=clock_timestamp()+interval '30 seconds'
   WHERE revision_id=job.revision_id AND target=p_target;
  RETURN (SELECT jsonb_build_object('revision',r.revision_id,'run',r.run_id,'address',r.address,'attempt',r.attempt,
          'hash',r.hash,'size',r.size,'registrationKey',job.registration_key,'intent',job.intent,'stated',r.stated)
          FROM mission_control.output_revision r WHERE r.revision_id=job.revision_id);
END
$$;
