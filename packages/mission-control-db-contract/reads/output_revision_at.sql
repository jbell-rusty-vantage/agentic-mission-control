-- 13-transfer-and-outputs, section 8: the chosen revision's immutable source and first accepting decision.
-- parameters: run_id uuid, address text, attempt integer, revision_id uuid
SELECT r.revision_id,r.output,r.revision,r.hash,r.size,r.media_type,r.contract_hash,r.checks,
       e.position AS submission_position,min(j.position)::bigint AS acceptance_position
  FROM mission_control.output_revision r
  JOIN mission_control.entry e ON e.id=r.revision_id
  LEFT JOIN mission_control.accepted_head_history h ON h.revision_id=r.revision_id
  LEFT JOIN mission_control.run_journal j ON j.run_id=h.run_id AND j.tx=h.decision_tx AND (j.kind='decision' OR j.event_type='output.edited')
 WHERE (r.run_id=$1::uuid OR EXISTS(SELECT 1 FROM mission_control.accepted_head_history link WHERE link.run_id=$1::uuid AND link.revision_id=r.revision_id AND link.address=r.address)) AND r.address=$2::text AND r.attempt=$3::integer AND r.revision_id=$4::uuid
 GROUP BY r.revision_id,e.position
