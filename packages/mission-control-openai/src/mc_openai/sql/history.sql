SELECT goal, step, method, started, receipt FROM steps
WHERE scope = ? AND session = ? ORDER BY rowid;
