-- Recheck each selection from the submitting unit up to the original run.
CREATE FUNCTION mission_control.selected_effect_line(p_run uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE r_ uuid:=p_run; link_ record;
BEGIN
 IF EXISTS(SELECT FROM fork_group WHERE tenant_id=current_tenant() AND source_run=p_run) THEN RETURN false; END IF;
 LOOP
  SELECT g.source_run,g.selected INTO link_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id
    WHERE l.tenant_id=current_tenant() AND l.run_id=r_;
  IF NOT FOUND THEN RETURN true; END IF;
  IF r_ IS DISTINCT FROM link_.selected THEN RETURN false; END IF;
  r_:=link_.source_run;
 END LOOP;
END $$;
