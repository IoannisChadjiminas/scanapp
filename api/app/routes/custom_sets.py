"""Custom sets: checklists by rule and the pickers' lists (app/custom_sets.py)."""
from __future__ import annotations

import json
from typing import Annotated, Callable

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app import custom_sets, masterset
from app.routes.cards import search_sets
from app.routes.masterset import tagged

router = APIRouter()
# A Pokémon checklist can be a megabyte; the cache is emptied when it is full.
_CACHE_ENTRIES = 200


def _language(language: str) -> str:
    if language not in masterset.LANGUAGES:
        raise HTTPException(404, "Custom sets are offered for English and Japanese")
    return language


def _cached(request: Request, key: tuple, build: Callable[[], dict]) -> Response:
    state = request.app.state
    catalog = state.dbs.catalog
    signature = (catalog, catalog.total_changes, catalog.execute("PRAGMA data_version").fetchone()[0])
    cache = getattr(state, "custom_sets_cache", None)
    if cache is None or cache["signature"] != signature:
        cache = state.custom_sets_cache = {"signature": signature, "entries": {}}
    entry = cache["entries"].get(key)
    if entry is None:
        body = build()
        body["revision"] = masterset.revision(body)
        if len(cache["entries"]) >= _CACHE_ENTRIES:
            cache["entries"].clear()
        entry = cache["entries"][key] = (body["revision"], json.dumps(body, ensure_ascii=False).encode())
    return tagged(request, *entry)


def _picker(request: Request, language: str, name: str, items: Callable) -> Response:
    _language(language)
    return _cached(request, (name, language), lambda: {
        "language": language, name: items(request.app.state.dbs.catalog, language)})


@router.get("/species")
def species_list(request: Request, language: str) -> Response:
    return _picker(request, language, "species", custom_sets.species_list)


@router.get("/rarities")
def rarities(request: Request, language: str) -> Response:
    return _picker(request, language, "rarities", custom_sets.rarity_list)


@router.get("/artists")
def artists(request: Request, language: str) -> Response:
    return _picker(request, language, "artists", custom_sets.artist_list)


@router.get("/trainers")
def trainers(request: Request, language: str) -> Response:
    return _picker(request, language, "trainers", custom_sets.trainer_list)


@router.get("/checklists/{language}/{kind}/{value:path}")
def checklist(
    language: str, kind: str, value: str, request: Request,
    era: Annotated[str | None, Query(max_length=32)] = None,
    shared: bool = True,
) -> Response:
    _language(language)
    if kind not in custom_sets.KINDS or len(value) > 80:
        raise HTTPException(404, "No such checklist")
    era = era if kind == "rarity" and era else None
    shared = shared if kind == "pokemon" else True

    def build() -> dict:
        known = {item["set_id"]: item for item in search_sets(request) if item["language"] == language}
        try:
            body = custom_sets.build(request.app.state.dbs.catalog, known, masterset.load_rules(),
                                     language, kind, value, era, shared)
        except custom_sets.TooLarge:
            raise HTTPException(
                413, f"More than {custom_sets.LIMIT} counted slots: too many cards for one set") from None
        if body is None:
            raise HTTPException(404, "No cards match")
        return body

    return _cached(request, ("checklist", language, kind, value.strip().casefold(), era, shared), build)
