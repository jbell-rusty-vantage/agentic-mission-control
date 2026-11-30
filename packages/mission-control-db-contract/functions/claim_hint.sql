-- 05-engine, section 8, Function `claim_hint(p_run_id uuid, p_address text) -> boolean`: sets the hint flag of
-- the unit's own scope when it is not set, in one statement. True when this call set it: the unit then sends
-- its one Signal. A missing unit or head updates nothing.
CREATE FUNCTION mission_control.claim_hint(p_run_id uuid, p_address text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  UPDATE mission_control.run_head SET hint = true, hint_set_at = now()
    FROM mission_control.unit
   WHERE unit.run_id = p_run_id AND unit.address = p_address
     AND run_head.run_id = p_run_id AND run_head.scope = unit.scope
     AND run_head.hint = false;
  RETURN FOUND;
END
$$;
