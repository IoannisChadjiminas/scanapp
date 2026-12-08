from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from app.config import Settings
from app.schemas import Coverage, LanguageCoverage


class SerializedCursor(sqlite3.Cursor):
    """Every call holds its connection's lock: threads may share one connection."""

    def __del__(self):
        # sqlite3 finalizes a cursor's last prepared statement during GC.
        # Close under the same lock before its C destructor runs.
        try:
            self.close()
        except (sqlite3.Error, AttributeError):
            pass

    def _run(self, method, *args, **kwargs):
        with self.connection._cache_lock:
            return method(*args, **kwargs)

    def execute(self, *args, **kwargs):
        return self._run(super().execute, *args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self._run(super().executemany, *args, **kwargs)

    def executescript(self, *args, **kwargs):
        return self._run(super().executescript, *args, **kwargs)

    def fetchone(self):
        return self._run(super().fetchone)

    def fetchall(self):
        return self._run(super().fetchall)

    def fetchmany(self, *args, **kwargs):
        return self._run(super().fetchmany, *args, **kwargs)

    def __next__(self):
        return self._run(super().__next__)

    def close(self):
        return self._run(super().close)


class SerializedConnection(sqlite3.Connection):
    """One connection shared by API and scan-lane threads, one call at a time.

    Python's sqlite3 objects are not safe for simultaneous use from several
    threads ("bad parameter or other API misuse"), even with
    check_same_thread=False.
    """
    cursor_class = SerializedCursor

    def __init__(self, *args, **kwargs):
        self._cache_lock = threading.RLock()
        super().__init__(*args, **kwargs)

    def cursor(self, factory=None):
        factory = factory or self.cursor_class
        # Custom factories could silently bypass serialization.
        if not issubclass(factory, self.cursor_class):
            raise TypeError("Shared connection cursors must be serialized")
        with self._cache_lock:
            return super().cursor(factory)

    def execute(self, *args, **kwargs):
        return self.cursor().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self.cursor().executemany(*args, **kwargs)

    def executescript(self, *args, **kwargs):
        return self.cursor().executescript(*args, **kwargs)

    def commit(self):
        with self._cache_lock:
            return super().commit()

    def rollback(self):
        with self._cache_lock:
            return super().rollback()

    def close(self):
        with self._cache_lock:
            return super().close()


def connect(path: Path, *, factory=sqlite3.Connection) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, factory=factory)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    from app.reverse_holos import register

    register(conn)
    return conn


def init_catalog(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cards (
            id TEXT PRIMARY KEY,
            provider_id TEXT NOT NULL,
            name TEXT NOT NULL,
            set_id TEXT NOT NULL,
            set_name TEXT NOT NULL,
            collector_number TEXT NOT NULL,
            language TEXT NOT NULL DEFAULT 'en',
            category TEXT,
            rarity TEXT,
            illustrator TEXT,
            variants_json TEXT NOT NULL DEFAULT '{}',
            image_path TEXT,
            has_image INTEGER NOT NULL DEFAULT 0,
            cardmarket_id INTEGER,
            cardmarket_url TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(name);
        CREATE INDEX IF NOT EXISTS idx_cards_set ON cards(set_id);
        CREATE INDEX IF NOT EXISTS idx_cards_number ON cards(collector_number);
        CREATE INDEX IF NOT EXISTS idx_cards_language ON cards(language);
        CREATE INDEX IF NOT EXISTS idx_cards_cardmarket_url ON cards(cardmarket_url);
        CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
            name, set_name, collector_number, id UNINDEXED
        );
        """
    )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(cards)")}
    if "cardmarket_id" not in columns:
        conn.execute("ALTER TABLE cards ADD COLUMN cardmarket_id INTEGER")
    if "cardmarket_url" not in columns:
        conn.execute("ALTER TABLE cards ADD COLUMN cardmarket_url TEXT")
    _add_columns(
        conn,
        "cards",
        {
            "cardmarket_verified": "INTEGER NOT NULL DEFAULT 0",
            "cardmarket_provenance": "TEXT",
            "cardmarket_verified_at": "TEXT",
            "remote_image_url": "TEXT",
            "printed_collector_number": "TEXT",
            "view_title": "TEXT",
            # app.species: TCGdex's dexId as imported, and the card's species.
            "tcgdex_dex_ids": "TEXT",
            "species": "TEXT",
        },
    )
    conn.execute(
        """
        UPDATE cards
        SET cardmarket_verified = 1,
            cardmarket_provenance = COALESCE(cardmarket_provenance, 'legacy-singles'),
            cardmarket_verified_at = COALESCE(cardmarket_verified_at, '1970-01-01T00:00:00Z')
        WHERE cardmarket_verified = 0
          AND cardmarket_url LIKE '%cardmarket.com%/Products/Singles/%'
        """
    )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cardmarket_snapshots (
            url TEXT PRIMARY KEY,
            prices_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_jobs (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            card_id TEXT,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cardmarket_jobs_status
            ON cardmarket_jobs(status, created_at);
        CREATE TABLE IF NOT EXISTS cardmarket_helper (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            last_seen TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_helper_tokens (
            helper_id TEXT PRIMARY KEY,
            token_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT
        );
        CREATE TABLE IF NOT EXISTS cardmarket_helpers (
            helper_id TEXT PRIMARY KEY,
            last_seen TEXT NOT NULL,
            ready INTEGER NOT NULL DEFAULT 0,
            paused INTEGER NOT NULL DEFAULT 0,
            attention TEXT,
            last_success_at TEXT,
            last_failure_at TEXT,
            last_failure_reason TEXT,
            current_job_id TEXT
        );
        CREATE TABLE IF NOT EXISTS cardmarket_expansion_products (
            url TEXT PRIMARY KEY,
            expansion TEXT,
            name TEXT,
            source TEXT NOT NULL,
            page_url TEXT,
            card_id TEXT,
            matched INTEGER NOT NULL DEFAULT 0,
            imported_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_expansion_products_expansion
            ON cardmarket_expansion_products(expansion);
        CREATE TABLE IF NOT EXISTS cardmarket_expansion_crawls (
            key TEXT PRIMARY KEY,
            expansion TEXT,
            expansion_id TEXT,
            products INTEGER NOT NULL DEFAULT 0,
            complete INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        """
    )
    _add_columns(
        conn,
        "cardmarket_jobs",
        {
            "attempts": "INTEGER NOT NULL DEFAULT 0",
            "helper_id": "TEXT",
            "claim_token": "TEXT",
            "claim_expires_at": "TEXT",
            "next_attempt_at": "TEXT",
            "failure_reason": "TEXT",
            "filters_json": "TEXT NOT NULL DEFAULT '{}'",
            "product_identity": "TEXT",
            "submission_id": "TEXT",
            "observed_at": "TEXT",
            "tier": "TEXT NOT NULL DEFAULT 'free'",
            "priority": "INTEGER NOT NULL DEFAULT 10",
            "deadline_at": "TEXT",
            "job_source": "TEXT",
            "product_refresh_request_id": "TEXT",
        },
    )
    _add_columns(
        conn,
        "cardmarket_snapshots",
        {
            "observed_at": "TEXT",
            "parser_version": "TEXT",
            "sampled_offer_count": "INTEGER",
            "submission_id": "TEXT",
        },
    )
    _migrate_snapshots(conn)
    from app.valuation_history import SCHEMA as valuation_history_schema

    conn.execute(valuation_history_schema)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cardmarket_scrapes (
            id TEXT PRIMARY KEY,
            sample_key TEXT NOT NULL,
            session_id TEXT,
            ip TEXT,
            state TEXT NOT NULL,
            reserved_bytes INTEGER NOT NULL DEFAULT 0,
            bytes INTEGER,
            outcome TEXT,
            elapsed_ms INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cardmarket_scrapes_day
            ON cardmarket_scrapes(created_at, state);
        CREATE TABLE IF NOT EXISTS cardmarket_phone_challenges (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            ip TEXT,
            sample_key TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_phone_challenges_lookup
            ON cardmarket_phone_challenges(session_id, sample_key, created_at);
        CREATE TABLE IF NOT EXISTS cardmarket_session_fallback (
            session_id TEXT PRIMARY KEY,
            until_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_escalations (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            ip TEXT,
            sample_key TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_escalations_session
            ON cardmarket_escalations(session_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_escalations_ip
            ON cardmarket_escalations(ip, created_at);
        """
    )
    _add_columns(
        conn,
        "cardmarket_expansion_products",
        {"listing_image_url": "TEXT", "product_id": "INTEGER"},
    )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS paid_sample_lease (
            sample_key TEXT PRIMARY KEY,
            claim_token TEXT NOT NULL,
            worker_id TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_sample_lease_expiry
            ON paid_sample_lease(expires_at);
        CREATE TABLE IF NOT EXISTS paid_refresh_request (
            request_id TEXT PRIMARY KEY,
            permit_id TEXT NOT NULL UNIQUE,
            sample_key TEXT NOT NULL,
            job_id TEXT,
            state TEXT NOT NULL CHECK (state IN ('accepted','cached','queued','completed','rejected')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_refresh_request_sample
            ON paid_refresh_request(sample_key, state);
        CREATE INDEX IF NOT EXISTS idx_cardmarket_jobs_claim
            ON cardmarket_jobs(claim_token);
        CREATE INDEX IF NOT EXISTS idx_cardmarket_jobs_helper
            ON cardmarket_jobs(helper_id, status);
        CREATE INDEX IF NOT EXISTS idx_cardmarket_jobs_retry
            ON cardmarket_jobs(status, next_attempt_at, created_at);
        CREATE TABLE IF NOT EXISTS cardmarket_guide (
            id_product INTEGER PRIMARY KEY,
            avg REAL, low REAL, trend REAL, avg1 REAL, avg7 REAL, avg30 REAL,
            avg_holo REAL, low_holo REAL, trend_holo REAL,
            avg1_holo REAL, avg7_holo REAL, avg30_holo REAL,
            guide_date TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_card_products (
            card_id TEXT PRIMARY KEY, product_id INTEGER,
            source TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_page_products (
            url TEXT PRIMARY KEY, product_id INTEGER NOT NULL, seen_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cardmarket_trend_repairs (
            id_product INTEGER PRIMARY KEY,
            plain INTEGER NOT NULL, holo INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS price_spike_episodes (
            series TEXT PRIMARY KEY,
            active INTEGER NOT NULL,
            started_at TEXT,
            guide_date TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS card_market_stats (
            id_product INTEGER NOT NULL, basis TEXT NOT NULL, as_of TEXT NOT NULL,
            trend_7d_ago REAL, trend_30d_ago REAL, sales_days_30 INTEGER,
            weekly_min_change REAL, PRIMARY KEY (id_product, basis)
        );
        CREATE INDEX IF NOT EXISTS card_market_stats_date ON card_market_stats(as_of);
        CREATE TABLE IF NOT EXISTS cardmarket_guide_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            guide_date TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            imported_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tcgdex_prices (
            card_id TEXT PRIMARY KEY,
            cardmarket_json TEXT,
            tcgplayer_json TEXT,
            fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS set_totals (
            language TEXT NOT NULL,
            set_id TEXT NOT NULL,
            official_total INTEGER NOT NULL,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (language, set_id)
        );
        CREATE TABLE IF NOT EXISTS set_releases (
            language TEXT NOT NULL,
            set_id TEXT NOT NULL,
            release_date TEXT,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (language, set_id)
        );
        CREATE TABLE IF NOT EXISTS portfolio_products (
            session_id TEXT NOT NULL,
            sample_key TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            PRIMARY KEY (session_id, sample_key)
        );
        CREATE INDEX IF NOT EXISTS idx_portfolio_products_opened
            ON portfolio_products(opened_at);
        """
    )
    # Each set's era and how it was found (app.set_eras).
    _add_columns(conn, "set_releases", {"era": "TEXT", "era_source": "TEXT"})
    conn.commit()


def _migrate_snapshots(conn: sqlite3.Connection) -> None:
    """Key snapshots by sample_key so filtered listings do not overwrite each other."""
    info = list(conn.execute("PRAGMA table_info(cardmarket_snapshots)"))
    columns = {row[1] for row in info}
    primary = [row[1] for row in info if row[5]]
    if "sample_key" in columns and primary == ["sample_key"]:
        _add_columns(
            conn,
            "cardmarket_snapshots",
            {
                "empty_observed_at": "TEXT",
                "empty_first_at": "TEXT",
                "empty_source": "TEXT",
                "empty_count": "INTEGER NOT NULL DEFAULT 0",
            },
        )
        return
    conn.executescript(
        """
        CREATE TABLE cardmarket_snapshots_next (
            sample_key TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            prices_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            observed_at TEXT,
            parser_version TEXT,
            sampled_offer_count INTEGER,
            submission_id TEXT,
            empty_observed_at TEXT,
            empty_first_at TEXT,
            empty_source TEXT,
            empty_count INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO cardmarket_snapshots_next (
            sample_key, url, prices_json, fetched_at, observed_at, parser_version,
            sampled_offer_count, submission_id
        )
        SELECT url, url, prices_json, fetched_at, observed_at, parser_version,
               sampled_offer_count, submission_id
        FROM cardmarket_snapshots;
        DROP TABLE cardmarket_snapshots;
        ALTER TABLE cardmarket_snapshots_next RENAME TO cardmarket_snapshots;
        CREATE INDEX IF NOT EXISTS idx_cardmarket_snapshots_url
            ON cardmarket_snapshots(url);
        """
    )


def _add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_results(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scans (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL,
            preprocessing TEXT NOT NULL,
            model_revision TEXT,
            catalogue_version TEXT,
            ocr_version TEXT,
            ranking_version TEXT,
            threshold_config_json TEXT,
            ocr_json TEXT,
            visual_ranking_json TEXT,
            combined_ranking_json TEXT,
            timings_json TEXT,
            confirmed_card_id TEXT,
            rejected INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            FOREIGN KEY(session_id) REFERENCES sessions(id)
        );
        CREATE INDEX IF NOT EXISTS idx_scans_session ON scans(session_id, created_at);
        """
    )
    _add_columns(
        conn,
        "scans",
        {"chosen_cardmarket_url": "TEXT", "product_scan_attempt_id": "TEXT", "product_scan_permit_id": "TEXT"},
    )
    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_scans_product_attempt ON scans(product_scan_attempt_id);
        CREATE TABLE IF NOT EXISTS scan_permit_execution (
            attempt_id TEXT PRIMARY KEY,
            execution_id TEXT NOT NULL UNIQUE,
            permit_id TEXT UNIQUE,
            scan_session_id TEXT NOT NULL REFERENCES sessions(id),
            scan_session_hash TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('claiming','running','completed','failed')),
            scan_id TEXT,
            outcome TEXT CHECK (outcome IN ('usable','retake','no_match','failed','cancelled')),
            lease_expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scan_permit_execution_recovery
            ON scan_permit_execution(state, lease_expires_at);
        CREATE TABLE IF NOT EXISTS scan_permit_settlement (
            attempt_id TEXT PRIMARY KEY REFERENCES scan_permit_execution(attempt_id),
            permit_id TEXT NOT NULL,
            scan_id TEXT,
            outcome TEXT NOT NULL CHECK (outcome IN ('usable','retake','no_match','failed','cancelled')),
            state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','acknowledged')),
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            retry_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            acknowledged_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_scan_permit_settlement_retry
            ON scan_permit_settlement(state, retry_at);
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_creations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ip TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_session_creations_ip
            ON session_creations(ip, created_at)
        """
    )
    conn.commit()


def coverage(conn: sqlite3.Connection) -> tuple[int, int, int]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS cards,
            SUM(CASE WHEN has_image = 1 THEN 1 ELSE 0 END) AS indexed,
            SUM(CASE WHEN has_image = 0 THEN 1 ELSE 0 END) AS missing_images
        FROM cards
        """
    ).fetchone()
    cards = int(row["cards"] or 0)
    indexed = int(row["indexed"] or 0)
    missing = int(row["missing_images"] or 0)
    return cards, indexed, missing


def coverage_by_language(conn: sqlite3.Connection) -> list[dict[str, int | str]]:
    rows = conn.execute(
        """
        SELECT
            language,
            COUNT(*) AS cards,
            SUM(CASE WHEN has_image = 1 THEN 1 ELSE 0 END) AS indexed
        FROM cards
        GROUP BY language
        ORDER BY language
        """
    ).fetchall()
    return [
        {
            "language": str(row["language"] or "en"),
            "cards": int(row["cards"] or 0),
            "indexed": int(row["indexed"] or 0),
        }
        for row in rows
    ]


def coverage_payload(conn: sqlite3.Connection) -> Coverage:
    cards, indexed, missing = coverage(conn)
    return Coverage(
        cards=cards,
        indexed=indexed,
        missing_images=missing,
        languages=[LanguageCoverage.model_validate(item) for item in coverage_by_language(conn)],
    )


def _load_patterns(catalog: sqlite3.Connection) -> None:
    """The reverse patterns Cardmarket sells as their own products: see
    app/pattern_products.py. Never stops the server from starting."""
    import logging

    from app.pattern_products import apply_reviewed_file

    log = logging.getLogger("cardmarket.patterns")
    try:
        log.info("pattern products loaded rows=%s", apply_reviewed_file(catalog))
    except (sqlite3.Error, OSError) as exc:
        log.warning("pattern products not loaded error=%s", type(exc).__name__)


class Databases:
    def __init__(self, settings: Settings) -> None:
        self.cloud_snapshot = None
        if settings.catalogue_backend not in {"sqlite", "planetscale"}:
            raise ValueError("Unsupported catalogue backend")
        # Scan lanes and the event loop (feedback, session results, grading
        # completion) share these connections, even with one lane.
        shared = SerializedConnection
        if settings.catalogue_backend == "planetscale":
            from app.planetscale import CloudCatalogConnection
            self.catalog = connect(settings.catalog_sqlite, factory=CloudCatalogConnection)
        else:
            self.catalog = connect(settings.catalog_sqlite, factory=shared)
        self.results = connect(settings.results_sqlite, factory=shared)
        init_catalog(self.catalog)
        init_results(self.results)
        from app.card_image_mirror import load_card_image_cdn

        # None until CARD_IMAGE_CDN_BASE_URL is set; display_image_url then
        # prefers mirrored art. Read by card routes, never written here.
        self.catalog.card_image_cdn = load_card_image_cdn(settings)
        self._portfolio_owned = False
        self.portfolio = self.catalog
        url = settings.portfolio_database_url.get_secret_value().strip()
        if url:
            from app.portfolio_db import connect_portfolio

            try:
                self.portfolio = connect_portfolio(url)
                self._portfolio_owned = True
            except Exception:
                self.close()
                raise
        if settings.catalogue_backend == "planetscale":
            from app.planetscale import load_cloud_catalogue
            try:
                self.cloud_snapshot = load_cloud_catalogue(settings, self.catalog)
                import logging

                from app.card_products import apply_reviewed_file, withhold_shared

                # A number shared by cards on different pages prices none
                # of them, unless the reviewed list says whose it is: see
                # app/card_products.py.
                _load_patterns(self.catalog)
                try:
                    reviewed = apply_reviewed_file(self.catalog)
                    withheld = withhold_shared(self.catalog)
                    logging.getLogger("cardmarket.prices").info(
                        "shared product numbers reviewed_changes=%s withheld cards=%s", reviewed, withheld)
                except sqlite3.Error as exc:
                    logging.getLogger("cardmarket.prices").warning(
                        "shared product numbers not withheld error=%s", type(exc).__name__)
            except Exception:
                self.close()
                raise
            return
        from app.card_images import backfill_remote_image_urls
        from app.cardmarket import sync_cardmarket_links

        backfill_remote_image_urls(self.catalog, settings.data_dir)
        sync_cardmarket_links(settings.data_dir, self.catalog)
        import logging

        from app import catalogue_corrections, species

        corrected = catalogue_corrections.apply(self.catalog)
        self.catalog.commit()
        logging.getLogger("catalogue").info("catalogue corrections applied=%s", corrected)
        filled = species.apply(self.catalog)
        self.catalog.commit()
        logging.getLogger("catalogue").info("species filled=%s", filled)
        _load_patterns(self.catalog)

    def close(self) -> None:
        if getattr(self, "_portfolio_owned", False):
            self.portfolio.close()
        self.catalog.close()
        self.results.close()
