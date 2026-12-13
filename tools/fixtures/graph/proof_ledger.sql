-- name: initialize
CREATE TABLE policy (ceiling INTEGER NOT NULL);
CREATE TABLE calls (
    id TEXT PRIMARY KEY, opened TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    model TEXT NOT NULL, reserved INTEGER NOT NULL, request_digest TEXT NOT NULL,
    prompt INTEGER, completion INTEGER, cost INTEGER, closed TEXT
);
-- name: ceiling
INSERT INTO policy VALUES (?);
-- name: remaining
SELECT ceiling - (SELECT coalesce(sum(coalesce(cost,reserved)),0) FROM calls) FROM policy;
-- name: reserve
INSERT INTO calls(id,model,reserved,request_digest) VALUES (?,?,?,?);
-- name: model
SELECT model FROM calls WHERE id=? AND cost IS NULL;
-- name: settle
UPDATE calls SET prompt=?,completion=?,cost=?,closed=CURRENT_TIMESTAMP WHERE id=?;
-- name: limit
SELECT ceiling FROM policy;
-- name: usage
SELECT model,count(*) AS requests,count(cost) AS settled,
  coalesce(sum(prompt),0) AS prompt,coalesce(sum(completion),0) AS completion,
  coalesce(sum(cost),0) AS cost,
  sum(CASE WHEN cost IS NULL THEN reserved ELSE 0 END) AS pending
FROM calls GROUP BY model ORDER BY model;
-- name: watermark
SELECT coalesce(max(rowid),0) FROM calls;
-- name: interval
SELECT model,prompt,completion,cost,reserved,rowid,request_digest FROM calls WHERE rowid > ? AND rowid <= ? ORDER BY rowid;
