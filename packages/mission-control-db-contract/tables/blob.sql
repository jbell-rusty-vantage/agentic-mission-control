-- 07-record, section 8, Table `blob`: one row for each blob of a tenant: its hash, size, media type, data class, outside mark and state (FV-D110 RT-55; rulings SM-D5, CJ-D2).
CREATE TABLE mission_control.blob (
  tenant_id uuid NOT NULL,
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  size bigint NOT NULL CHECK (size >= 0),
  media_type text NOT NULL CHECK (char_length(media_type) BETWEEN 1 AND 255 AND media_type = lower(media_type)),
  data_class text,
  outside boolean NOT NULL,
  state text NOT NULL CHECK (state IN ('present', 'expired', 'deleted', 'lost')),
  created_at timestamptz NOT NULL,
  state_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, hash)
);
