CREATE TABLE local_handshake_tickets (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX idx_local_handshake_expiry ON local_handshake_tickets(expires_at);

CREATE TABLE local_browser_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX idx_local_browser_sessions_expiry ON local_browser_sessions(expires_at);
