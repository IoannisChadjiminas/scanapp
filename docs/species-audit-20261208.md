# Species audit, 8 December 2026

Checks whether the catalogue can build "Every <Pokémon>" custom sets: which Pokémon cards have a National Pokédex number. Rules: `api/app/species.py`. Endpoints: [custom-sets-api.md](custom-sets-api.md).

Run it again with:

```
python3 api/scripts/species_audit.py dex-ids
python3 api/scripts/species_audit.py fetch --cache <dir>
python3 api/scripts/species_audit.py report --cache <dir> --out <dir>
```

`dex-ids` refreshes `api/app/species_tcgdex.csv` from TCGdex. `fetch` reads the staging catalogue API. `report` writes `species-audit.json` (every missing card, unmatched name and disagreement) and exits 1 while an English Pokémon card has no species. TCG Pocket cards are not in the API's lists, so they are not counted.

## TCGdex `dexId`

TCGdex publishes `dexId`, and the import now keeps it (`cards.tcgdex_dex_ids`). Existing catalogues were imported without it, so a snapshot is committed. It lists 20,141 English cards (TCG Pocket included) and 10,371 Japanese cards.

| Catalogue Pokémon cards | English | Japanese |
|---|---|---|
| Carrying `dexId` | 17,829 of 18,726 (95%) | 9,968 of 11,939 (83%) |

## Results

| | English | Japanese |
|---|---|---|
| Cards | 22,735 | 28,554 |
| Pokémon cards | 18,726 | 11,939 |
| With a species | 18,726 | 11,858 |
| from TCGdex `dexId` | 17,826 | 9,965 |
| from the name | 897 | 1,890 |
| from a reviewed override | 3 | 3 |
| **Without a species** | **0** | 81 (47 names) |
| Pokémon with at least one card | 1,025 | 1,018 |

**English gate: pass.**

### Cards without a category

Only `category = Pokemon` cards get a species. The catalogue has no category for 237 English cards, mostly Delta Reign (`me06`) and the Trick or Trade sets. 208 of them are Pokémon: they are listed one by one as `pokemon` rows in `species_overrides.csv` (TCGdex confirms 119; it doesn't have the other 89 ids, and their names are Pokémon names). The catalogue's `category` is unchanged. **A new set imported without categories needs the same review**: the report counts "others named like a Pokemon" (1 today: Mega Rayquaza Cap, a Trainer item).

### Japanese

Japanese only needs reporting for now, and it is **not ready**:

- **13,865 of 28,554 cards have no category**, and 9,524 of those are named like a Pokémon. None of them has a species. This is the main gap: fill `category` before offering Japanese Pokémon sets.
- The 81 cards without a species are Trainers and Energy that the catalogue categorises as Pokémon (基本炎エネルギー, N, アララギ博士...).

### Where TCGdex and the name disagree

Six wrong `dexId` values are overridden (Chimchar, My First Battle Electrode and Lapras, two Arctovish V, one Garbodor). What remains is correct as TCGdex has it: Terapagos & Friends shows five Pokémon, and two Japanese cards carry machine-transliterated names (アズマリル, カリザード).

## Checked by hand: English Charizard and Pikachu

Against PkmnCards' [Charizard](https://pkmncards.com/pokemon/charizard/) and [Pikachu](https://pkmncards.com/pokemon/pikachu/) lists, read 8 December 2026, card by card (set and number).

| | Ours | PkmnCards | In both | Only ours | Only PkmnCards |
|---|---|---|---|---|---|
| Charizard (6) | 124 | 113 | 112 | 12 | 1 |
| Pikachu (25) | 240 | 230 | 220 | 20 | 10 |

**Every listed card that the catalogue holds is in our set**, and every extra of ours shows the Pokémon.

- Only ours, Charizard: 11 Play! Pokémon Prize Pack reprints (`PPS1`–`PPS9`) and McDonald's Collection 2024.
- Only ours, Pikachu: McDonald's 2014, 2015, 2017, 2018 and 2024; Burger King promos (2); Prize Pack (3); Trick or Trade (3); HS trainer kit (2); Poké Card Creator Pack; My First Battle; BW77; Pikachu at the Museum; and Terapagos & Friends (shared with four others).
- **Only PkmnCards: cards the catalogue doesn't have** (catalogue gaps, not species gaps): the Charizard box topper (number 9), Pokémon World Collection Pikachu 1–9, and Pokémon Run Pikachu (MEP 131).

Tag teams are counted (Reshiram & Charizard GX, Charizard & Braixen GX, Pikachu & Zekrom GX). Charizard Spirit Link is not.
