-- 13 §8 / 23 §7. Only the active claimant may attach this outcome to this revision.
CREATE FUNCTION mission_control.settle_output_candidate(p_revision_id uuid, p_target text, p_claim_id uuid, p_state text, p_receipt jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_state NOT IN ('registered','refused','reconciling') OR jsonb_typeof(p_receipt) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'invalid candidate disposition';
  END IF;
  UPDATE mission_control.output_candidate SET receipt=p_receipt,state=p_state,claim_id=NULL
   WHERE revision_id=p_revision_id AND target=p_target AND claim_id=p_claim_id AND state='reconciling';
  RETURN FOUND;
END
$$;
