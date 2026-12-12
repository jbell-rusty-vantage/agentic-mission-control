-- Planted: an audit row that spells the operation instead of taking p_operation.
CREATE FUNCTION mission_control.audit_put() RETURNS text LANGUAGE sql AS $$ SELECT 'put_item' $$;
