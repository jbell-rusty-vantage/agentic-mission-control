-- Apply the displayed, eligible task decisions and assign their one re-admission wake.
CREATE FUNCTION mission_control.release_budget_waiters(p_run uuid,p_actor uuid,p_request text,p_selected jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE h mission_control.budget_waiter%ROWTYPE; pos bigint; answer uuid;
BEGIN
  FOR h IN SELECT w.* FROM mission_control.budget_waiter w JOIN jsonb_array_elements(p_selected) q
    ON q->>'task'=w.task::text WHERE w.run_id=p_run AND w.state='parked' ORDER BY w.task FOR UPDATE OF w LOOP
    answer:=gen_random_uuid();
    pos:=mission_control.command_event(p_run,h.address,h.attempt,'budget.released',
      jsonb_build_object('task',h.task,'origin',h.origin,'generation',h.generation,'request',p_request,'actor',p_actor,'answer_ref',answer));
    UPDATE mission_control.stage_request SET answer_ref=answer,choice='raise_budget',answered_by=p_actor,position=pos
      WHERE request_ref=h.task AND answer_ref IS NULL;
    UPDATE mission_control.budget_waiter SET state='released',wake=pos,signed_request=p_request WHERE task=h.task;
  END LOOP;
END $$;
