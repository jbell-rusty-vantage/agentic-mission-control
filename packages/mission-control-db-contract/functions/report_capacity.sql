-- 05-engine, section 8, Function `report_capacity(p_process text, p_queue_class text, p_slots integer,
-- p_free integer) -> void`: installation-scoped. Inserts or updates the work process's row for the queue
-- class, then deletes every row more than one day old. The table's CHECKs are its guard.
CREATE FUNCTION mission_control.report_capacity(p_process text, p_queue_class text, p_slots integer,
                                                p_free integer) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  INSERT INTO mission_control.work_capacity (process, queue_class, slots, free, alive_at)
  VALUES (p_process, p_queue_class, p_slots, p_free, now())
  ON CONFLICT (process, queue_class) DO UPDATE
    SET slots = EXCLUDED.slots, free = EXCLUDED.free, alive_at = EXCLUDED.alive_at;
  DELETE FROM mission_control.work_capacity WHERE alive_at < now() - interval '1 day';
END
$$;
