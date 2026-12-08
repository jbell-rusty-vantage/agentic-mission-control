-- 15 §8. Native, same-unit provider restore. Cross-run starts need an authorized derived-run seed.
CREATE FUNCTION mission_control.restore_fork_point(
  p_run_id uuid, p_unit_address text, p_attempt integer, p_source_session integer,
  p_source_thread text, p_namespace text, p_checkpoint text,
  p_destination_session integer, p_destination_thread text, p_target_run uuid, p_target_attempt integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
DECLARE
  tenant_ uuid := mission_control.current_tenant();
  selection_ jsonb := jsonb_build_array(p_run_id,p_unit_address,p_attempt,p_source_session,
    p_source_thread,p_namespace,p_checkpoint,p_destination_session) || CASE WHEN p_target_run=p_run_id AND p_target_attempt=p_attempt THEN '[]'::jsonb ELSE jsonb_build_array(p_target_run,p_target_attempt) END;
  old_ mission_control.provider_point_copy%ROWTYPE;
  checkpoints_ jsonb;
  frontier_ jsonb;
  rows_ jsonb := '[]'::jsonb;
  row_ mission_control.provider_checkpoint%ROWTYPE;
  w_ mission_control.provider_checkpoint_write%ROWTYPE;
  receipt_ jsonb;
BEGIN
  IF p_source_thread IS NULL OR p_destination_thread IS NULL OR p_source_thread=p_destination_thread
    OR length(p_destination_thread) NOT BETWEEN 1 AND 64 OR p_destination_session IS NULL OR p_destination_session < 1
    OR p_namespace IS NULL OR p_checkpoint IS NULL THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_unavailable';
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(tenant_::text||':'||p_destination_thread,0));
  SELECT * INTO old_ FROM mission_control.provider_point_copy
    WHERE tenant_id=tenant_ AND destination_thread=p_destination_thread;
  IF FOUND THEN
    IF old_.selection<>selection_ THEN
      RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_copy_conflict';
    END IF;
    RETURN old_.receipt;
  END IF;
  -- A saver holds a shared lock on this driver when appending a checkpoint or task result.
  PERFORM 1 FROM mission_control.provider_session WHERE tenant_id=tenant_ AND thread_id=p_source_thread FOR UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM mission_control.provider_session
      WHERE tenant_id=tenant_ AND thread_id=p_destination_thread) THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_copy_invalid_thread';
  END IF;
  SELECT coalesce(metadata->'parents','{}') || jsonb_build_object(p_namespace,p_checkpoint) INTO frontier_
  FROM mission_control.provider_checkpoint
  WHERE tenant_id=tenant_ AND run_id=p_run_id AND unit_address=p_unit_address AND attempt=p_attempt
    AND session=p_source_session AND thread_id=p_source_thread AND checkpoint_ns=p_namespace AND checkpoint_id=p_checkpoint;
  IF frontier_ IS NULL OR NOT frontier_ ? '' THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_enclosing_checkpoint_missing';
  END IF;
  WITH RECURSIVE reachable(ns,id) AS (
    SELECT * FROM jsonb_each_text(frontier_)
    UNION
    SELECT link.ns,link.id FROM reachable r JOIN mission_control.provider_checkpoint c
      ON c.tenant_id=tenant_ AND c.thread_id=p_source_thread AND c.checkpoint_ns=r.ns AND c.checkpoint_id=r.id
      CROSS JOIN LATERAL (
        SELECT c.checkpoint_ns,c.parent_checkpoint_id WHERE c.parent_checkpoint_id IS NOT NULL
        UNION SELECT * FROM jsonb_each_text(c.metadata->'parents')
      ) link(ns,id)
  )
  SELECT jsonb_agg(jsonb_build_array(ns,id) ORDER BY ns,id) INTO checkpoints_ FROM reachable;
  FOR row_ IN SELECT c.* FROM jsonb_array_elements(checkpoints_) k
    JOIN mission_control.provider_checkpoint c ON c.tenant_id=tenant_ AND c.thread_id=p_source_thread
      AND c.checkpoint_ns=k->>0 AND c.checkpoint_id=k->>1 ORDER BY c.checkpoint_ns,c.checkpoint_id
  LOOP
    IF (row_.run_id,row_.unit_address,row_.attempt,row_.session)
      IS DISTINCT FROM (p_run_id,p_unit_address,p_attempt,p_source_session) THEN
      RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_ancestry_owner_mismatch';
    END IF;
    rows_ := rows_ || jsonb_build_array(jsonb_build_array(row_.checkpoint_ns,row_.checkpoint_id,
      row_.parent_checkpoint_id,row_.metadata,row_.body_type,coalesce(row_.body_hash,'sha256:'||encode(sha256(row_.body),'hex'))));
    INSERT INTO mission_control.provider_checkpoint(tenant_id,thread_id,checkpoint_ns,checkpoint_id,
      parent_checkpoint_id,run_id,unit_address,attempt,session,body,body_hash,body_type,metadata)
      VALUES(tenant_,p_destination_thread,row_.checkpoint_ns,row_.checkpoint_id,row_.parent_checkpoint_id,
        p_target_run,p_unit_address,p_target_attempt,p_destination_session,row_.body,row_.body_hash,row_.body_type,row_.metadata);
    IF row_.body_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(tenant_,row_.body_hash,'provider_checkpoint',
        concat_ws('/',p_destination_thread,row_.checkpoint_ns,row_.checkpoint_id));
    END IF;
  END LOOP;
  IF jsonb_array_length(rows_)<>jsonb_array_length(checkpoints_) THEN
    RAISE EXCEPTION USING ERRCODE='MCF04', MESSAGE='point_ancestry_incomplete';
  END IF;
  -- Task writes belong to the step AFTER their checkpoint. The selected checkpoint and its
  -- enclosing unfinished frames must resume before those old tasks have produced their output.
  FOR w_ IN SELECT w.* FROM jsonb_array_elements(checkpoints_) k
    JOIN mission_control.provider_checkpoint_write w ON w.tenant_id=tenant_ AND w.thread_id=p_source_thread
      AND w.checkpoint_ns=k->>0 AND w.checkpoint_id=k->>1
    WHERE frontier_->>w.checkpoint_ns IS DISTINCT FROM w.checkpoint_id
    ORDER BY w.checkpoint_ns,w.checkpoint_id,w.task_path,w.task_id,w.idx
  LOOP
    rows_ := rows_ || jsonb_build_array(jsonb_build_array(w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.task_path,
      w_.idx,w_.channel,w_.value_type,coalesce(w_.value_hash,'sha256:'||encode(sha256(w_.value),'hex'))));
    INSERT INTO mission_control.provider_checkpoint_write(tenant_id,thread_id,checkpoint_ns,checkpoint_id,
      task_id,task_path,idx,channel,value,value_hash,value_type) VALUES
      (tenant_,p_destination_thread,w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.task_path,w_.idx,
       w_.channel,w_.value,w_.value_hash,w_.value_type);
    IF w_.value_hash IS NOT NULL THEN
      PERFORM mission_control.use_blob(tenant_,w_.value_hash,'provider_checkpoint_write',
        concat_ws('/',p_destination_thread,w_.checkpoint_ns,w_.checkpoint_id,w_.task_id,w_.idx));
    END IF;
  END LOOP;
  receipt_ := jsonb_build_object('thread_id',p_destination_thread,'checkpoint_ns',p_namespace,
    'checkpoint_id',p_checkpoint,'frontier',frontier_,'checkpoints',checkpoints_,'source_set_hash',
    'sha256:'||encode(sha256(convert_to(rows_::text,'UTF8')),'hex'));
  INSERT INTO mission_control.provider_point_copy VALUES (tenant_,p_destination_thread,selection_,receipt_);
  RETURN receipt_;
END
$$;
