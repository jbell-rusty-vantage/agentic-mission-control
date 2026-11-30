-- 05-engine, section 8, Function `outstanding_work(p_run_id uuid, p_scope text, p_silence_s integer,
-- p_ending boolean) -> jsonb`: the level-triggered work list of A7 step 4, read and stamped in the caller's
-- transaction. Returns {"start": [[address, attempt, kind, plan_hash, configuration_hash, repair_turns]...],
-- "cancel": [[address, attempt]...]}, each list in address order.
-- reading: address order is codepoint order, COLLATE "C" (as Python's sorted())
CREATE FUNCTION mission_control.outstanding_work(p_run_id uuid, p_scope text, p_silence_s integer,
                                                 p_ending boolean) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_status text;
  v_start jsonb := '[]'::jsonb;
  v_cancel jsonb := '[]'::jsonb;
  v_bound timestamptz := now() - make_interval(secs => p_silence_s);
BEGIN
  SELECT status INTO v_status FROM mission_control.run WHERE id = p_run_id;
  IF v_status IS DISTINCT FROM 'ended' AND NOT COALESCE(p_ending, false) THEN
    WITH listed AS (
      UPDATE mission_control.unit_attempt a
         SET start_listed_at = now(),
             start_requested_at = COALESCE(a.start_requested_at, now())
        FROM mission_control.unit u
       WHERE u.run_id = p_run_id AND u.scope = p_scope AND u.status IN ('running', 'paused', 'waiting')
         AND a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
         AND a.settled_at IS NULL
         AND (a.start_listed_at IS NULL
              OR greatest(a.start_listed_at, a.session_started_at, a.alive_at) < v_bound)
      RETURNING a.address, a.attempt, u.kind, a.plan_hash, a.configuration_hash, a.repair_turns
    )
    SELECT COALESCE(jsonb_agg(jsonb_build_array(address, attempt, kind, plan_hash, configuration_hash,
                                                repair_turns) ORDER BY address COLLATE "C"), '[]'::jsonb)
      INTO v_start FROM listed;
  END IF;
  WITH listed AS (
    UPDATE mission_control.unit_attempt a
       SET cancel_listed_at = now()
      FROM mission_control.unit u
     WHERE u.run_id = p_run_id AND u.scope = p_scope AND u.status = 'cancelled'
       AND a.run_id = u.run_id AND a.address = u.address AND a.attempt = u.attempt
       AND a.settled_at IS NULL AND a.start_listed_at IS NOT NULL
       AND (a.cancel_listed_at IS NULL
            OR (a.cancel_listed_at < v_bound AND a.alive_at > a.cancel_listed_at))
    RETURNING a.address, a.attempt
  )
  SELECT COALESCE(jsonb_agg(jsonb_build_array(address, attempt) ORDER BY address COLLATE "C"), '[]'::jsonb)
    INTO v_cancel FROM listed;
  RETURN jsonb_build_object('start', v_start, 'cancel', v_cancel);
END
$$;
