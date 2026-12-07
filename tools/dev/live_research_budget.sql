-- read_seal
SELECT document FROM seal;

-- prior_attempts
SELECT stage,tool,maximum,settled,usage FROM attempts ORDER BY id;

-- create_seal
CREATE TABLE seal(document TEXT NOT NULL);

-- store_seal
INSERT INTO seal VALUES (?);

-- create_attempts
CREATE TABLE attempts(id INTEGER PRIMARY KEY, stage TEXT NOT NULL,
    tool TEXT NOT NULL, maximum INTEGER NOT NULL, settled INTEGER, usage TEXT);

-- copy_attempt
INSERT INTO attempts(stage,tool,maximum,settled,usage) VALUES(?,?,?,?,?);

-- create_requests
CREATE TABLE vendor_requests(attempt INTEGER PRIMARY KEY,
    arguments TEXT NOT NULL,
    result_hash TEXT, is_error INTEGER, FOREIGN KEY (attempt) REFERENCES attempts(id));

-- create_evidence
CREATE TABLE vendor_evidence(attempt INTEGER NOT NULL, url TEXT NOT NULL,
    PRIMARY KEY (attempt,url), FOREIGN KEY (attempt) REFERENCES attempts(id));

-- reserve_transaction
BEGIN IMMEDIATE;

-- model_count
SELECT count(*) FROM attempts WHERE tool=? AND stage IN (?,?);

-- tool_count
SELECT count(*) FROM attempts WHERE tool=?;

-- spent_or_reserved
SELECT coalesce(sum(coalesce(settled,maximum)),0) FROM attempts;

-- add_attempt
INSERT INTO attempts(stage,tool,maximum) VALUES (?,?,?);

-- record_dispatch
INSERT INTO vendor_requests(attempt,arguments) VALUES(?,?);

-- finish_dispatch
UPDATE vendor_requests SET result_hash=?, is_error=? WHERE attempt=?;

-- record_url
INSERT OR IGNORE INTO vendor_evidence VALUES(?,?);

-- observed_urls
SELECT e.url FROM vendor_evidence e JOIN attempts a ON a.id=e.attempt WHERE a.stage=? AND a.tool=?;

-- settle_model
UPDATE attempts SET settled=?, usage=? WHERE id=? AND settled IS NULL;
