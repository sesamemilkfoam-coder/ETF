CREATE TABLE IF NOT EXISTS trade_matches (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER NOT NULL UNIQUE REFERENCES quotes(id),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    price_mills INTEGER NOT NULL CHECK(price_mills > 0),
    selected_ms INTEGER NOT NULL,
    taker_confirmed_ms INTEGER,
    maker_confirmed_ms INTEGER,
    executed_ms INTEGER,
    execution_ref TEXT UNIQUE
) STRICT;

CREATE TABLE IF NOT EXISTS intent_recipients (
    intent_id INTEGER NOT NULL REFERENCES intents(id),
    maker_org_id INTEGER NOT NULL REFERENCES organizations(id),
    PRIMARY KEY (intent_id, maker_org_id)
) STRICT;

CREATE TABLE IF NOT EXISTS match_cancellations (
    match_id INTEGER PRIMARY KEY REFERENCES trade_matches(id),
    reason TEXT NOT NULL,
    requested_ms INTEGER NOT NULL,
    resolved_ms INTEGER
) STRICT;

CREATE TABLE IF NOT EXISTS etf_instruments (
    id INTEGER PRIMARY KEY,
    exchange TEXT NOT NULL CHECK (exchange IN ('SSE', 'SZSE')),
    code TEXT NOT NULL CHECK (code GLOB '[0-9][0-9][0-9][0-9][0-9][0-9]'),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    currency TEXT NOT NULL DEFAULT 'CNY' CHECK (length(currency) = 3),
    quantity_step INTEGER NOT NULL DEFAULT 1 CHECK (quantity_step > 0),
    price_decimals INTEGER NOT NULL DEFAULT 3 CHECK (price_decimals BETWEEN 0 AND 8),
    UNIQUE (exchange, code)
) STRICT;

CREATE TABLE IF NOT EXISTS reference_prices (
    id INTEGER PRIMARY KEY,
    etf_id INTEGER NOT NULL REFERENCES etf_instruments(id),
    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
    price_type TEXT NOT NULL CHECK (price_type IN ('CLOSE','LAST','IOPV','NAV','TWAP','VWAP','MOC')),
    price_micros INTEGER NOT NULL CHECK (price_micros > 0),
    observed_ms INTEGER NOT NULL CHECK (observed_ms >= 0),
    captured_ms INTEGER NOT NULL CHECK (captured_ms >= observed_ms),
    UNIQUE (etf_id, source, price_type, observed_ms)
) STRICT;

CREATE TABLE IF NOT EXISTS execution_reports (
    id INTEGER PRIMARY KEY,
    match_id INTEGER NOT NULL REFERENCES trade_matches(id),
    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
    external_execution_id TEXT NOT NULL CHECK (length(trim(external_execution_id)) > 0),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    price_mills INTEGER NOT NULL CHECK (price_mills > 0),
    executed_ms INTEGER NOT NULL CHECK (executed_ms >= 0),
    UNIQUE (source, external_execution_id)
) STRICT;

CREATE TABLE IF NOT EXISTS intent_events (
    id INTEGER PRIMARY KEY,
    intent_id INTEGER NOT NULL REFERENCES intents(id),
    actor_org_id INTEGER REFERENCES organizations(id),
    quote_id INTEGER REFERENCES quotes(id),
    match_id INTEGER REFERENCES trade_matches(id),
    event_type TEXT NOT NULL CHECK (length(trim(event_type)) > 0),
    previous_status TEXT,
    next_status TEXT,
    reason TEXT,
    occurred_ms INTEGER NOT NULL CHECK (occurred_ms >= 0)
) STRICT;

CREATE INDEX IF NOT EXISTS reference_prices_by_etf ON reference_prices(etf_id, price_type, observed_ms DESC);
CREATE INDEX IF NOT EXISTS execution_reports_by_match ON execution_reports(match_id);
CREATE INDEX IF NOT EXISTS intent_events_by_intent ON intent_events(intent_id, occurred_ms, id);
