-- Only project admitted source revisions known at the split; link original immutable IDs throughout.
CREATE FUNCTION mission_control.link_fork_heads(p_run uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = mission_control, pg_temp AS $$
DECLARE g_ fork_group%ROWTYPE; item_ record; head_ output_revision%ROWTYPE;
BEGIN
 SELECT g.* INTO g_ FROM fork_line l JOIN fork_group g ON g.id=l.group_id WHERE l.run_id=p_run AND l.tenant_id=current_tenant();
 IF NOT FOUND THEN RETURN; END IF;
 UPDATE unit u SET expansion=coalesce(u.expansion,'{}')||jsonb_build_object('fork_variant',v||jsonb_build_object('anchor',l.point_copy->'frontier'->>'','frontier',l.point_copy->'frontier'))
    FROM fork_line l CROSS JOIN LATERAL jsonb_array_elements(g_.plan->'variants') v
    WHERE l.run_id=p_run AND l.name=v->>'name' AND u.run_id=p_run AND u.address=g_.plan#>>'{source,address}'
      AND u.attempt=0 AND u.status='blocked';
 FOR item_ IN SELECT r FROM jsonb_array_elements(g_.plan->'reuse') r JOIN unit u ON u.run_id=p_run AND u.address=r->>'address'
     WHERE u.status IN ('blocked','accepted') AND NOT EXISTS(SELECT FROM jsonb_array_elements(g_.plan->'frontier') f WHERE f->>'address'=u.address)
       AND NOT EXISTS(SELECT FROM accepted_head h WHERE h.run_id=p_run AND h.address=u.address AND h.output=r->>'output') LOOP
   SELECT * INTO STRICT head_ FROM output_revision WHERE revision_id=(item_.r->>'revision_id')::uuid AND run_id=g_.source_run;
   INSERT INTO accepted_head(tenant_id,run_id,address,output,hash,size,media_type,attempt,accepted_at)
     VALUES(g_.tenant_id,p_run,head_.address,head_.output,head_.hash,head_.size,head_.media_type,head_.attempt,now());
   INSERT INTO fact(tenant_id,run_id,address,name,value,attempt,decided_at)
     SELECT g_.tenant_id,p_run,head_.address,key,value,head_.attempt,now() FROM jsonb_each(coalesce(item_.r->'facts','{}'))
     ON CONFLICT DO NOTHING;
   INSERT INTO accepted_head_history VALUES(g_.tenant_id,p_run,head_.address,head_.output,head_.revision_id,txid_current());
   UPDATE unit SET status='accepted',attempt=head_.attempt,release_result='release',wait_reason=NULL,wait_detail=NULL,updated_at=now()
     WHERE run_id=p_run AND address=head_.address;
 END LOOP;
END $$;
