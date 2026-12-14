-- Reuse an opaque reference at the same visible boundary. Hidden writes never rotate it.
CREATE FUNCTION mission_control.subscription_cursor(p_run uuid,p_reader uuid,p_audience bytea,p_visible bigint,p_position bigint)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE mark uuid;
BEGIN
  SELECT id INTO mark FROM subscription_mark WHERE tenant_id=current_tenant()
    AND run_id=p_run AND reader=p_reader AND audience=p_audience AND visible=p_visible
    AND position=p_position AND expires_at>clock_timestamp();
  IF FOUND THEN RETURN mark; END IF;
  INSERT INTO subscription_mark AS m(tenant_id,run_id,reader,audience,visible,position)
    VALUES(current_tenant(),p_run,p_reader,p_audience,p_visible,p_position)
    ON CONFLICT(tenant_id,run_id,reader,audience,visible) DO UPDATE SET
      id=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.id ELSE m.id END,
      issued_at=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.issued_at ELSE m.issued_at END,
      expires_at=CASE WHEN m.expires_at<=clock_timestamp() THEN EXCLUDED.expires_at ELSE m.expires_at END
    WHERE m.position=EXCLUDED.position
    RETURNING id INTO mark;
  RETURN mark;
END $$;
