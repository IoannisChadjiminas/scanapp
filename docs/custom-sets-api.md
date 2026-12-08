# Custom sets: catalogue API

What the app uses to build custom sets (its `docs/custom-sets-plan.md`). All paths are under `/api/v1`, for `en` and `ja` only (anything else is `404`). Code: `api/app/custom_sets.py`, `api/app/routes/custom_sets.py`.

Every response carries `revision`, a hash of its content, as its strong `ETag`, with `Cache-Control: no-cache`. Send `If-None-Match` to get `304`; the compressed forms a proxy writes (`W/"<revision>-gzip"`) match too.

TCG Pocket cards and duplicated listings (`exu`) are in no list and no checklist. World Championship decks and misprints are never slots.

## Pickers

| Request | Body |
|---|---|
| `GET /species?language=en` | `{language, species: [{number, name, image_url, cards}], revision}` |
| `GET /rarities?language=en` | `{language, rarities: [{value, label, cards, eras: [{era, cards}]}], revision}` |
| `GET /artists?language=en` | `{language, artists: [{value, name, cards}], revision}` |
| `GET /trainers?language=en` | `{language, trainers: [{value, name, cards}], revision}` |

- `species` holds only Pokémon with a card, in Pokédex order; `name` is in the asked language. `cards` counts tag teams too. `image_url` is the newest card's art, preferring a card that shows that Pokémon alone; it can be `null`.
- `trainers` are the owners printed before a Pokémon (`Iono's Bellibolt ex`), so items and nameless owners are not offered.
- `value` is what to put in the checklist address (URL-encoded).

## Checklist

```
GET /checklists/{language}/{kind}/{value}
```

| `kind` | `value` | Query |
|---|---|---|
| `pokemon` | National Pokédex number | `shared` (default `true`): include cards shared with other Pokémon (tag teams) |
| `rarity` | rarity, any case | `era` (optional, as `GET /sets` names eras) |
| `artist` | illustrator, any case | |
| `trainer` | trainer's name, any case | |

A trainer's cards are those named exactly so (`Iono`), owned by them (`Iono's Voltorb`; `ナンジャモの…` in Japanese) or naming them in brackets (`Professor's Research (Professor Oak)`).

```
{ rule: { language, kind, value, name, era, shared },
  levels: { full, master },
  options: [{ id: "ball_patterns" | "editions" | "extras", label, default, slots }],
  sets: [{ set_id, name, view_title, release_date, era, master, cards }],
  slots: [{ card_id, number, section, name, rarity, image_url,
            version, label, price, levels: ["full"|"master"], option, listing_url }],
  revision }
```

- **Slots** are the ones each card has in its own set's masterset checklist (`masterset.build_checklist`): the same version keys, classification, Extras, `price` and `listing_url`. See [masterset-audit-20261207.md](masterset-audit-20261207.md).
- **`section`** is the set id. **`sets`** lists those sets in `GET /sets` order (newest first); slots follow it, in number order inside a set. A gallery or vault is a set of its own here.
- **Levels.** There is no `base`. A set's `master` is `false` when its masterset checklist offers no Master (judged on the whole set and its companions); its cards then count once at `master`, with the same slot as at `full`. `levels.master` is therefore always a number. `rule.era` is `null` except for rarity, and `rule.shared` except for pokemon.
- **`404`**: an unknown kind or value, or a rule with no card.
- **`413`**: more than 2,000 counted slots (slots with a level; Extras don't count). The limit applies to the whole checklist, so a rule whose Every version is over 2,000 is refused even when its Every card would fit.

## Species of a card

`cards.species` is a JSON list of National Pokédex numbers, also sent as `species` on every card summary (`GET /cards/{id}`, search, a set's cards; `[]` for a Trainer, an Energy or an unknown card) so the app's card page can offer "Collect every …", filled on every catalogue load by `species.apply` (both the SQLite and the PlanetScale catalogue), so a snapshot doesn't have to carry it. Only `category = Pokemon` cards have one, plus the cards without a category that a reviewed `pokemon` row names. Sources, in order: a reviewed `card` row in `api/app/species_overrides.csv`; TCGdex's `dexId` (`cards.tcgdex_dex_ids` from the import, else the snapshot `api/app/species_tcgdex.csv`); the card's name matched against `api/app/species.csv` (names from [PokeAPI](https://github.com/PokeAPI/pokeapi)). See [species-audit-20261208.md](species-audit-20261208.md).

A new set that has categories needs nothing: its cards are matched by name until the snapshot is refreshed. One imported without categories needs reviewed `pokemon` rows.
