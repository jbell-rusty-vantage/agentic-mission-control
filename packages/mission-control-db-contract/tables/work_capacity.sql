-- 05-engine, section 8, Table `work_capacity`: one row for each work process and queue class: its slots, its free slots and when it last said so. An installation table.
CREATE TABLE mission_control.work_capacity (
  process text NOT NULL CHECK (char_length(process) BETWEEN 1 AND 200),
  queue_class text NOT NULL CHECK (queue_class IN ('scheduler', 'agent', 'sandbox', 'compute', 'effect',
                                                   'maintenance')),
  slots integer NOT NULL CHECK (slots >= 0),
  free integer NOT NULL,
  alive_at timestamptz NOT NULL,
  PRIMARY KEY (process, queue_class),
  CHECK (free >= 0 AND free <= slots)
);
