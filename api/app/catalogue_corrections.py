"""Reviewed catalogue corrections, re-applied on every catalogue load.

The served catalogue snapshot was corrected in place on 25 November 2026
(foreign-language prints unlinked from English cards, a dead Cardmarket
address replaced). A release built by cloning that snapshot keeps the fixes;
a release built from an older snapshot or from scratch would not. This file
is the safety net: the server applies it to whatever catalogue it loads,
before the catalogue is made read-only. On a catalogue that already has the
fixes, nothing changes.

Each row only acts while the catalogue still holds the exact wrong value, so
a later catalogue that fixed the row differently is left alone.

- ``unlink``: the listing ``url`` stops being a listing of ``card_id``.
- ``replace_url``: the card's address ``url`` becomes ``new_url``. Its listing
  row moves too (with ``new_image``), unless a ``new_url`` row already exists.
- ``link_product``: a card with the address ``url`` and no Cardmarket product
  gets the address ``new_url`` and the product named by ``new_image`` (the
  address of the product's own photo), and ``new_url`` becomes its listing.
- ``link_card``: a card with no Cardmarket address at all gets the address
  ``url`` and the product named by ``new_image``. A crawled listing row at
  ``url`` that belongs to no card becomes the card's listing; otherwise one
  is added.
- ``add_listing``: ``url`` becomes a listing of ``card_id`` with the photo
  address ``new_image``, which names its product. An existing listing of the
  card without a photo address gets it; a listing of another card is left
  alone.

See docs/planetscale-staging.md.
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from app.cardmarket import listing_product_id

CORRECTIONS = Path(__file__).with_name("catalogue_corrections.csv")
ACTIONS = {"unlink", "replace_url", "link_product", "link_card", "add_listing"}


def load(path: Path = CORRECTIONS) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        if row["action"] not in ACTIONS or not row["url"] or not row["card_id"]:
            raise ValueError(f"bad catalogue correction: {row['url']}")
        if row["action"] in {"replace_url", "link_product"} and not row["new_url"]:
            raise ValueError(f"{row['action']} without new_url: {row['url']}")
        if row["action"] in {"link_product", "link_card", "add_listing"} and listing_product_id(row["new_image"]) is None:
            raise ValueError(f"{row['action']} without a product photo address: {row['url']}")
    return rows


def apply(conn: sqlite3.Connection, schema: str = "main", path: Path = CORRECTIONS) -> int:
    """Apply the corrections to ``schema``'s catalogue tables; returns rows changed."""
    cards, products = f"{schema}.cards", f"{schema}.cardmarket_expansion_products"
    has_image = "listing_image_url" in {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(cardmarket_expansion_products)")}
    changed = 0
    for row in load(path):
        url, card = row["url"], row["card_id"]
        if row["action"] == "link_product":
            linked = conn.execute(
                f"UPDATE {cards} SET cardmarket_url=?, cardmarket_id=? WHERE id=? AND cardmarket_url=? AND cardmarket_id IS NULL",
                (row["new_url"], listing_product_id(row["new_image"]), card, url)).rowcount
            changed += linked
            if linked:
                changed += _add_listing(conn, schema, row["new_url"], card, row["new_image"], row["date"])
            continue
        if row["action"] == "link_card":
            product = listing_product_id(row["new_image"])
            linked = conn.execute(
                f"UPDATE {cards} SET cardmarket_url=?, cardmarket_id=? WHERE id=?"
                " AND COALESCE(cardmarket_url, '')='' AND (cardmarket_id IS NULL OR cardmarket_id=?)",
                (url, product, card, product)).rowcount
            changed += linked
            if linked:
                changed += _claim_listing(conn, schema, url, card, row["new_image"], has_image) or \
                    _add_listing(conn, schema, url, card, row["new_image"], row["date"])
            continue
        if row["action"] == "add_listing":
            changed += _add_listing(conn, schema, url, card, row["new_image"], row["date"])
            continue
        if row["action"] == "unlink":
            changed += conn.execute(
                f"UPDATE {products} SET matched=0, card_id=NULL WHERE url=? AND card_id=?", (url, card)).rowcount
            continue
        new = row["new_url"]
        changed += conn.execute(
            f"UPDATE {cards} SET cardmarket_url=? WHERE id=? AND cardmarket_url=?", (new, card, url)).rowcount
        if conn.execute(f"SELECT 1 FROM {products} WHERE url=?", (new,)).fetchone():
            continue
        image = ", listing_image_url=?" if has_image and row["new_image"] else ""
        params = (new, row["new_image"], url, card) if image else (new, url, card)
        changed += conn.execute(
            f"UPDATE {products} SET url=?{image} WHERE url=? AND card_id=?", params).rowcount
    return changed


def _claim_listing(conn: sqlite3.Connection, schema: str, url: str, card: str, image: str, has_image: bool) -> int:
    """Make a crawled listing row that belongs to no card a listing of ``card``."""
    products = f"{schema}.cardmarket_expansion_products"
    photo = ", listing_image_url=COALESCE(listing_image_url, ?)" if has_image else ""
    params = (card, image, url) if has_image else (card, url)
    return conn.execute(
        f"UPDATE {products} SET card_id=?, matched=1{photo} WHERE url=? AND COALESCE(card_id, '')=''",
        params).rowcount


def _add_listing(conn: sqlite3.Connection, schema: str, url: str, card: str, image: str, date: str) -> int:
    """Make ``url`` a listing of ``card`` with the photo address ``image``."""
    products = f"{schema}.cardmarket_expansion_products"
    columns = {r[1] for r in conn.execute(f"PRAGMA {schema}.table_info(cardmarket_expansion_products)")}
    existing = conn.execute(f"SELECT card_id FROM {products} WHERE url=?", (url,)).fetchone()
    if existing is not None:
        if existing[0] != card or "listing_image_url" not in columns:
            return 0
        return conn.execute(
            f"UPDATE {products} SET listing_image_url=? WHERE url=? AND card_id=? AND listing_image_url IS NULL",
            (image, url, card)).rowcount
    name = conn.execute(f"SELECT name FROM {schema}.cards WHERE id=?", (card,)).fetchone()
    if name is None:
        return 0
    values = {"url": url, "expansion": url.rstrip("/").split("/")[-2], "name": name[0],
              "source": "catalogue-correction", "page_url": url.rsplit("/", 1)[0], "card_id": card,
              "matched": 1, "imported_at": date, "listing_image_url": image}
    values = {k: v for k, v in values.items() if k in columns}
    conn.execute(f"INSERT INTO {products}({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                 tuple(values.values()))
    return 1
