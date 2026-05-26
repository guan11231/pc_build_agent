-- pc-agent SQLite schema.
-- The repository layer sets `PRAGMA foreign_keys = ON` per connection;
-- SQLite does not persist that pragma in the DB file.

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------
-- components
--   One row per known PC part. spec_json stores the discriminated-union
--   ComponentSpec as JSON; aliases_json stores the alias list as JSON.
--   seed_price_twd is the fallback / "as initially seeded" price; live
--   prices live in component_prices.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS components (
    id                   TEXT    PRIMARY KEY,
    type                 TEXT    NOT NULL,
    brand                TEXT    NOT NULL,
    model                TEXT    NOT NULL,
    aliases_json         TEXT    NOT NULL,
    spec_json            TEXT    NOT NULL,
    seed_price_twd       INTEGER,
    price_updated_at     TEXT,
    last_seen_post_id    TEXT,
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_components_type ON components(type);

-- ----------------------------------------------------------------------
-- component_prices
--   One row per (component, source, source_product_name). Designed so a
--   future CoolPC crawler can upsert pricing without touching components.
--   source_product_name carries the vendor-side label (often slightly
--   different from our canonical model string) so a single component
--   can have multiple distinct listings from one vendor.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS component_prices (
    id                   TEXT    PRIMARY KEY,
    component_id         TEXT    NOT NULL,
    source               TEXT    NOT NULL,             -- seed | coolpc | forum | manual | ...
    source_product_name  TEXT    NOT NULL DEFAULT '',  -- empty string for "no specific label"
    price_twd            INTEGER,
    available_status     TEXT    NOT NULL DEFAULT 'unknown',
    source_url           TEXT,
    fetched_at           TEXT    NOT NULL,
    raw_payload_json     TEXT,
    UNIQUE (component_id, source, source_product_name),
    FOREIGN KEY (component_id) REFERENCES components(id)
);

CREATE INDEX IF NOT EXISTS idx_prices_component       ON component_prices(component_id);
CREATE INDEX IF NOT EXISTS idx_prices_source_fetched  ON component_prices(source, fetched_at DESC);

-- ----------------------------------------------------------------------
-- forum_posts
--   Raw posts from a forum (currently only source='ptt'). One row per
--   article; body_text holds the rendered text after stripping push
--   comments (which live in forum_comments) and PTT metalines.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS forum_posts (
    id            TEXT PRIMARY KEY,
    source        TEXT NOT NULL,           -- 'ptt', 'bahamut', ...
    board         TEXT NOT NULL,
    author        TEXT,
    title         TEXT NOT NULL,
    posted_at     TEXT,
    body_text     TEXT NOT NULL,
    url           TEXT NOT NULL,
    crawled_at    TEXT NOT NULL,
    parse_status  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_forum_posts_board  ON forum_posts(board);
CREATE INDEX IF NOT EXISTS idx_forum_posts_status ON forum_posts(parse_status);

-- ----------------------------------------------------------------------
-- forum_comments
--   PTT push / boo / arrow comments under a post.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS forum_comments (
    id            TEXT PRIMARY KEY,
    post_id       TEXT NOT NULL,
    author        TEXT,
    commented_at  TEXT,
    text          TEXT NOT NULL,
    comment_type  TEXT,
    FOREIGN KEY (post_id) REFERENCES forum_posts(id)
);

CREATE INDEX IF NOT EXISTS idx_forum_comments_post ON forum_comments(post_id);

-- ----------------------------------------------------------------------
-- extracted_builds
--   Output of the Parser pipeline (regex L1 + alias L2). One row per
--   (parser run, post). items_json stores dict[ComponentType, ExtractedItem]
--   serialised as JSON.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS extracted_builds (
    id            TEXT PRIMARY KEY,
    post_id       TEXT NOT NULL,
    budget_twd    INTEGER,
    usage_label   TEXT,
    items_json    TEXT NOT NULL,
    extracted_by  TEXT NOT NULL,
    schema_valid  INTEGER NOT NULL,
    FOREIGN KEY (post_id) REFERENCES forum_posts(id)
);

CREATE INDEX IF NOT EXISTS idx_extracted_builds_post ON extracted_builds(post_id);

-- ----------------------------------------------------------------------
-- forum_scores
--   Pre-computed six-factor forum score per component, recomputed by a
--   background job. component_id is PK because one component has at most
--   one current cached score.
-- ----------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS forum_scores (
    component_id         TEXT    PRIMARY KEY,
    positive_score       REAL    NOT NULL,
    negative_score       REAL    NOT NULL,
    controversy_score    REAL    NOT NULL,
    evidence_count       INTEGER NOT NULL,
    recency_score        REAL    NOT NULL,
    final_forum_score    REAL    NOT NULL,
    computed_at          TEXT    NOT NULL,
    FOREIGN KEY (component_id) REFERENCES components(id)
);
