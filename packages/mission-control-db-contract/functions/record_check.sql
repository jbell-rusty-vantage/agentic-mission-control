-- 03-manifest-and-compiler, section 8, Function `record_check(...) -> uuid`: writes one draft check's result, and
-- its lock when it passed, in one transaction, records through 07's use_blob each blob the row names, and returns
-- the row's id. Idempotent on (tenant_id, manifest_hash, result_hash). Login: mc_api.
-- reading: 03 names no refusal code or SQLSTATE for its guards; CHECK_RESULT_INVALID (MC301), with the guard's
-- number in the detail, is this file's.
CREATE FUNCTION mission_control.record_check(p_tenant_id uuid, p_workflow_id uuid, p_manifest_hash text,
  p_result_hash text, p_release text, p_catalog_generation text, p_provider_table_version text, p_outcome text,
  p_refusals jsonb, p_open_items jsonb, p_warnings jsonb, p_forecast_hash text, p_lock_hash text,
  p_lock_entries jsonb, p_subject_id uuid, p_actor_chain jsonb, p_authority jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  c_hash constant text := '^sha256:[0-9a-f]{64}$';
  v_id uuid;
  v_refusal jsonb;
BEGIN
  -- guard 1: the hash pattern
  IF p_manifest_hash IS NULL OR p_manifest_hash !~ c_hash
     OR p_result_hash IS NULL OR p_result_hash !~ c_hash
     OR (p_forecast_hash IS NOT NULL AND p_forecast_hash !~ c_hash)
     OR (p_lock_hash IS NOT NULL AND p_lock_hash !~ c_hash) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 1, 'manifest_hash', p_manifest_hash, 'result_hash', p_result_hash,
        'forecast_hash', p_forecast_hash, 'lock_hash', p_lock_hash)::text;
  END IF;
  -- guard 2: ids not null; the world read's three values not null and not empty
  IF p_tenant_id IS NULL OR p_workflow_id IS NULL OR p_subject_id IS NULL
     OR p_release IS NULL OR p_release = ''
     OR p_catalog_generation IS NULL OR p_catalog_generation = ''
     OR p_provider_table_version IS NULL OR p_provider_table_version = '' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 2)::text;
  END IF;
  -- guard 3: the actor chain is an array of one or more; the authority is given
  IF p_actor_chain IS NULL OR jsonb_typeof(p_actor_chain) <> 'array' OR jsonb_array_length(p_actor_chain) < 1
     OR p_authority IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 3)::text;
  END IF;
  -- guard 4: the three lists are arrays
  IF p_refusals IS NULL OR jsonb_typeof(p_refusals) <> 'array'
     OR p_open_items IS NULL OR jsonb_typeof(p_open_items) <> 'array'
     OR p_warnings IS NULL OR jsonb_typeof(p_warnings) <> 'array' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 4)::text;
  END IF;
  -- guard 5: the outcome is one of three and agrees with the lists (constraints 2 to 4 of check_result)
  IF p_outcome IS NULL OR p_outcome NOT IN ('passed', 'refused', 'open')
     OR (p_outcome = 'passed' AND (jsonb_array_length(p_refusals) > 0 OR jsonb_array_length(p_open_items) > 0))
     OR (p_outcome = 'refused' AND jsonb_array_length(p_refusals) < 1)
     OR (p_outcome = 'open' AND (jsonb_array_length(p_refusals) > 0 OR jsonb_array_length(p_open_items) < 1)) THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 5, 'outcome', p_outcome)::text;
  END IF;
  -- guard 6: the lock's hash and entries both null or both given, given exactly when passed
  IF (p_lock_hash IS NULL) <> (p_lock_entries IS NULL)
     OR (p_lock_hash IS NOT NULL) <> (p_outcome = 'passed') THEN
    RAISE EXCEPTION USING ERRCODE = 'MC301', MESSAGE = 'CHECK_RESULT_INVALID',
      DETAIL = json_build_object('guard', 6, 'outcome', p_outcome, 'lock_hash', p_lock_hash)::text;
  END IF;

  -- write 1: the lock first, since check_result.lock_hash refers to it
  IF p_outcome = 'passed' THEN
    PERFORM mission_control.record_lock(p_tenant_id, p_lock_hash, p_lock_entries, 'draft_check', p_subject_id);
  END IF;

  -- write 2: one check_result row, or nothing on a conflict of the idempotency key
  INSERT INTO mission_control.check_result (id, tenant_id, workflow_id, manifest_hash, result_hash, release,
    catalog_generation, provider_table_version, outcome, refusals, open_items, warnings, forecast_hash, lock_hash,
    subject_id, actor_chain, authority)
  VALUES (gen_random_uuid(), p_tenant_id, p_workflow_id, p_manifest_hash, p_result_hash, p_release,
    p_catalog_generation, p_provider_table_version, p_outcome, p_refusals, p_open_items, p_warnings,
    p_forecast_hash, p_lock_hash, p_subject_id, p_actor_chain, p_authority)
  ON CONFLICT (tenant_id, manifest_hash, result_hash) DO NOTHING
  RETURNING id INTO v_id;

  -- write 3: the row's id, inserted or found; then the use of each blob it names
  IF v_id IS NULL THEN
    SELECT id INTO v_id FROM mission_control.check_result
    WHERE tenant_id = p_tenant_id AND manifest_hash = p_manifest_hash AND result_hash = p_result_hash;
  END IF;
  IF p_forecast_hash IS NOT NULL THEN
    PERFORM mission_control.use_blob(p_tenant_id, p_forecast_hash, 'check_result', v_id::text);
  END IF;
  -- reading: every stored refusal carries detail_ref (03 section 5.9); a missing one reaches use_blob as null
  -- and fails there with 07's BLOB_MISSING
  FOR v_refusal IN SELECT value FROM jsonb_array_elements(p_refusals) LOOP
    PERFORM mission_control.use_blob(p_tenant_id, v_refusal ->> 'detail_ref', 'check_result', v_id::text);
  END LOOP;

  -- write 4
  RETURN v_id;
END
$$;
