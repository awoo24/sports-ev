-- Enable TimescaleDB
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ============================================================
-- Reference tables
-- ============================================================

CREATE TABLE sports (
    id SERIAL PRIMARY KEY,
    key VARCHAR(50) UNIQUE NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    active BOOLEAN DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE books (
    id SERIAL PRIMARY KEY,
    key VARCHAR(50) UNIQUE NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    is_sharp BOOLEAN DEFAULT false,
    is_tracked BOOLEAN DEFAULT true,
    i_have_account BOOLEAN DEFAULT false,
    voids_palpable_odds BOOLEAN DEFAULT true,
    notes TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE markets (
    id SERIAL PRIMARY KEY,
    key VARCHAR(50) UNIQUE NOT NULL,
    display_name VARCHAR(100),
    is_multi_way BOOLEAN DEFAULT false,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Team name aliases for normalization
CREATE TABLE team_aliases (
    id SERIAL PRIMARY KEY,
    sport_id INT REFERENCES sports(id),
    canonical_name VARCHAR(200) NOT NULL,
    alias VARCHAR(200) NOT NULL,
    UNIQUE(sport_id, alias)
);
CREATE INDEX idx_team_aliases_lookup ON team_aliases(sport_id, alias);

-- ============================================================
-- Events
-- ============================================================

CREATE TABLE events (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    sport_id INT NOT NULL REFERENCES sports(id),
    home_team VARCHAR(200) NOT NULL,
    away_team VARCHAR(200) NOT NULL,
    commence_time TIMESTAMPTZ NOT NULL,
    external_id VARCHAR(200) NOT NULL,
    provider VARCHAR(50) NOT NULL,
    status VARCHAR(20) DEFAULT 'upcoming',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(provider, external_id)
);
CREATE INDEX idx_events_commence ON events(commence_time);
CREATE INDEX idx_events_sport_commence ON events(sport_id, commence_time);
CREATE INDEX idx_events_status ON events(status) WHERE status = 'upcoming';

-- ============================================================
-- Odds snapshots (time-series)
-- ============================================================

CREATE TABLE odds_snapshots (
    event_id UUID NOT NULL,
    book_id INT NOT NULL,
    market_id INT NOT NULL,
    outcome_name VARCHAR(200) NOT NULL,
    outcome_point NUMERIC,
    decimal_odds NUMERIC NOT NULL CHECK (decimal_odds > 1),
    american_odds INT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

SELECT create_hypertable('odds_snapshots', 'updated_at', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX idx_odds_snapshots_event ON odds_snapshots(event_id, market_id, book_id, updated_at DESC);
CREATE INDEX idx_odds_snapshots_recent ON odds_snapshots(updated_at DESC);

-- Retention: keep 90 days of raw odds
SELECT add_retention_policy('odds_snapshots', INTERVAL '90 days');

-- ============================================================
-- Current odds (latest per event+book+market+outcome)
-- ============================================================

CREATE TABLE current_odds (
    event_id UUID NOT NULL,
    book_id INT NOT NULL,
    market_id INT NOT NULL,
    outcome_name VARCHAR(200) NOT NULL,
    outcome_point NUMERIC,
    decimal_odds NUMERIC NOT NULL,
    american_odds INT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE UNIQUE INDEX current_odds_uniq
    ON current_odds (event_id, book_id, market_id, outcome_name, COALESCE(outcome_point, 0));
CREATE INDEX idx_current_odds_event_market ON current_odds(event_id, market_id);
CREATE INDEX idx_current_odds_updated ON current_odds(updated_at DESC);

-- ============================================================
-- Opportunities (Week 2)
-- ============================================================

CREATE TABLE opportunities (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    type VARCHAR(20) NOT NULL CHECK (type IN ('ev', 'arb', 'middle', 'promo')),
    event_id UUID NOT NULL REFERENCES events(id),
    market_id INT NOT NULL REFERENCES markets(id),
    outcome_name VARCHAR(200) NOT NULL,
    outcome_point NUMERIC,
    book_id INT NOT NULL REFERENCES books(id),
    offered_odds_american INT NOT NULL,
    offered_odds_decimal NUMERIC NOT NULL,
    true_prob NUMERIC NOT NULL CHECK (true_prob > 0 AND true_prob < 1),
    implied_prob NUMERIC NOT NULL,
    edge_pct NUMERIC NOT NULL,
    recommended_stake NUMERIC,
    recommended_stake_pct NUMERIC,
    confidence INT NOT NULL CHECK (confidence >= 0 AND confidence <= 100),
    sharp_book_id INT REFERENCES books(id),
    sharp_odds_decimal NUMERIC,
    detected_at TIMESTAMPTZ DEFAULT NOW(),
    alerted_at TIMESTAMPTZ,
    status VARCHAR(20) DEFAULT 'new' CHECK (status IN ('new', 'alerted', 'placed', 'skipped', 'expired'))
);
CREATE INDEX idx_opportunities_detected ON opportunities(detected_at DESC);
CREATE INDEX idx_opportunities_status ON opportunities(status, detected_at DESC);
CREATE INDEX idx_opportunities_event ON opportunities(event_id);

-- ============================================================
-- Bets (Week 2)
-- ============================================================

CREATE TABLE bets (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    opportunity_id UUID REFERENCES opportunities(id),
    event_id UUID NOT NULL REFERENCES events(id),
    book_id INT NOT NULL REFERENCES books(id),
    market_id INT NOT NULL REFERENCES markets(id),
    outcome_name VARCHAR(200) NOT NULL,
    outcome_point NUMERIC,
    stake NUMERIC NOT NULL CHECK (stake > 0),
    odds_american INT NOT NULL,
    odds_decimal NUMERIC NOT NULL,
    potential_win NUMERIC NOT NULL,
    is_simulated BOOLEAN NOT NULL DEFAULT true,
    placed_at TIMESTAMPTZ DEFAULT NOW(),
    closing_odds_american INT,
    closing_odds_decimal NUMERIC,
    clv_pct NUMERIC,
    result VARCHAR(20) CHECK (result IN ('win', 'loss', 'push', 'void')),
    profit NUMERIC,
    settled_at TIMESTAMPTZ,
    notes TEXT
);
CREATE INDEX idx_bets_placed ON bets(placed_at DESC);
CREATE INDEX idx_bets_event ON bets(event_id);
CREATE INDEX idx_bets_pending ON bets(event_id) WHERE result IS NULL;
CREATE INDEX idx_bets_simulated ON bets(is_simulated, placed_at DESC);

-- ============================================================
-- Bankroll tracking
-- ============================================================

CREATE TABLE bankroll_snapshots (
    id BIGSERIAL PRIMARY KEY,
    is_simulated BOOLEAN NOT NULL,
    amount NUMERIC NOT NULL,
    note VARCHAR(200),
    snapshot_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- Seed data
-- ============================================================

INSERT INTO sports (key, display_name) VALUES
    ('basketball_nba', 'NBA'),
    ('americanfootball_nfl', 'NFL'),
    ('baseball_mlb', 'MLB'),
    ('icehockey_nhl', 'NHL'),
    ('soccer_epl', 'EPL'),
    ('soccer_uefa_champs_league', 'UCL'),
    ('tennis_atp', 'ATP'),
    ('tennis_wta', 'WTA'),
    ('americanfootball_ncaaf', 'NCAAF'),
    ('basketball_ncaab', 'NCAAB');

INSERT INTO markets (key, display_name, is_multi_way) VALUES
    ('h2h', 'Moneyline', false),
    ('spreads', 'Point Spread', false),
    ('totals', 'Total Over/Under', false),
    ('h2h_3_way', '3-Way Moneyline', true);

INSERT INTO books (key, display_name, is_sharp, i_have_account, voids_palpable_odds, notes) VALUES
    ('pinnacle', 'Pinnacle', true, false, false, 'Sharp reference book. Not legal in US for placing bets.'),
    ('fanduel', 'FanDuel', false, true, true, 'Legal in NY. Main soft book.'),
    ('draftkings', 'DraftKings', false, true, true, 'Legal in NY. Main soft book.'),
    ('caesars', 'Caesars', false, true, true, 'Legal in NY.'),
    ('betmgm', 'BetMGM', false, true, true, 'Legal in NY.'),
    ('betrivers', 'BetRivers', false, false, true, 'Legal in NY. Sign up.'),
    ('espnbet', 'ESPN BET', false, false, true, 'Legal in NY. Sign up.'),
    ('fanatics', 'Fanatics', false, false, true, 'Legal in NY. Sign up.'),
    ('hardrockbet', 'Hard Rock Bet', false, false, true, 'Soft lines. Sign up.'),
    ('circasports', 'Circa Sports', true, false, false, 'Sharp book. Not legal in NY.'),
    ('bookmaker', 'Bookmaker', true, false, false, 'Offshore sharp ref.');

-- Update trigger for events.updated_at
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

CREATE TRIGGER update_events_updated_at BEFORE UPDATE ON events
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();