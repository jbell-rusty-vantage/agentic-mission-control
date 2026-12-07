-- 08-agent-configuration, section 8, Function `catalog_version_key`.
CREATE FUNCTION mission_control.catalog_version_key(p_version text) RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  IF p_version IS NULL OR char_length(p_version) > 64 OR p_version !~ '^(0|[1-9][0-9]*|[0-9]+[a-z][0-9a-z]*)(\.(0|[1-9][0-9]*|[0-9a-z]*[a-z][0-9a-z]*))*$' THEN
    RAISE EXCEPTION USING ERRCODE = 'MC899', MESSAGE = 'version_key', DETAIL = '{"reason":"version_key"}';
  END IF;
  RETURN (SELECT string_agg(CASE WHEN part ~ '^[0-9]+$' THEN '0' || lpad(length(part)::text, 3, '0') || part
                                 ELSE '1' || part END, '.' ORDER BY n)
          FROM unnest(string_to_array(p_version, '.')) WITH ORDINALITY AS parts(part, n));
END
$$;
