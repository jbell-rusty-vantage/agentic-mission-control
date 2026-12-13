CREATE TABLE IF NOT EXISTS steps (
    scope TEXT, session TEXT, goal TEXT, step TEXT, method TEXT,
    started TEXT DEFAULT CURRENT_TIMESTAMP, receipt TEXT,
    PRIMARY KEY(scope, session, step)
);
