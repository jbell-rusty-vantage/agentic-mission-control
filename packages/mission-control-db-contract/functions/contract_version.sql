-- 01-architecture, section 8, Function `contract_version() -> text`: the version of the contract
-- package the schema was cut at. Its RETURN line is the version line `mc-db-contract cut` writes.
CREATE FUNCTION mission_control.contract_version() RETURNS text
LANGUAGE plpgsql IMMUTABLE SECURITY DEFINER SET search_path = mission_control, pg_temp
AS $$
BEGIN
  RETURN '1.6.52';
END
$$;
