-- 06-provider-port-and-deep-agents-adapter, section 8, Function `copy_provider_thread(p_from_thread_id text,
-- p_to_thread_id text, p_upto_checkpoint_id text, p_unit_address text, p_attempt integer, p_session integer)
-- -> integer`: copies a session's checkpoints to a new session (the point of the namespace "" and every ancestor,
-- and of every other namespace each row not later than the point, each with its writes), leaves rows of the target
-- that exist, records each copied hash's use, and returns the number of checkpoints copied. Login: mc_unit.
-- reading: 06 lists no SQLSTATE; MC606 checkpoint_copy_invalid is this file's.
-- reading: a copied row's created_at is the time of the copying transaction, as 06's table defines the column
-- ("the time of the transaction that first wrote it", set by the function).
-- reading: a null or below-1 p_attempt or p_session and a null p_unit_address are checkpoint_copy_invalid, so that
-- no error outside the class MC rises from the columns.
CREATE FUNCTION mission_control.copy_provider_thread(p_from_thread_id text, p_to_thread_id text,
  p_upto_checkpoint_id text, p_unit_address text, p_attempt integer, p_session integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_point_at timestamptz;
  v_key_ns text[];
  v_key_id text[];
  v_row record;
  v_count integer := 0;
BEGIN
  SELECT created_at INTO v_point_at
  FROM mission_control.provider_checkpoint
  WHERE tenant_id = v_tenant AND thread_id = p_from_thread_id AND checkpoint_ns = ''
    AND checkpoint_id = p_upto_checkpoint_id;
  IF NOT FOUND OR p_to_thread_id IS NULL OR char_length(p_to_thread_id) NOT BETWEEN 1 AND 64
     OR p_attempt IS NULL OR p_attempt < 1 OR p_session IS NULL OR p_session < 1 OR p_unit_address IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC606', MESSAGE = 'checkpoint_copy_invalid',
      DETAIL = json_build_object('from_thread_id', p_from_thread_id, 'to_thread_id', p_to_thread_id,
        'upto_checkpoint_id', p_upto_checkpoint_id, 'point_found', FOUND, 'attempt', p_attempt,
        'session', p_session)::text;
  END IF;

  -- the point of the namespace "" and every ancestor, followed by parent_checkpoint_id; and, of every other
  -- namespace, each row not later than the point
  WITH RECURSIVE chain (checkpoint_id, parent_checkpoint_id) AS (
    SELECT c.checkpoint_id, c.parent_checkpoint_id
    FROM mission_control.provider_checkpoint c
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns = ''
      AND c.checkpoint_id = p_upto_checkpoint_id
    UNION
    SELECT c.checkpoint_id, c.parent_checkpoint_id
    FROM mission_control.provider_checkpoint c
    JOIN chain ON c.checkpoint_id = chain.parent_checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns = ''
  ),
  keys (checkpoint_ns, checkpoint_id) AS (
    SELECT '', checkpoint_id FROM chain
    UNION
    SELECT c.checkpoint_ns, c.checkpoint_id
    FROM mission_control.provider_checkpoint c
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.checkpoint_ns <> ''
      AND c.created_at <= v_point_at
  )
  SELECT array_agg(checkpoint_ns), array_agg(checkpoint_id) INTO v_key_ns, v_key_id FROM keys;

  -- reading: a row that names a hash forms a holder id under the target thread for 07's use_blob, bounded at
  -- 1,000 characters; a copy whose holder id would pass it is checkpoint_copy_invalid before anything is written,
  -- so that 07's BLOB_INVALID cannot rise inside this function (the completeness review of MCB-5, CO-15).
  IF EXISTS (
    SELECT 1 FROM mission_control.provider_checkpoint c
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = c.checkpoint_ns AND k.checkpoint_id = c.checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id AND c.body_hash IS NOT NULL
      AND char_length(p_to_thread_id) + 2 + char_length(c.checkpoint_ns) + char_length(c.checkpoint_id) > 1000
  ) OR EXISTS (
    SELECT 1 FROM mission_control.provider_checkpoint_write w
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = w.checkpoint_ns AND k.checkpoint_id = w.checkpoint_id
    WHERE w.tenant_id = v_tenant AND w.thread_id = p_from_thread_id AND w.value_hash IS NOT NULL
      AND char_length(p_to_thread_id) + 4 + char_length(w.checkpoint_ns) + char_length(w.checkpoint_id)
        + char_length(w.task_id) + char_length(w.idx::text) > 1000
  ) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC606', MESSAGE = 'checkpoint_copy_invalid',
      DETAIL = json_build_object('to_thread_id', p_to_thread_id, 'field', 'holder_id')::text;
  END IF;

  -- the checkpoints; rows of the target that exist are left
  FOR v_row IN
    INSERT INTO mission_control.provider_checkpoint (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
      parent_checkpoint_id, run_id, unit_address, attempt, session, body, body_hash, body_type, metadata, created_at)
    SELECT c.tenant_id, p_to_thread_id, c.checkpoint_ns, c.checkpoint_id, c.parent_checkpoint_id, c.run_id,
      p_unit_address, p_attempt, p_session, c.body, c.body_hash, c.body_type, c.metadata, now()
    FROM mission_control.provider_checkpoint c
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = c.checkpoint_ns AND k.checkpoint_id = c.checkpoint_id
    WHERE c.tenant_id = v_tenant AND c.thread_id = p_from_thread_id
    ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id) DO NOTHING
    RETURNING checkpoint_ns, checkpoint_id, body_hash
  LOOP
    v_count := v_count + 1;
    IF v_row.body_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(v_tenant, v_row.body_hash, 'provider_checkpoint',
        p_to_thread_id || '/' || v_row.checkpoint_ns || '/' || v_row.checkpoint_id);
    END IF;
  END LOOP;

  -- their writes
  FOR v_row IN
    INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
      task_id, task_path, idx, channel, value, value_hash, value_type)
    SELECT w.tenant_id, p_to_thread_id, w.checkpoint_ns, w.checkpoint_id, w.task_id, w.task_path, w.idx,
      w.channel, w.value, w.value_hash, w.value_type
    FROM mission_control.provider_checkpoint_write w
    JOIN unnest(v_key_ns, v_key_id) AS k (checkpoint_ns, checkpoint_id)
      ON k.checkpoint_ns = w.checkpoint_ns AND k.checkpoint_id = w.checkpoint_id
    WHERE w.tenant_id = v_tenant AND w.thread_id = p_from_thread_id
    ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING
    RETURNING checkpoint_ns, checkpoint_id, task_id, idx, value_hash
  LOOP
    IF v_row.value_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(v_tenant, v_row.value_hash, 'provider_checkpoint_write',
        p_to_thread_id || '/' || v_row.checkpoint_ns || '/' || v_row.checkpoint_id || '/' || v_row.task_id
        || '/' || v_row.idx::text);
    END IF;
  END LOOP;

  RETURN v_count;
END
$$;
