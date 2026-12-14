-- 07-record, section 8, Function `append_entries(p_run_id uuid, p_unit_address text, p_attempt integer,
-- p_session integer, p_sub text, p_batch_id uuid, p_batch jsonb) -> jsonb`: one batch of operations on one
-- session log, in one transaction (A1). Idempotent on (run, session log, batch id); returns A1 step 9's reply.
CREATE FUNCTION mission_control.append_entries(p_run_id uuid, p_unit_address text, p_attempt integer, p_session integer, p_sub text, p_batch_id uuid, p_batch jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  -- The 32 kinds of 7.3; append_entries holds them as a constant of its own.
  c_kinds constant text[] := ARRAY[
    'session_started', 'plan_delivered', 'model_call', 'message', 'tool_call', 'point', 'turn_ended',
    'provider_status', 'fault', 'output_submitted', 'output_refused', 'session_ended',
    'reasoning', 'shell', 'file_read', 'file_edit', 'web_search', 'web_read', 'knowledge_read',
    'knowledge_write', 'subagent_call', 'request', 'approval', 'addition', 'input_opened', 'skill_loaded',
    'memory_opened', 'compaction', 'relay', 'checklist', 'hook_ran', 'artifact', 'workspace_snapshot'];
  c_reasons constant text[] := ARRAY['worker_lost', 'interrupted', 'session_failed', 'stopped', 'superseded'];
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_sub text;
  v_log text;
  v_hash text;
  v_tenant uuid;
  v_prior mission_control.entry_batch%ROWTYPE;
  v_seq integer;
  v_changes jsonb := '[]'::jsonb;
  v_change jsonb;
  v_first bigint;
  v_entry uuid;
  v_model boolean := false;
  v_had_model boolean;
  v_opened jsonb := '{}';
  v_ops jsonb := '[]';
  v_keys text[] := ARRAY[]::text[];
  v_key_hashes text[] := ARRAY[]::text[];
  v_abandoned integer := 0;
  v_rows jsonb;
  v_reply jsonb;
  -- one element
  e jsonb;
  i integer;
  v_op text;
  v_key text;
  v_kind text;
  v_allowed text[];
  v_required text[];
  v_field text;
  v_time timestamptz;
  v_body jsonb;
  v_has_body boolean;
  v_blob_body boolean;
  v_inline bytea;
  v_c integer;
  v_k text;
  r mission_control.entry%ROWTYPE;
  v_found boolean;
  v_id uuid;
  v_outcome text;
  v_differs boolean;
  v_count integer;
  v_e_trust text;
  v_e_terms text;
BEGIN
  -- 1. Arguments.
  v_field := CASE
    WHEN p_run_id IS NULL THEN 'p_run_id'
    WHEN p_unit_address IS NULL OR char_length(p_unit_address) NOT BETWEEN 1 AND 900 THEN 'p_unit_address'
    WHEN p_attempt IS NULL OR p_attempt < 1 THEN 'p_attempt'
    WHEN p_session IS NULL OR p_session < 1 THEN 'p_session'
    WHEN p_sub IS NOT NULL AND (p_sub !~ '^sub:[a-z0-9][a-z0-9_.-]*(/sub:[a-z0-9][a-z0-9_.-]*)*$'
                                OR char_length(p_sub) > 300) THEN 'p_sub'
    WHEN p_batch_id IS NULL THEN 'p_batch_id'
    -- reading: a p_batch that is null or not an array is out of its bounds (`arguments`); an empty or a long
    -- array, or a long text, is `size`
    WHEN p_batch IS NULL OR jsonb_typeof(p_batch) <> 'array' THEN 'p_batch'
    ELSE NULL END;
  IF v_field IS NOT NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
      DETAIL = json_build_object('reason', 'arguments', 'field', v_field)::text;
  END IF;
  IF jsonb_array_length(p_batch) NOT BETWEEN 1 AND 1000 OR octet_length(p_batch::text) > 4194304 THEN
    RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
      DETAIL = json_build_object('reason', 'size', 'operations', jsonb_array_length(p_batch),
                                 'bytes', octet_length(p_batch::text))::text;
  END IF;
  v_sub := coalesce(p_sub, '');
  v_log := p_unit_address || '/attempt:' || p_attempt::text || '/session:' || p_session::text
           || (CASE WHEN v_sub = '' THEN '' ELSE '/' || v_sub END);
  v_hash := 'sha256:' || encode(sha256(convert_to(p_batch::text, 'UTF8')), 'hex');
  v_tenant := current_tenant();

  -- 2. The attempt row of 05 exists.
  IF NOT EXISTS (SELECT 1 FROM unit_attempt
                 WHERE run_id = p_run_id AND address = p_unit_address AND attempt = p_attempt) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC702', MESSAGE = 'ATTEMPT_UNKNOWN',
      DETAIL = json_build_object('run_id', p_run_id, 'unit_address', p_unit_address, 'attempt', p_attempt)::text;
  END IF;

  -- 3. One writer of the session log at a time, until the commit (R-07-23).
  PERFORM pg_advisory_xact_lock(hashtextextended(p_run_id::text || '|' || v_log, 7));

  -- 4. A repeat (R-07-19).
  SELECT * INTO v_prior FROM entry_batch
  WHERE run_id = p_run_id AND address = v_log AND batch_id = p_batch_id;
  IF FOUND THEN
    IF v_prior.batch_hash <> v_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'MC713', MESSAGE = 'BATCH_ID_REUSED',
        DETAIL = json_build_object('batch_id', p_batch_id, 'address', v_log)::text;
    END IF;
    PERFORM mark_alive(p_run_id, p_unit_address, p_attempt, false);
    RETURN v_prior.reply;
  END IF;

  -- 5.
  SELECT coalesce(max(seq), 0) INTO v_seq FROM entry WHERE run_id = p_run_id AND address = v_log;
  v_had_model := EXISTS (SELECT 1 FROM entry
                         WHERE run_id = p_run_id AND unit_address = p_unit_address AND attempt = p_attempt
                           AND kind = 'model_call');

  -- 6. Each element, in order.
  FOR e, i IN SELECT x.value, (x.n - 1)::integer FROM jsonb_array_elements(p_batch) WITH ORDINALITY AS x(value, n)
  LOOP
    -- Its fields, their JSON types and their bounds (`field`), the kind (`kind`), build step 2 (`step`).
    IF jsonb_typeof(e) <> 'object' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', 'op')::text;
    END IF;
    -- reading: `frames` is refused with the reason `step` (A1 step 6, 5.3), before the rule that refuses a
    -- field the operation does not take (`field`)
    IF e ? 'frames' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'step', 'index', i, 'field', 'frames')::text;
    END IF;
    v_op := CASE WHEN jsonb_typeof(e -> 'op') = 'string' THEN e ->> 'op' END;
    IF v_op = 'open' THEN
      v_required := ARRAY['op', 'key', 'kind', 'version', 'time', 'actor', 'facts', 'body', 'uses', 'trust', 'filled_in'];
      v_allowed := v_required || ARRAY['after_point', 'cause', 'data_class', 'level', 'level_note', 'terms'];
    ELSIF v_op = 'close' THEN
      v_required := ARRAY['op', 'key', 'kind', 'reopened', 'facts', 'body'];
      v_allowed := v_required || ARRAY['trust', 'terms'];
    ELSIF v_op = 'abandon' THEN
      v_required := ARRAY['op', 'key', 'kind', 'reopened', 'reason'];
      v_allowed := v_required;
    ELSIF v_op = 'abandon_open' THEN
      v_required := ARRAY['op', 'reason'];
      v_allowed := v_required;
    ELSE
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', 'op')::text;
    END IF;
    SELECT f INTO v_field FROM unnest(v_required) AS f WHERE NOT e ? f LIMIT 1;
    IF v_field IS NULL THEN
      SELECT k INTO v_field FROM jsonb_object_keys(e) AS k WHERE k <> ALL (v_allowed) LIMIT 1;
    END IF;
    IF v_field IS NOT NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', v_field)::text;
    END IF;

    v_field := NULL;
    v_key := NULL;
    v_kind := NULL;
    IF v_op <> 'abandon_open' THEN
      IF jsonb_typeof(e -> 'key') <> 'string' OR char_length(e ->> 'key') NOT BETWEEN 1 AND 2000 THEN
        v_field := 'key';
      ELSIF jsonb_typeof(e -> 'kind') <> 'string' THEN
        v_field := 'kind';
      END IF;
      v_key := e ->> 'key';
      v_kind := e ->> 'kind';
    END IF;
    IF v_field IS NULL AND v_op = 'open' THEN
      v_field := CASE
        -- reading: an integer is a JSON number written as an integer (`1.0` is refused), tested on its text before
        -- any cast, so that no 22P02 rises from the casts below (07: no error outside the class MC)
        WHEN jsonb_typeof(e -> 'version') <> 'number' OR (e ->> 'version') !~ '^-?[0-9]+$'
             OR (CASE WHEN (e ->> 'version') ~ '^-?[0-9]+$' THEN (e ->> 'version')::numeric > 2147483647
                      ELSE true END) THEN 'version'
        WHEN jsonb_typeof(e -> 'time') <> 'string'
             OR (e ->> 'time') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?([Zz]|[+-][0-9]{2}:[0-9]{2})$' THEN 'time'
        WHEN jsonb_typeof(e -> 'actor') <> 'object'
             OR coalesce(e -> 'actor' ->> 'kind', '') NOT IN ('agent', 'person', 'engine', 'hook', 'provider')
             OR jsonb_typeof(e -> 'actor' -> 'kind') <> 'string'
             OR coalesce(jsonb_typeof(e -> 'actor' -> 'ref'), 'missing') NOT IN ('string', 'null') THEN 'actor'
        WHEN jsonb_typeof(e -> 'facts') <> 'object' THEN 'facts'
        WHEN jsonb_typeof(e -> 'uses') <> 'array'
             OR jsonb_path_exists(e -> 'uses', '$[*] ? (!(@.ref.type() == "string" && @.hash.type() == "string"))') THEN 'uses'
        WHEN coalesce(jsonb_typeof(e -> 'after_point'), 'null') NOT IN ('string', 'null') THEN 'after_point'
        WHEN coalesce(jsonb_typeof(e -> 'cause'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'cause') <> 'object'
                  OR jsonb_typeof(e -> 'cause' -> 'kind') IS DISTINCT FROM 'string'
                  OR (e -> 'cause' ->> 'kind') NOT IN ('entry', 'command', 'event')
                  OR jsonb_typeof(e -> 'cause' -> 'id') IS DISTINCT FROM 'string') THEN 'cause'
        WHEN jsonb_typeof(e -> 'trust') <> 'string' OR (e ->> 'trust') NOT IN ('inside', 'outside') THEN 'trust'
        WHEN coalesce(jsonb_typeof(e -> 'level'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'level') <> 'string' OR (e ->> 'level') NOT IN ('native', 'emulated', 'absent')) THEN 'level'
        WHEN coalesce(jsonb_typeof(e -> 'level_note'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'level_note') <> 'string' OR char_length(e ->> 'level_note') > 200) THEN 'level_note'
        WHEN coalesce(jsonb_typeof(e -> 'terms'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'terms') <> 'string' OR (e ->> 'terms') NOT IN ('cite', 'display_only')) THEN 'terms'
        WHEN jsonb_typeof(e -> 'filled_in') <> 'boolean' THEN 'filled_in'
        ELSE NULL END;
      IF v_field IS NULL THEN
        BEGIN
          v_time := (e ->> 'time')::timestamptz;
        EXCEPTION WHEN OTHERS THEN
          v_field := 'time';
        END;
      END IF;
    ELSIF v_field IS NULL AND v_op = 'close' THEN
      v_field := CASE
        WHEN jsonb_typeof(e -> 'facts') <> 'object' THEN 'facts'
        WHEN coalesce(jsonb_typeof(e -> 'trust'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'trust') <> 'string' OR (e ->> 'trust') <> 'outside') THEN 'trust'
        WHEN coalesce(jsonb_typeof(e -> 'terms'), 'null') <> 'null'
             AND (jsonb_typeof(e -> 'terms') <> 'string' OR (e ->> 'terms') NOT IN ('cite', 'display_only')) THEN 'terms'
        ELSE NULL END;
    END IF;
    IF v_field IS NULL AND v_op IN ('close', 'abandon') THEN
      IF jsonb_typeof(e -> 'reopened') NOT IN ('number', 'null')
         OR (jsonb_typeof(e -> 'reopened') = 'number'
             AND ((e ->> 'reopened') !~ '^-?[0-9]+$'
                  OR (CASE WHEN (e ->> 'reopened') ~ '^-?[0-9]+$'
                           THEN abs((e ->> 'reopened')::numeric) > 2147483647 ELSE true END))) THEN
        v_field := 'reopened';
      END IF;
    END IF;
    IF v_field IS NULL AND v_op IN ('abandon', 'abandon_open') THEN
      IF jsonb_typeof(e -> 'reason') <> 'string' OR (e ->> 'reason') <> ALL (c_reasons) THEN
        v_field := 'reason';
      END IF;
    END IF;
    -- The body, of an open or a close.
    v_body := NULL;
    v_has_body := false;
    v_blob_body := false;
    v_inline := NULL;
    IF v_field IS NULL AND v_op IN ('open', 'close') THEN
      v_body := e -> 'body';
      IF jsonb_typeof(v_body) = 'object' THEN
        v_has_body := true;
        -- reading: a body holds exactly its six fields; one missing or one more is `field`
        IF NOT (v_body ?& ARRAY['hash', 'size', 'media_type', 'inline', 'excerpt', 'not_kept'])
           OR EXISTS (SELECT 1 FROM jsonb_object_keys(v_body) AS k
                      WHERE k NOT IN ('hash', 'size', 'media_type', 'inline', 'excerpt', 'not_kept'))
           OR jsonb_typeof(v_body -> 'hash') <> 'string' OR (v_body ->> 'hash') !~ c_hash
           OR jsonb_typeof(v_body -> 'size') <> 'number'
           OR (v_body ->> 'size') !~ '^[0-9]+$'
           OR (CASE WHEN (v_body ->> 'size') ~ '^[0-9]+$'
                    THEN (v_body ->> 'size')::numeric > 9223372036854775807 ELSE true END)
           OR jsonb_typeof(v_body -> 'media_type') <> 'string'
           OR char_length(v_body ->> 'media_type') NOT BETWEEN 1 AND 255
           OR jsonb_typeof(v_body -> 'inline') NOT IN ('string', 'null')
           OR jsonb_typeof(v_body -> 'excerpt') NOT IN ('string', 'null')
           OR char_length(v_body ->> 'excerpt') > 2000
           OR jsonb_typeof(v_body -> 'not_kept') <> 'boolean'
           OR (jsonb_typeof(v_body -> 'inline') = 'string' AND (v_body ->> 'not_kept')::boolean) THEN
          v_field := 'body';
        END IF;
        IF v_field IS NULL AND jsonb_typeof(v_body -> 'inline') = 'string' THEN
          BEGIN
            v_inline := decode(v_body ->> 'inline', 'base64');
          EXCEPTION WHEN OTHERS THEN
            -- reading: an inline that is not base64 is of the wrong type (`field`)
            v_field := 'body';
          END;
        END IF;
      ELSIF jsonb_typeof(v_body) <> 'null' THEN
        v_field := 'body';
      END IF;
    END IF;
    IF v_field IS NOT NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'field', 'index', i, 'field', v_field)::text;
    END IF;
    IF v_op <> 'abandon_open'
       AND (v_kind <> ALL (c_kinds) OR (v_op = 'open' AND (e ->> 'version')::numeric < 1)) THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'kind', 'index', i, 'field', CASE WHEN v_kind <> ALL (c_kinds) THEN 'kind' ELSE 'version' END)::text;
    END IF;
    IF v_op = 'open' AND coalesce(jsonb_typeof(e -> 'data_class'), 'null') <> 'null' THEN
      RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
        DETAIL = json_build_object('reason', 'step', 'index', i, 'field', 'data_class')::text;
    END IF;
    IF v_has_body THEN
      IF v_inline IS NOT NULL THEN
        IF octet_length(v_inline) <> (v_body ->> 'size')::bigint OR octet_length(v_inline) > 65536 THEN
          RAISE EXCEPTION USING ERRCODE = 'MC701', MESSAGE = 'BATCH_INVALID',
            DETAIL = json_build_object('reason', 'inline', 'index', i, 'field', 'body')::text;
        END IF;
      ELSIF NOT (v_body ->> 'not_kept')::boolean THEN
        v_blob_body := true;
        IF NOT blob_present(v_tenant, v_body ->> 'hash') THEN
          RAISE EXCEPTION USING ERRCODE = 'MC707', MESSAGE = 'BLOB_MISSING',
            DETAIL = json_build_object('index', i, 'hash', v_body ->> 'hash')::text;
        END IF;
      END IF;
    END IF;

    v_outcome := NULL;
    v_differs := false;
    IF v_op = 'abandon_open' THEN
      -- d.
      v_count := 0;
      FOR v_entry IN SELECT id FROM entry WHERE run_id=p_run_id AND address=v_log AND state='open' ORDER BY seq LOOP
        UPDATE entry SET state='abandoned', abandoned_reason=e->>'reason' WHERE id=v_entry;
        v_changes := v_changes || jsonb_build_array(record_descriptor(v_entry));
        v_count := v_count+1;
      END LOOP;
      v_abandoned := v_abandoned + v_count;
      v_outcome := 'abandoned';
    ELSE
      v_k := 'sha256:' || encode(sha256(convert_to(v_log || chr(10) || v_key, 'UTF8')), 'hex');
      SELECT * INTO r FROM entry WHERE run_id = p_run_id AND key_hash = v_k FOR UPDATE;
      v_found := FOUND;
      IF v_found AND v_op = 'open' AND v_kind IN ('output_submitted','output_refused')
         AND r.kind IN ('output_submitted','output_refused')
         AND (r.facts->>'name' IS DISTINCT FROM e->'facts'->>'name'
              OR r.facts->>'request_hash' IS DISTINCT FROM e->'facts'->>'request_hash') THEN
        RAISE EXCEPTION USING ERRCODE = 'MCD01', MESSAGE = 'OUTPUT_KEY_CONFLICT',
          DETAIL = json_build_object('code','OUTPUT_KEY_CONFLICT','field','operation_id',
                                     'retryable',false,'operation_id',v_key)::text;
      END IF;
      IF v_found AND r.kind <> v_kind THEN
        RAISE EXCEPTION USING ERRCODE = 'MC703', MESSAGE = 'ENTRY_KIND_CONFLICT',
          DETAIL = json_build_object('index', i, 'key', v_key, 'kind', v_kind, 'stored_kind', r.kind)::text;
      END IF;
      IF NOT v_found AND v_op IN ('close', 'abandon') THEN
        RAISE EXCEPTION USING ERRCODE = 'MC704', MESSAGE = 'ENTRY_UNKNOWN',
          DETAIL = json_build_object('index', i, 'key', v_key)::text;
      END IF;

      IF v_op = 'open' THEN
        -- a.
        IF NOT v_found THEN
          v_seq := v_seq + 1;
          INSERT INTO entry (
            tenant_id, run_id, unit_address, attempt, session, sub, seq, key, key_hash, position, kind,
            kind_version, state, time, actor, facts, body_hash, body_size, body_media_type, body_inline,
            excerpt, not_kept, frames, uses, after_point, cause, trust, data_class, level, level_note, terms,
            filled_in, reopened, abandoned_reason, recorded_at)
          VALUES (
            v_tenant, p_run_id, p_unit_address, p_attempt, p_session, v_sub, v_seq, v_key, v_k, NULL, v_kind,
            (e ->> 'version')::integer, 'open', v_time, e -> 'actor', e -> 'facts',
            CASE WHEN v_has_body THEN v_body ->> 'hash' END,
            CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint END,
            CASE WHEN v_has_body THEN v_body ->> 'media_type' END,
            v_inline,
            CASE WHEN v_has_body THEN v_body ->> 'excerpt' END,
            CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE false END,
            NULL, e -> 'uses', e ->> 'after_point', CASE WHEN jsonb_typeof(e -> 'cause') = 'object' THEN e -> 'cause' END,
            e ->> 'trust', NULL, e ->> 'level', e ->> 'level_note', e ->> 'terms',
            (e ->> 'filled_in')::boolean, 0, NULL, now())
          RETURNING id INTO v_id;

          v_opened := v_opened || jsonb_build_object(v_key, 0);
          IF v_blob_body THEN
            PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', v_id::text);
          END IF;
          IF v_kind = 'model_call' THEN
            v_model := true;
          END IF;
          v_outcome := 'inserted';
        ELSIF r.state IN ('open', 'closed') THEN
          v_opened := v_opened || jsonb_build_object(v_key, r.reopened);
          v_outcome := 'repeat';
        ELSE
          -- abandoned: open the row again (R-07-17)
          UPDATE entry SET
            state = 'open', reopened = r.reopened + 1, abandoned_reason = NULL,
            kind_version = (e ->> 'version')::integer, time = v_time, actor = e -> 'actor', facts = e -> 'facts',
            body_hash = CASE WHEN v_has_body THEN v_body ->> 'hash' END,
            body_size = CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint END,
            body_media_type = CASE WHEN v_has_body THEN v_body ->> 'media_type' END,
            body_inline = v_inline,
            excerpt = CASE WHEN v_has_body THEN v_body ->> 'excerpt' END,
            not_kept = CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE false END,
            uses = e -> 'uses', trust = e ->> 'trust', data_class = NULL,
            level = e ->> 'level', level_note = e ->> 'level_note', terms = e ->> 'terms',
            filled_in = (e ->> 'filled_in')::boolean,
            after_point = CASE WHEN coalesce(jsonb_typeof(e -> 'after_point'), 'null') = 'null' THEN r.after_point ELSE e ->> 'after_point' END,
            cause = CASE WHEN coalesce(jsonb_typeof(e -> 'cause'), 'null') = 'null' THEN r.cause ELSE e -> 'cause' END
          WHERE id = r.id;
          IF v_blob_body THEN
            PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', r.id::text);
          END IF;
          v_opened := v_opened || jsonb_build_object(v_key, r.reopened + 1);
          v_outcome := 'reopened';
        END IF;
      ELSE
        -- b. and c.: c is e.reopened, or this batch's count for the key, or none
        v_c := CASE WHEN jsonb_typeof(e -> 'reopened') = 'number' THEN (e ->> 'reopened')::integer
                    ELSE (v_opened ->> v_key)::integer END;
        IF v_op = 'close' THEN
          IF r.state = 'open' AND v_c IS NOT DISTINCT FROM r.reopened THEN
            v_e_trust := e ->> 'trust';
            v_e_terms := e ->> 'terms';
            UPDATE entry SET
              state = 'closed',
              facts = r.facts || (e -> 'facts'),
              body_hash = CASE WHEN v_has_body THEN v_body ->> 'hash' ELSE body_hash END,
              body_size = CASE WHEN v_has_body THEN (v_body ->> 'size')::bigint ELSE body_size END,
              body_media_type = CASE WHEN v_has_body THEN v_body ->> 'media_type' ELSE body_media_type END,
              body_inline = CASE WHEN v_has_body THEN v_inline ELSE body_inline END,
              excerpt = CASE WHEN v_has_body THEN v_body ->> 'excerpt' ELSE excerpt END,
              not_kept = CASE WHEN v_has_body THEN (v_body ->> 'not_kept')::boolean ELSE not_kept END,
              trust = CASE WHEN v_e_trust = 'outside' THEN 'outside' ELSE trust END,
              terms = coalesce(v_e_terms, terms)
            WHERE id = r.id;
            IF v_blob_body THEN
              PERFORM use_blob(v_tenant, v_body ->> 'hash', 'entry', r.id::text);
            END IF;
            v_outcome := 'closed';
            IF v_kind IN ('output_submitted','output_refused','fault') THEN
              PERFORM mission_control.record_output_outcome(r.id);
            END IF;
          ELSIF r.state = 'closed' AND v_c IS NOT DISTINCT FROM r.reopened AND v_c IS NOT NULL THEN
            v_outcome := 'repeat';
            v_differs := v_has_body
              AND ((v_body ->> 'hash') IS DISTINCT FROM r.body_hash
                   OR (v_body ->> 'not_kept')::boolean IS DISTINCT FROM r.not_kept);
          ELSE
            v_outcome := 'stale';
          END IF;
        ELSE
          IF r.state = 'open' AND v_c IS NOT NULL AND v_c = r.reopened THEN
            UPDATE entry SET state = 'abandoned', abandoned_reason = e ->> 'reason' WHERE id = r.id;
            v_outcome := 'abandoned';
          ELSE
            v_outcome := 'stale';
          END IF;
        END IF;
      END IF;
      IF v_outcome IN ('inserted','reopened','closed','abandoned') THEN
        v_entry := CASE WHEN v_outcome='inserted' THEN v_id ELSE r.id END;
        v_change := record_descriptor(v_entry);
        IF v_outcome IN ('inserted','reopened') THEN
          v_change := v_change || jsonb_build_object('opened_filled',e->'filled_in');
        END IF;
        v_changes := v_changes || jsonb_build_array(v_change);
      END IF;
      IF NOT v_key = ANY (v_keys) THEN
        v_keys := v_keys || v_key;
        v_key_hashes := v_key_hashes || v_k;
      END IF;
    END IF;
    v_ops := v_ops || jsonb_build_array(jsonb_build_object(
      'index', i, 'key', v_key, 'outcome', v_outcome, 'differs', v_differs));
  END LOOP;

  -- 7. The alive mark, and the first model call (05; R-07-22). UNIT_UNKNOWN rises from it.
  PERFORM mark_alive(p_run_id, p_unit_address, p_attempt, v_model AND NOT v_had_model);

  -- Reserve the entire batch at commit. A retry or stale operation staged no change.
  IF jsonb_array_length(v_changes)>0 THEN
    v_first:=take_positions(p_run_id,jsonb_array_length(v_changes));
    INSERT INTO record_change(tenant_id,run_id,position,entry_id,address,descriptor,opened_filled,withdrawn_kinds)
      SELECT v_tenant,p_run_id,v_first+ordinal-1,(item->>'entry_id')::uuid,v_log,
             item-'opened_filled',(item->>'opened_filled')::boolean,
             -- Only a later batch can withdraw a fact already visible to a subscriber.
             CASE WHEN item ?| ARRAY['class','terms'] AND item->>'kind'<>'reasoning' THEN
               (SELECT array_agg(DISTINCT CASE WHEN old.descriptor->>'state'='open'
                                              THEN 'entry.opened' ELSE 'entry.closed' END)
                FROM record_change old WHERE old.entry_id=(item->>'entry_id')::uuid
                  AND old.tenant_id=v_tenant AND old.run_id=p_run_id
                  AND NOT old.descriptor ?| ARRAY['class','terms']) END
      FROM jsonb_array_elements(v_changes) WITH ORDINALITY changes(item,ordinal);
    UPDATE entry target SET position=opens.position
      FROM (SELECT entry_id,min(position) AS position FROM record_change
            WHERE run_id=p_run_id AND position>=v_first GROUP BY entry_id) opens
      WHERE target.id=opens.entry_id AND target.position IS NULL;
    PERFORM settle_model_usage(p_run_id,v_first,jsonb_array_length(v_changes));
  END IF;
  -- 8. The rows the batch names, in the order first named.
  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'key', x.key, 'seq', x.seq, 'position', x.position, 'state', x.state, 'reopened', x.reopened)
           ORDER BY o.n), '[]')
  INTO v_rows
  FROM unnest(v_key_hashes) WITH ORDINALITY AS o(key_hash, n)
  JOIN entry x ON x.run_id = p_run_id AND x.key_hash = o.key_hash;

  INSERT INTO entry_batch (tenant_id, run_id, address, batch_id, batch_hash, reply, created_at)
  VALUES (v_tenant,p_run_id,v_log,p_batch_id,v_hash,jsonb_build_object(
    'batch_id',p_batch_id,'ops',v_ops,'entries',v_rows,'abandoned',v_abandoned),now())
  RETURNING reply INTO v_reply;

  -- 10.
  RETURN v_reply;
END
$$;
