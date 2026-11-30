CREATE TABLE mission_control.blob (
  hash text NOT NULL,
  state text NOT NULL CHECK (state IN ('present', 'deleted', 'lost')),
  data_class text,
  PRIMARY KEY (hash)
);
