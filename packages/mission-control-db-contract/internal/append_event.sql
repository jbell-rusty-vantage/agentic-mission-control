-- 07-record, section 8, Function `append_event(p_run_id uuid, p_scope text, p_type text, p_address text,
-- p_attempt integer, p_ids jsonb) -> void`: internal, no login. The Event writer at build step 2 (7.5): one
-- event row of 05's `run_journal`, unpositioned until the calling function's last statement (R-07-50).
CREATE FUNCTION mission_control.append_event(p_run_id uuid, p_scope text, p_type text, p_address text, p_attempt integer, p_ids jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_body jsonb;
  v_ordinal integer;
BEGIN
  -- reading: a null run id, scope, type, address, attempt or ids is out of its bounds and earns EVENT_INVALID,
  -- so that no error outside the class MC rises from run_journal's columns
  IF p_run_id IS NULL OR p_scope IS NULL
     OR p_type IS NULL OR p_type !~ '^[a-z][a-z_]*(\.[a-z][a-z_]*)+$'
     OR p_address IS NULL OR char_length(p_address) > 900
     OR p_attempt IS NULL OR p_attempt < 0
     OR p_ids IS NULL OR jsonb_typeof(p_ids) <> 'object' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC711', MESSAGE = 'EVENT_INVALID',
      DETAIL = json_build_object('run_id', p_run_id, 'scope', p_scope, 'type', p_type,
                                 'address_length', char_length(p_address),
                                 'attempt', p_attempt, 'ids_type', jsonb_typeof(p_ids))::text;
  END IF;
  v_body := jsonb_build_object('type', p_type, 'address', p_address, 'attempt', p_attempt, 'ids', p_ids);
  SELECT coalesce(max(ordinal), 0) + 1 INTO v_ordinal
  FROM run_journal WHERE run_id = p_run_id AND tx = txid_current();
  INSERT INTO run_journal (
    tenant_id, run_id, tx, ordinal, position, kind, scope, source, tick_id, loaded_position, scheduler,
    body, body_hash, event_type, at)
  VALUES (
    current_tenant(), p_run_id, txid_current(), v_ordinal, NULL, 'event', p_scope, NULL, NULL, NULL, NULL,
    v_body, 'sha256:' || encode(sha256(convert_to(v_body::text, 'UTF8')), 'hex'), p_type, now());
END
$$;
