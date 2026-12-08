INSERT INTO mission_control.stage_request (
    tenant_id, request_ref, run_id, address, attempt, reviewer, version, question, choices
) VALUES (%s, %s, %s, 'work', 1, %s, 1, 'Which audience?', '["staff","students"]');
