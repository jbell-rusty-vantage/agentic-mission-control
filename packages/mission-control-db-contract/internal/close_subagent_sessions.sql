-- A stopped or settled stage ends all live child lifetimes in the same transaction.
CREATE FUNCTION mission_control.close_subagent_sessions(p_run_id uuid,p_parent text,p_attempt integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE ended record; pos bigint;
BEGIN
  FOR ended IN UPDATE mission_control.subagent_session SET state='closed'
    WHERE tenant_id=mission_control.current_tenant() AND run_id=p_run_id AND state<>'closed'
      AND (p_parent IS NULL OR (parent,attempt)=(p_parent,p_attempt))
    RETURNING parent,attempt,session,name,exchange LOOP
    pos:=mission_control.command_event(p_run_id,ended.parent,ended.attempt,'subagent.closed',
      jsonb_build_object('name',ended.name,'session',ended.session,'exchange',ended.exchange,'reason','parent_ended'));
    UPDATE mission_control.subagent_exchange SET reply_kind='closed',delivered=pos
      WHERE (run_id,parent,attempt,session,name,number)=(p_run_id,ended.parent,ended.attempt,
        ended.session,ended.name,ended.exchange) AND reply_kind IS NULL;
  END LOOP;
END
$$;
