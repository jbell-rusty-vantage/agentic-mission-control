-- 04-launch, section 8, Function `approval_effective_state(p_kind text, p_state text, p_lapses_at timestamptz,
-- p_at timestamptz) -> text`: the database's copy of effective_state (A6): `lapsed` when a live stored state's
-- lapses_at is not after p_at; otherwise the stored state. A pure function.
CREATE FUNCTION mission_control.approval_effective_state(p_kind text, p_state text, p_lapses_at timestamptz, p_at timestamptz) RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF ((p_kind = 'one_start' AND p_state IN ('pending', 'approved'))
      OR (p_kind = 'standing' AND p_state IN ('pending', 'active')))
     AND p_at >= p_lapses_at THEN
    RETURN 'lapsed';
  END IF;
  RETURN p_state;
END
$$;
