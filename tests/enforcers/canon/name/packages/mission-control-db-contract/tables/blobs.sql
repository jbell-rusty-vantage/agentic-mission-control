CREATE TABLE blobs (
  hash text NOT NULL,
  state text NOT NULL CHECK (state IN ('present', 'deleted', 'lost'))
);
