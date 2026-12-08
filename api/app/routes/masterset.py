"""The masterset checklist of one set (see app/masterset.py for the rules)."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request, Response

from app import masterset
from app.routes.cards import _LISTED_ONCE, _PHYSICAL, _summary, _versions, search_sets

router = APIRouter()


def _cards(catalog, language: str, set_id: str) -> list[dict]:  # noqa: ANN001
    """One set's cards in the shape `GET /cards?versions=true` returns."""
    rows = catalog.execute(
        f"SELECT * FROM cards WHERE cards.language = ? AND cards.set_id = ? AND {_PHYSICAL} AND {_LISTED_ONCE}"
        " ORDER BY CAST(collector_number AS INTEGER), collector_number, id",
        (language, set_id),
    ).fetchall()
    return [card_of(catalog, row) for row in rows]


def card_of(catalog, row) -> dict:  # noqa: ANN001
    card = _summary(row, catalog).model_dump(mode="json")
    card["cardmarket_variants"] = [v.model_dump(mode="json") for v in _versions(catalog, row)]
    return card


# A proxy that compresses the response (Caddy's encode on staging) rewrites
# the tag to W/"<revision>-gzip"; clients send that form back.
_ENCODED = re.compile(r'^(W/)?"(?P<tag>[^"]*?)(-(gzip|br|zstd))?"$')


def matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = etag.strip('"')
    for part in header.split(","):
        match = _ENCODED.match(part.strip())
        if match and match["tag"] == wanted:
            return True
    return False


@router.get("/sets/{language}/{set_id}/checklist")
def set_checklist(language: str, set_id: str, request: Request) -> Response:
    if language not in masterset.LANGUAGES:
        raise HTTPException(404, "Mastersets are offered for English and Japanese sets")
    rules = masterset.load_rules()
    companion_ids = {c for (lang, _), group in masterset.companions(rules).items() if lang == language for c in group}
    known = {item["set_id"]: item for item in search_sets(request) if item["language"] == language}
    # Pocket sets and duplicated listings are not in the set list; a gallery or
    # vault is only ever part of its main set.
    if set_id not in known or set_id in companion_ids:
        raise HTTPException(404, "Set not found")
    state = request.app.state
    catalog = state.dbs.catalog
    signature = (catalog, catalog.total_changes, catalog.execute("PRAGMA data_version").fetchone()[0])
    cache = getattr(state, "checklist_cache", None)
    if cache is None or cache["signature"] != signature:
        cache = state.checklist_cache = {"signature": signature, "sets": {}}
    entry = cache["sets"].get((language, set_id))
    if entry is None:
        companion_sets = [
            (known[c], _cards(catalog, language, c))
            for c in masterset.companions(rules).get((language, set_id), []) if c in known
        ]
        body = masterset.build_checklist(known[set_id], _cards(catalog, language, set_id), companion_sets, rules)
        body["revision"] = masterset.revision(body)
        entry = cache["sets"][(language, set_id)] = (body["revision"], json.dumps(body, ensure_ascii=False).encode())
    revision, payload = entry
    return tagged(request, revision, payload)


def tagged(request: Request, revision: str, payload: bytes) -> Response:
    """The JSON with its strong ETag, or 304 for a client that has it."""
    etag = f'"{revision}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(payload, media_type="application/json", headers=headers)
