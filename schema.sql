PRAGMA foreign_keys = ON;

CREATE TABLE organizations (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
    role TEXT NOT NULL CHECK (role IN ('TAKER', 'MAKER', 'BOTH')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
) STRICT;

CREATE TABLE intents (
    id INTEGER PRIMARY KEY,
    taker_org_id INTEGER NOT NULL REFERENCES organizations(id),
    etf_code TEXT NOT NULL CHECK (etf_code GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    limit_mills INTEGER NOT NULL CHECK (limit_mills > 0),
    allow_partial INTEGER NOT NULL DEFAULT 0 CHECK (allow_partial IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'PUBLISHED' CHECK (status IN
        ('DRAFT', 'PUBLISHED', 'MATCHING', 'FILLED', 'WITHDRAWN', 'EXPIRED')),
    created_ms INTEGER NOT NULL,
    expires_ms INTEGER NOT NULL CHECK (expires_ms > created_ms),
    filled_quantity INTEGER NOT NULL DEFAULT 0 CHECK (filled_quantity >= 0),
    reserved_quantity INTEGER NOT NULL DEFAULT 0 CHECK (reserved_quantity >= 0),
    CHECK (reserved_quantity <= quantity - filled_quantity)
) STRICT;

CREATE TABLE quotes (
    id INTEGER PRIMARY KEY,
    intent_id INTEGER NOT NULL REFERENCES intents(id),
    maker_org_id INTEGER NOT NULL REFERENCES organizations(id),
    price_mills INTEGER NOT NULL CHECK (price_mills > 0),
    allow_partial INTEGER NOT NULL DEFAULT 1 CHECK (allow_partial IN (0, 1)),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'WITHDRAWN', 'EXPIRED', 'EXHAUSTED')),
    submitted_ms INTEGER NOT NULL,
    expires_ms INTEGER NOT NULL CHECK (expires_ms > submitted_ms)
) STRICT;

CREATE INDEX intents_by_organization ON intents(taker_org_id);
CREATE INDEX quotes_by_intent ON quotes(intent_id, status, price_mills, submitted_ms);
CREATE INDEX quotes_by_maker ON quotes(maker_org_id);
