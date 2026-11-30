-- 05-engine, section 8, Function `read_capacity() -> jsonb`: installation-scoped. The free slots of every
-- work process, by queue class, over the rows less than 180 seconds old; every class of the six present.
CREATE FUNCTION mission_control.read_capacity() RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN (
    SELECT jsonb_object_agg(c.queue_class, COALESCE(w.free, 0) ORDER BY c.queue_class)
      FROM unnest(ARRAY['scheduler', 'agent', 'sandbox', 'compute', 'effect', 'maintenance']) AS c(queue_class)
      LEFT JOIN (SELECT queue_class, sum(free) AS free FROM mission_control.work_capacity
                  WHERE alive_at > now() - interval '180 seconds'
                  GROUP BY queue_class) AS w
             ON w.queue_class = c.queue_class
  );
END
$$;
