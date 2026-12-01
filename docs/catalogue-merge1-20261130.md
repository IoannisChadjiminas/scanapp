# Companion sets folded into their main sets: catalogue MERGE1 (2026-11-30)

An audit of every English and Japanese set against its printed total (30 November 2026) found almost
nothing missing, but 228 cards filed under 35 companion sets (`pc-*`, `pooka-*`, rows added by earlier
gap-filling from other sources) instead of the set they belong to. The app listed each companion as a set
of its own, so Plasma Gale showed twice (63 and 16 cards) and Dragon Selection showed 5 of its 20 cards;
the companion rows had no set total, no rarity and unpadded numbers. MERGE1 moves them into their main
sets, fixes the three real gaps the audit found, and is a full catalogue release on RAR3. Production is
not touched. Every renamed id, rarity and new card is in `docs/catalogue-merge1-20261130.json`.

| | |
|---|---|
| Release | `PS-CATALOGUE-EN-JA-MERGE1-20261130`, schema `pokesingle_completion_20261130_merge1`, parent RAR3 |
| Reference features | `20261130-merge1` (manifest `25e1a8b2...`) |
| Artwork bundle | `20261130-merge1` (manifest `b21ae98c...`) |
| Images | `/data/reference-images/en-20261130-merge1` (19 JPEGs) |
| Cards | 62,110 (RAR3 62,091 + 19); pad vectors 48,881 (+7); artwork regions 37,372 (+14) |
| Work folder | `data/catalogue-gaps/merge1-20261130/` (scripts, inputs, the built packages) |

## What changed

**Companion sets folded in (228 cards, 35 sets).** Each companion maps to exactly one main set (same name,
or a listed alias: `pc-explosive-flame-walker` is `S2a`, `pc-rising-fist` is `XY3`, `pooka-wcp` is `WCP`,
...) and no companion number exists in its main set. A moved card takes the main set's id form, set name
and three-digit number (`ja:pc-plasma-gale-1` -> `ja:BW7-001`), and the main set's printed form
(`001/070`) where at least 80% of the main set's rows print it (101 cards; the rest stay without one, as
in their main set). The 3 English Classic companions (`pooka-clb`, `-clc`, `-clv`) moved the same way; their
"Bill" rows, filed as Pokemon, became Trainers. The 35 sets no longer exist.

**Rarities (92 cards).** RAR3's rules unchanged (`decide_ja.py`), applied to the moved Japanese cards under
their main set and number: same Limitless row, names agree, label calibrated on the same set (every one by
set calibration). 118 stay empty: 88 are not on Limitless (pre-Black & White), 29 have no rarity there, 1 is
Limitless "Secret Rare" with no mapping (`ja:XY4-090` Gengar-EX). One became full art (`ja:S2a-077` Kabu,
Ultra Rare), so its reference features were rebuilt with the full-art box.

**neo4 #24.** `ja:neo4-229` Dark Houndoom became `ja:neo4-024`. Japanese neo cards print a Pokedex number,
not a collector number, so the set is numbered by list position; 024 is its place between Dark Magcargo
(023) and Shining Charizard (025), where TCG Collector also files it.

**MEP 111-117 (7 new cards, scannable).** Masquerain, Magmortar, Enamorus, Kommo-o, Spritzee, Seel, Kyogre,
with the official pokemon.com card images (the source MEP 099/100 used). Each links to its regular
Cardmarket print (V1 or the only product); the stamped V2 (Staff Version for 111-114, Pokemon Center
Stamped for Kyogre, read on Cardmarket 30 November 2026) is linked as a version. Nearest indexed card at
most 0.92 pad cosine, so each got a pad vector and two artwork regions.

**Lycanroc trainer kit energies (12 new cards, printing alternatives).** The kit prints 13 numbered Fighting
Energies; the catalogue had #5. Added 2, 3, 6-10, 17, 20, 24, 26, 28 with their own Scrydex picture (the
source of the other kits' energies) and their own Cardmarket product: Cardmarket numbers a listing's
versions in product-id order (checked on three products read from Cardmarket earlier), so V1-V13 are
297233-297240 and 297248-297252. Each is 0.98-0.99 pad cosine to #5, so by the 0.95 look-alike rule it is a
printing alternative: image and features, no vector. A scan lands on #5 and offers the others.

## How it was built

1. `id_map.py`, `decide_merge1.py`, `new_cards.py` (local): the map, the rarities, the new rows' images,
   vectors and look-alike check.
2. `build_packages.py` (local): the pad package (ids renamed in place, MEP appended as a new retrieval
   segment) and the artwork bundle, from the served IMG2 package; the signature rows from RAR3's, checked
   to reproduce RAR3's feature signature first.
3. `features_merge1.py` (API image): the feature folder hard-linked from `20261127-rar3`; a moved card keeps
   its file under its new name (`sha256(id).npz`), Kabu and the 19 new cards are built.
4. `prepare_merge1.py` + `apply_sql.py` (1 h admin role): one transaction that clones RAR3 and renames the
   ids in `cards`, `card_embeddings` (both modes), `artwork_embeddings`, `cardmarket_products` and
   `cardmarket_url_helpers`, adds the new rows, replaces the pad and artwork manifests, renames the square
   manifest's ids and updates the import manifest. Every parent digest and aggregate was reproduced before
   any change; the final guard checks every count, checksum and that no old id is left.
5. On staging: images, artwork and features placed (hashes equal the local build).

The feature manifest's `cards` count was missed in the first build (the gate refused it); the folder was
rebuilt and the inactive candidate pointed at the corrected manifest with one guarded update.

## Phone index

Rebuilt so its ids match the new snapshot, and checked against the published index row by row:

| Folder | What |
|---|---|
| `7f80d567...` | Base, `export_index.py` on the MERGE1 snapshot export (48,881 rows). The 48,645 untouched rows are byte-identical to the old base `4c7bffc4...`; f16 starts with the old file byte for byte |
| `9c5363a9...` | Full (51,632 rows, 1,732 prints): `extend_index.py` with v4's 2,751 added rows and columns renamed, MEP 111-117 with MEP 110's column values, the 12 energies in prints.tsv. Every published row and print, renamed, is present unchanged |
| `aa23aa9d...` | Run 4 full: the published run 4 rows by card, MEP embedded with `dinov2_small_r4.onnx` (re-embedding published rows this way gives cosine 1.0) |
| `8a44d63c...`, `347edb7e...` | The served pair: `subset_index.py --exclude language` (49,372 rows) and its run 4 variant |

`export_cloud_snapshot.py` failed on the current app's 10-column `cardmarket_expansion_products`; it now
names the columns it inserts.

## Gate (1,891 photos, against RAR3's run)

Same image, code, settings, shards and lanes as RAR3 (`run_gate.sh`), scored with `score_gate.py` and the
corrected labels.

| Panel | Photos | Right first | Wrong first | Right offered |
|---|---|---|---|---|
| dev | 681 | 636 -> 636 | 3 -> 3 | 663 -> 663 |
| dev2 | 238 | 232 -> 232 | 0 -> 0 | 238 -> 238 |
| dev3 | 972 | 938 -> 938 | 0 -> 0 | 963 -> 963 |

The scorer lists 6 changed answers: each offers a moved card among its alternatives under its new id. With
the id map applied, all 1,891 answers equal RAR3's in status, first answer, suggestions, alternatives and
printing. No expected card is a moved one.

## Staging switch

Switched 1 December 2026. The release file is RAR3's with four lines changed (schema, import id,
`REFERENCE_FEATURES_DIR=/data/reference-features/20261130-merge1`,
`ARTWORK_BUNDLE_DIR=/data/artwork/20261130-merge1`); every recognition flag is unchanged.
`catalogue-release-switch.sh apply` (`RELEASE_NAME=catalogue-merge1-20261130`) recreated only the API:
healthy on `PS-CATALOGUE-EN-JA-MERGE1-20261130`, 0 restarts, every flag equal in the container.

The phone index pointers were then moved: `ACTIVE` `834fd57f...` -> `8a44d63c...` and
`ACTIVE.38ce95cc1928` `33d3a4d6...` -> `347edb7e...` (old values saved in
`/etc/scanapp-staging/catalogue-rollback/phone-index-merge1-20261130/`).

Checked through the API after the switch:

- No `pc-*` or `pooka-*` set left (462 Japanese, 221 English sets). Plasma Gale (`BW7`) 79 cards,
  Dragon Selection (`DS`) 20, Explosive Walker (`S2a`) 86, Classic decks `CLB`/`CLC`/`CLV` 34/33/34.
- `ja:BW7-001`, `ja:neo4-024`, `ja:WCS23-008`, `en:CLC-002`, `en:mep-111`, `en:mep-117` and
  `en:tk-sm-l-2` answer 200; `ja:neo4-229` and `ja:pc-plasma-gale-1` 404. MEP 111 has its image,
  V1 listing and prices.
- `/card-index/manifest` answers `8a44d63c...` and, for model `38ce95cc1928`, `347edb7e...`.

The one staging holding on a moved id (Kilowattrel, holding 721, `ja:pooka-wcs23-8`) was moved to
`ja:WCS23-008` in the product database on 1 December 2026: `print_id`, snapshot image URL and
collector number `008`, revision 1 -> 2 so the app takes it on its next sync. No watchlist, capture,
follow or Pro check row named an old id.

## Going back

```bash
CONFIG_DIR=/etc/scanapp-staging RELEASE_NAME=catalogue-merge1-20261130 PROJECT=scanapp-scanapp-z1mwj4 \
  COMPOSE_FILE=compose.dokploy.yaml bash /etc/dokploy/compose/scanapp-scanapp-z1mwj4/code/scripts/catalogue-release-switch.sh rollback
```

returns the API to RAR3. Then restore the two phone index pointers from
`/etc/scanapp-staging/catalogue-rollback/phone-index-merge1-20261130/` (`ACTIVE.before`,
`ACTIVE.38ce95cc1928.before`), each written to a `.next` file and renamed over the pointer. The app
build with the companion artwork keys removed needs MERGE1; on RAR3 those sets show without artwork.
