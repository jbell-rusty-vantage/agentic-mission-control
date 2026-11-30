-- 06-provider-port-and-deep-agents-adapter, section 8, Function `put_provider_checkpoint_writes(...) -> integer`:
-- writes the writes of one task, the saver's aput_writes, by the rule of the library's own PostgreSQL saver
-- (replace on a conflict only when every channel is a special one), records the use of each value held in Blob
-- custody, and returns the number of rows inserted or replaced. Login: mc_unit.
-- reading: 06 lists no SQLSTATEs; MC605 checkpoint_write_invalid is this file's, and MC603 and MC604 are those of
-- put_provider_checkpoint.
CREATE FUNCTION mission_control.put_provider_checkpoint_writes(p_thread_id text, p_checkpoint_ns text,
  p_checkpoint_id text, p_task_id text, p_task_path text, p_writes jsonb, p_driver_drive integer,
  p_driver_attempt integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  v_tenant uuid := mission_control.current_tenant();
  v_elem jsonb;
  v_index integer := 0;
  v_has_value boolean;
  v_has_hash boolean;
  v_bytes bytea;
  v_drive integer;
  v_attempt integer;
  v_replace boolean;
  v_count integer := 0;
  v_written integer;
BEGIN
  -- guard on the writes: an array of objects, each with exactly one of value and value_hash, a value at most
  -- 1,048,576 bytes, a value_hash present for the tenant
  -- reading: a JSON null counts as absent; p_writes not an array, an element not an object, an idx that is not
  -- an integer, a missing channel or value_type, or a value that is not base64 are also checkpoint_write_invalid
  -- reading: a null namespace or checkpoint id is checkpoint_key_invalid, as in put_provider_checkpoint, and a
  -- null task id or task path is checkpoint_write_invalid, so that no error outside the class MC rises
  IF p_checkpoint_ns IS NULL OR p_checkpoint_id IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id, 'checkpoint_ns', p_checkpoint_ns,
        'checkpoint_id', p_checkpoint_id)::text;
  END IF;
  IF p_task_id IS NULL OR p_task_path IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
      DETAIL = json_build_object('field', 'task', 'task_id', p_task_id, 'task_path', p_task_path)::text;
  END IF;
  IF p_writes IS NULL OR jsonb_typeof(p_writes) <> 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
      DETAIL = json_build_object('field', 'writes')::text;
  END IF;
  FOR v_elem IN SELECT value FROM jsonb_array_elements(p_writes) LOOP
    -- reading: an idx outside the range of integer is checkpoint_write_invalid (tested as a numeric before the
    -- cast)
    IF jsonb_typeof(v_elem) <> 'object'
       OR NOT (CASE WHEN jsonb_typeof(v_elem -> 'idx') = 'number' AND (v_elem ->> 'idx') ~ '^-?[0-9]+$'
                    THEN (v_elem ->> 'idx')::numeric BETWEEN -2147483648 AND 2147483647
                    ELSE false END)
       OR jsonb_typeof(v_elem -> 'channel') IS DISTINCT FROM 'string'
       OR jsonb_typeof(v_elem -> 'value_type') IS DISTINCT FROM 'string' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'element')::text;
    END IF;
    v_has_value := coalesce(jsonb_typeof(v_elem -> 'value'), 'null') <> 'null';
    v_has_hash := coalesce(jsonb_typeof(v_elem -> 'value_hash'), 'null') <> 'null';
    IF v_has_value = v_has_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'value')::text;
    END IF;
    -- reading: an element given with a value_hash whose holder id
    -- '<thread_id>/<checkpoint_ns>/<checkpoint_id>/<task_id>/<idx>' would exceed 07's 1,000 characters is
    -- checkpoint_write_invalid, so that 07's MC708 never rises here; an element with an inline value forms no
    -- holder id, so the bound holds only where a hash is given, taken with the given thread id's own length
    IF v_has_hash
       AND char_length(p_thread_id) + 4 + char_length(p_checkpoint_ns) + char_length(p_checkpoint_id)
           + char_length(p_task_id) + char_length(v_elem ->> 'idx') > 1000 THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'holder_id',
          'holder_id_length', char_length(p_thread_id) + 4 + char_length(p_checkpoint_ns)
            + char_length(p_checkpoint_id) + char_length(p_task_id) + char_length(v_elem ->> 'idx'))::text;
    END IF;
    IF v_has_value THEN
      BEGIN
        v_bytes := decode(v_elem ->> 'value', 'base64');
      EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
          DETAIL = json_build_object('index', v_index, 'field', 'value', 'reason', 'base64')::text;
      END;
      IF octet_length(v_bytes) > 1048576 THEN
        RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
          DETAIL = json_build_object('index', v_index, 'field', 'value', 'bytes', octet_length(v_bytes))::text;
      END IF;
    ELSIF NOT mission_control.blob_present(v_tenant, v_elem ->> 'value_hash') THEN
      RAISE EXCEPTION USING ERRCODE = 'MC605', MESSAGE = 'checkpoint_write_invalid',
        DETAIL = json_build_object('index', v_index, 'field', 'value_hash',
          'value_hash', v_elem ->> 'value_hash')::text;
    END IF;
    v_index := v_index + 1;
  END LOOP;

  -- guard on the driver, as guard 4 of put_provider_checkpoint
  -- FOR SHARE, as in put_provider_checkpoint: a newer claim cannot commit between this read and the writes
  SELECT driver_drive, driver_attempt INTO v_drive, v_attempt
  FROM mission_control.provider_session
  WHERE tenant_id = v_tenant AND thread_id = p_thread_id
  FOR SHARE;
  IF FOUND AND (v_drive, v_attempt) > (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC604', MESSAGE = 'checkpoint_driver_superseded',
      DETAIL = json_build_object('thread_id', p_thread_id, 'driver', json_build_array(v_drive, v_attempt),
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;
  IF NOT FOUND OR (v_drive, v_attempt) IS DISTINCT FROM (p_driver_drive, p_driver_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC603', MESSAGE = 'checkpoint_key_invalid',
      DETAIL = json_build_object('thread_id', p_thread_id,
        'driver', CASE WHEN v_drive IS NULL THEN NULL ELSE json_build_array(v_drive, v_attempt) END,
        'given', json_build_array(p_driver_drive, p_driver_attempt))::text;
  END IF;

  -- the rule of a conflict: replace only when every element's channel is a special one
  v_replace := jsonb_array_length(p_writes) > 0 AND NOT EXISTS (
    SELECT 1 FROM jsonb_array_elements(p_writes) AS e(value)
    WHERE e.value ->> 'channel' NOT IN ('__error__', '__scheduled__', '__interrupt__', '__resume__'));

  FOR v_elem IN SELECT value FROM jsonb_array_elements(p_writes) LOOP
    v_has_value := coalesce(jsonb_typeof(v_elem -> 'value'), 'null') <> 'null';
    IF v_replace THEN
      INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
        task_id, task_path, idx, channel, value, value_hash, value_type)
      VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_task_id, p_task_path,
        (v_elem ->> 'idx')::integer, v_elem ->> 'channel',
        CASE WHEN v_has_value THEN decode(v_elem ->> 'value', 'base64') END,
        CASE WHEN v_has_value THEN NULL ELSE v_elem ->> 'value_hash' END,
        v_elem ->> 'value_type')
      ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO UPDATE
        SET task_path = EXCLUDED.task_path,
            channel = EXCLUDED.channel,
            value = EXCLUDED.value,
            value_hash = EXCLUDED.value_hash,
            value_type = EXCLUDED.value_type;
    ELSE
      INSERT INTO mission_control.provider_checkpoint_write (tenant_id, thread_id, checkpoint_ns, checkpoint_id,
        task_id, task_path, idx, channel, value, value_hash, value_type)
      VALUES (v_tenant, p_thread_id, p_checkpoint_ns, p_checkpoint_id, p_task_id, p_task_path,
        (v_elem ->> 'idx')::integer, v_elem ->> 'channel',
        CASE WHEN v_has_value THEN decode(v_elem ->> 'value', 'base64') END,
        CASE WHEN v_has_value THEN NULL ELSE v_elem ->> 'value_hash' END,
        v_elem ->> 'value_type')
      ON CONFLICT (tenant_id, thread_id, checkpoint_ns, checkpoint_id, task_id, idx) DO NOTHING;
    END IF;
    GET DIAGNOSTICS v_written = ROW_COUNT;
    v_count := v_count + v_written;
    -- the use of a value held in Blob custody, for each row written
    IF v_written > 0 AND NOT v_has_value THEN
      PERFORM mission_control.use_blob(v_tenant, v_elem ->> 'value_hash', 'provider_checkpoint_write',
        p_thread_id || '/' || p_checkpoint_ns || '/' || p_checkpoint_id || '/' || p_task_id || '/'
        || (v_elem ->> 'idx'));
    END IF;
  END LOOP;

  RETURN v_count;
END
$$;
