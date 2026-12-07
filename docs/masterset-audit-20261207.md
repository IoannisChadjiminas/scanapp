# Masterset catalogue audit, 7 December 2026

Checks whether the catalogue can build a set's masterset checklist (Base, Full, Master) for English and Japanese, the launch languages. Chinese is out of scope for now (owner's decision, 7 December 2026).

Run it again with:

```
python3 -I api/scripts/masterset_audit.py fetch --cache <dir>
python3 -I api/scripts/masterset_audit.py report --cache <dir> --out <dir> --language en --language ja
```

It reads the staging catalogue API (`/sets`, `/cards?set=<lang>:<set>&versions=true&sort=number`) and the reviewed rules in `api/app/masterset_rules.csv`.

## Levels

- **Base:** numbered cards up to the printed total.
- **Full:** every card, plus companion sets (galleries, vaults, classic collections) from the rules file.
- **Master:** one slot per finish (normal, holo, reverse), plus ball patterns, plus 1st Edition and Shadowless copies. Stamps, promos, metal cards and Vivillon wing patterns are Extras, never slots. World Championship decks, jumbo cards and misprints are excluded.

## Checked against published counts (English)

| Set | Ours (base / full / master) | Published |
|---|---|---|
| 151 | 165 / 207 / 360 | 165 / 207 / 360 |
| Prismatic Evolutions | 131 / 180 / **446** | 131 / 180 / 447 |
| Black Bolt | 86 / 172 / 404 | same |
| White Flare | 86 / 173 / 405 | same |
| Surging Sparks | 191 / 252 / 417 | same |
| Destined Rivals | 182 / 244 / 409 | same |
| Crown Zenith (with Galarian Gallery) | 159 / 230 / 342 | same |

Prismatic's missing slot is PRE 123 Professor's Research (Professor Elm): Cardmarket gives it a PRE124 address, so the card was never linked and its Poké Ball pattern was hidden. The `link_card` row in `api/app/catalogue_corrections.csv` (product 805517) fixes it; the count becomes 447 once deployed.

Japanese 151 (SV2a) gives 165 / 210 / 516, matching the published 516 (Poké Ball and Master Ball mirrors on 1–153). It is marked `master_reviewed`.

## English: 212 sets, 22,735 cards

- **169** sets have finish data for every card; **13** have none. Those 13 offer Base and Full only: Delta Reign (`me06`, released 6 November 2026, marked `master_unavailable`), classic deck sets, Trick or Trade, Professor Program, Mega Evolution Energy and Burger King.
- **185** sets have a printed total. Black Star promo sets don't; their Base is every number.
- **179** listings are still named after their Cardmarket address, e.g. "Palkia (V2-PAR040)". They are never slots until named in `cardmarket_listing_labels.csv`. Most are in Scarlet & Violet (16), Sun & Moon (16), Supreme Victors (10) and the Prize Pack series (8 each).
- No unclassified labels remain.

To review:

- **Base Set:** Master is 308 against the expected 306, from two extra Shadowless listings for Charmander and Pikachu. Pikachu's red and yellow cheeks are real variants; Charmander's needs checking.
- **Stray set `clc`:** one card beside the 33-card `CLC` (Classic Collection). Catalogue cleanup.

## Japanese: 462 sets, 28,554 cards

- **105** sets have finish data for every card; **346** have none; **179** have a printed total.
- Ball pattern sets: SV2a (306 pattern slots, reviewed), SV8a (202), SV11B and SV11W (144 each), M2a (236). Only SV2a is reviewed so far.
- Rule: a Japanese set offers Master only when the rules file marks it `master_reviewed`; otherwise Base and Full, with "Master set isn't available for this set yet". Base needs a printed total, so 283 sets offer Full only until one is filled.
- **Stray set `cll`:** one card beside the 33-card `CLL`. Catalogue cleanup.
- `HSP` and `HSp` are two different sets (not a duplicate).

## Notes on running it

- macOS file names ignore case, so the cache marks capitals (`HSP` vs `HSp` would otherwise overwrite each other).
- Always fetch with language-prefixed set keys (`ja:HSP`): they match exactly.

## The checklist endpoint

`GET /api/v1/sets/{language}/{set_id}/checklist` (`api/app/routes/masterset.py`) returns one set's slots. The counting rules live in `api/app/masterset.py` and are shared with the audit script, so the endpoint and the audit give the same counts.

```
{ set, companions, printed_total, revision,
  levels: { base, full, master },
  options: [{ id: "ball_patterns" | "editions" | "extras", label, default, slots }],
  slots: [{ card_id, number, section, name, rarity, image_url,
            version, label, price, levels: ["base"|"full"|"master"], option, listing_url }] }
```

- **Levels.** Base: numbered cards up to the printed total (most common `set_total` of the set's cards; `null` when there is none). Full: every card plus companion sets (their slots carry the companion's name as `section` and are never in Base). Master: one slot per finish, plus ball patterns and editions. `master` is `null` unless every card (companions too) has finish data and the set is not `master_unavailable`; a Japanese set also needs `master_reviewed`. When `master` is `null`, only Base/Full slots and extras are returned.
- **Extras** (stamps, promos, jumbo and oversized cards, Vivillon wing patterns, unnamed or unclassified listings) are slots with `option: "extras"` and `levels: []`: never counted. World Championship decks and misprints are never returned.
- **Growing promo sets** (`base_every_number` in `masterset_rules.csv`: the Black Star promos, and Japanese promo series such as SV-P) count every number in Base and report `printed_total: null`. Their cards carry a total (SVP's is 225 on 226 cards) that goes stale with each new promo.
- **Version keys** (stable; the app stores them): `normal`, `holo`, `reverse`, `1st`, `shadowless`, `unlimited`, `pattern:<code>` (`pokeball`, `masterball`, `energy`, `team-rocket`...), `extra:<label slug>`. A repeated key on one card gets `-2`, `-3` in listing-URL order. A card with no finish data has `version: null` (Base and Full only). Editions: the card's own finish slot keeps its finish key (labelled "(Unlimited)" when the card has edition slots); `1st` and `shadowless` are the extra slots.
- **`listing_url`**: the Cardmarket address of the slot's own product: the card's own listing for finish slots (`normal`, `holo`, `reverse`), the version's listing for pattern, edition and extra slots. `null` for a 1st Edition that is only a flag on the card's listing (no product of its own). The app matches copies by this address, as a copy stores the listing it was added from.
- **`price`**: the Cardmarket trend in euros of that slot's own product (the reverse's figure for `reverse`), or `null`.
- **`revision`** is a hash of the content (prices included); it is also the strong `ETag`. Send `If-None-Match` to get `304`. `Cache-Control: no-cache`.
- **404**: any language other than `en` and `ja`, a set that is not in `GET /sets` (TCG Pocket, duplicated listings), and a companion set asked on its own (`swsh12.5gg`).
