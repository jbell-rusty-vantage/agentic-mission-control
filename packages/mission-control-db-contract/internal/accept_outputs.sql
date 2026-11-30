-- 05-engine, section 8, Function `accept_outputs(p_run_id uuid, p_address text, p_attempt integer,
-- p_outputs jsonb) -> void`: the stand-in of 13's acceptance inside the decision. One `accepted_head` row for
-- each output {name, hash, size, media_type}; the same hash stored writes nothing, another raises
-- DECISION_CONFLICT.
CREATE FUNCTION mission_control.accept_outputs(p_run_id uuid, p_address text, p_attempt integer,
                                               p_outputs jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_output jsonb;
  v_stored text;
BEGIN
  FOR v_output IN SELECT e FROM jsonb_array_elements(COALESCE(p_outputs, '[]'::jsonb)) AS e LOOP
    INSERT INTO mission_control.accepted_head (tenant_id, run_id, address, output, hash, size, media_type,
                                               attempt, accepted_at)
    VALUES (mission_control.current_tenant(), p_run_id, p_address, v_output->>'name', v_output->>'hash',
            (v_output->>'size')::bigint, v_output->>'media_type', p_attempt, now())
    ON CONFLICT (run_id, address, output) DO NOTHING;
    IF NOT FOUND THEN
      SELECT hash INTO v_stored FROM mission_control.accepted_head
       WHERE run_id = p_run_id AND address = p_address AND output = v_output->>'name';
      IF v_stored IS DISTINCT FROM v_output->>'hash' THEN
        RAISE EXCEPTION USING ERRCODE = 'MC511', MESSAGE = 'DECISION_CONFLICT',
          DETAIL = json_build_object('run_id', p_run_id, 'address', p_address, 'output', v_output->>'name',
                                     'stored_hash', v_stored, 'hash', v_output->>'hash')::text;
      END IF;
    END IF;
  END LOOP;
END
$$;
