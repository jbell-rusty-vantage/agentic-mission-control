-- Allocate a position under the caller's run lock. Preserve earlier events in this transaction.
CREATE FUNCTION mission_control.command_event(p_run_id uuid,p_address text,p_attempt integer,p_type text,p_ids jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE pos bigint; owner_scope text;
BEGIN
  SELECT scope INTO owner_scope FROM mission_control.unit WHERE run_id=p_run_id AND address=p_address;
  PERFORM mission_control.append_event(p_run_id,coalesce(owner_scope,''),p_type,p_address,p_attempt,p_ids);
  pos:=mission_control.take_positions(p_run_id,1);
  UPDATE mission_control.run_journal SET position=pos WHERE run_id=p_run_id AND tx=txid_current() AND position IS NULL;
  UPDATE mission_control.run_head SET position=pos WHERE run_id=p_run_id AND scope=coalesce(owner_scope,'');
  RETURN pos;
END
$$;
