# Cardmarket pattern products

`api/app/cardmarket_pattern_products.csv` lists the reverse holo patterns
(Poké Ball, Master Ball, Energy, Love/Dusk/Quick/Friend Ball, Team Rocket)
that Cardmarket sells as their own products, one row per listing:
`card_id, pattern, product_id, url, image`. 2,534 listings on 1,455 cards. Each row may carry its own reviewed `label`;
otherwise the name comes from `pattern_products.LABELS`.

## Where it comes from

Cardmarket keeps the patterns in "Additionals" expansions, named only V1, V2,
V3 (for example `Prismatic-Evolutions-Additionals/Exeggcute-V2-xPRE001`).
On 24 November 2026 all nine of them were read in the owner's Chrome, in list
view, where each row carries its product id (`productRow<id>`):

Prismatic Evolutions, Black Bolt, White Flare, Ascended Heroes (English);
Pokémon Card 151, MEGA Dream ex, Terastal Festival ex, White Flare JP and
Black Bolt JP (Japanese). 1,900 listings.

## How patterns are named

Cardmarket numbers the versions the same way in every set read:

| Sets | V1 | V2 |
| --- | --- | --- |
| Ball sets (Prismatic Evolutions, Black Bolt, White Flare, JP 151, Terastal Festival, White Flare JP, Black Bolt JP) | Poké Ball | Master Ball |
| Ascended Heroes, MEGA Dream ex | Energy | the card's other pattern, from TCGdex |

Checks: in the four ball sets TCGdex covers, the V2 product sells above V1 in
363 of 364 pairs (Cardmarket price file of 24 November 2026); in White Flare
JP, Black Bolt JP and Terastal Festival in 244 of 245. Every picture checked
agreed, including the one price exception (Black Bolt 010).

TCGdex's own pattern labels are swapped for 94 of these cards (36 White
Flare, 56 JP 151, 2 Ascended Heroes), and it has no product id for 530
listings, so it is not used to name Poké Ball or Master Ball. 28 MEGA Dream ex
V2 listings have no pattern TCGdex knows; they are left unnamed.

Only number pairs with both V1 and V2 are kept: V3+ listings are other
versions (Cosmos holo, stamps), not reverse patterns.

## Pictures

`image` is the listing photo on Cardmarket's image host, which answers only
requests sent with Cardmarket as the referrer.

## MEGA Dream ex V2 listings named from photos

TCGdex gives no pattern for 28 MEGA Dream ex V2 listings. 25 were named on
24 November 2026 by comparing Cardmarket's photo with a known listing of each
pattern (Poké, Quick, Friend and Dusk Ball, Team Rocket). Ethan's Pinsir
(001), Charcadet (030) and Bouffalant (140) have no photo yet and show as
"Ball pattern": a pattern is never guessed. Cards owned by a named trainer use
the Poké Ball in 19 of 20 known cases, so Ethan's Pinsir is probably one, but
that is not confirmed.

## Stamped promos among the Additionals

Not every Additionals listing is a ball pattern. The V1 and V2 order does not
say which is which, so a listing whose price or product number looks out of
place is named from the caption on its own photo:

| Card | Listing | What it is |
|---|---|---|
| Prismatic Evolutions 026 Glaceon ex | V1 (810425) | Surprise Box stamped promo |
| Prismatic Evolutions 026 Glaceon ex | V2 (845410) | Holiday Calendar 2025 snowflake stamp |
| Prismatic Evolutions 051 Lucario ex | V1 (845429) | Set logo stamp |
| Prismatic Evolutions 051 Lucario ex | V2 (845430) | Oversized card, not tournament legal |
| Prismatic Evolutions 076 Snorlax ex | V1 (841278) | Set logo stamp |
| Prismatic Evolutions 076 Snorlax ex | V2 (841279) | Oversized card |
| Prismatic Evolutions 082 Lugia ex | V1 (841280) | Set logo stamp |
| Prismatic Evolutions 082 Lugia ex | V2 (841281) | Oversized card |
| Black Bolt 079 Air Balloon | V2 (922111) | 30th anniversary stamp |
| Black Bolt 084 Pokégear 3.0 | V2 (922116) | 30th anniversary stamp |
| White Flare 084 Hilda | V2 (922118) | 30th anniversary stamp |

Read on Cardmarket on 24 November 2026. Checked the same way and found
correct: Foongus (Black Bolt 010) and Scream Tail (Terastal Festival 071),
whose V2 is the Master Ball although it costs less than the V1. Cardmarket
also lists a third Lugia ex product (868293) that is not in the list.

## Perfect Order Additionals

Read on 29 November 2026 in the owner's Chrome, in list view: 19 listings, of
which 4 are Live code cards (left out). Each of the other 15 was named from
TCGdex's variants for its product number (`variants_detailed[].thirdParty.cardmarket`)
and checked against the caption on its own photo:

| Card | Listings |
|---|---|
| 050 Gengar | V1 Cosmos holo with GameStop stamp, V2 Cosmos holo with EB Games stamp, V3 Cosmos holo |
| 024 Aurorus, 028 Luxray | V1 set logo stamp, V2 Cosmos holo |
| 045 Tyrantrum | V1 non-holo, V2 Cosmos holo |
| 006 Serperior, 041 Landorus, 086 Growing Grass Energy, 087 Rocky Fighting Energy, 088 Telepathic Psychic Energy | Non-holo (photo caption "Non-Holo Version"; TCGdex says only "normal") |
| 084 Rosa's Encouragement | 30th anniversary stamp (not in TCGdex; from the photo) |

Telepathic Energy's address reads `xPBL088` although its listing is xPOR 088.

## The other Additionals sets

Also read on 29 November 2026: Delta Reign, Pitch Black, Chaos Rising,
Phantasmal Flames, Mega Evolution, Destined Rivals, Journey Together and 30th
Celebration (148 listings added). Cardmarket lists 18 Additionals sets; all 18
have now been read at least once.

- Named from TCGdex's variants by product number where TCGdex has them, else
  from the caption or stamp on the photo. Every non-Cosmos listing was checked
  against its photo; the photo wins where they differ (Team Rocket's Tyranitar
  V3 is a Pokémon Center stamp, not a plain holo).
- The listing's own number decides the card, not its address: Flygon V2 is
  `xPFL052` but 053, Ho-Oh `xCRI051` is 010, Gloom and Vileplume are `xPFL001`
  but 002 and 003, Moltres ex V2 and V3 are the 208 and 229 prints.
- Seven 30th Celebration listings (Eevee 117 and 118, Kangaskhan, Zeraora,
  Poké Pad, Switch, Ultra Ball) have no caption on their photo. The sellers'
  notes on each listing agree: a reverse holo with the 30th logo from the
  battle decks.
- Second pages (Destined Rivals, Journey Together) were read signed in to
  the owner's Cardmarket account; Cardmarket shows them to no one else. Two
  Journey Together Blaziken ex listings (V2, V3) are French oversized cards
  and are left out.
- Team Rocket's Zapdos V1 shows the GameStop stamp and Ethan's Magcargo
  (036) a Cosmos foil on the photo; TCGdex has neither.

## Versions found by the TCGdex audit (29 November 2026)

TCGdex lists each card's versions with their Cardmarket product numbers
(`variants_detailed[].thirdParty.cardmarket`). All 49,363 English and Japanese
cards of the phone index were compared with what staging serves: 694 versions
of 561 English cards were missing (TCGdex has 13,065 of the 26,656 Japanese
cards; none of those missed a version).

- All were found on Cardmarket's list pages in the owner's Chrome, signed in,
  100 listings a page, 30 seconds apart. TCGdex's Darkrai 136 Trick or Trade
  product (785593) is not shown on Cardmarket; the listed one is 785594.
- 62 were the card's own listing already. 36 (Jungle and Team Rocket non-holo
  prints) carry the holo print's `cardmarket_id`, already corrected in
  `cardmarket_card_products.csv`. For 26 others the address and the product
  were two different listings: 22 addresses named another version (20 Base
  Set cards pointed at Shadowless, Eevee 151 133 at its Holiday Calendar stamp,
  Morpeko V-UNION SWSH287 at the oversized card) and are moved back with
  `replace_url` in `catalogue_corrections.csv`, those versions added here;
  3 products were another version (Beldum HL 29's Gym Challenge stamp, Mew ex
  151 205's metal card, Pikachu SVP 190's Southeast Asia print) and are
  corrected in `cardmarket_card_products.csv`. The metal Mew ex is not added
  as a version: its address was not confirmed.
- 632 added. Names come from TCGdex's fields (finish, foil, stamps, size);
  World Championships deck copies are named by year and player; Base Set V2
  listings are "Shadowless", as Cardmarket's photo caption says.

Removed again on 29 November 2026: 30 listings the catalogue already links to
their card (McDonald's 25th holos, Supreme Victors League reverses, Scarlet &
Violet Energy tinsels, Beldum HL 29's Gym Challenge stamp, Pikachu SVP 225).
They had no product number in the catalogue, so the audit counted them as
missing, and staging showed them twice. Before adding a version, check that
the card's served versions do not already hold its address.

## Other numbered listings

`api/app/cardmarket_listing_labels.csv` names listings Cardmarket only numbers
(V1, V2) where the version is known: the tinsel copies of Scarlet & Violet
basic Energy 017–024, and SVP 225 Pikachu's Worlds 2025 and League winner
stamps. Those cards have no plain reverse; the tinsel copy and the winner stamp
are their own products.

Since 25 November 2026 the same file also names 1,722 more numbered listings
outside the Additionals, from Cardmarket photo captions, TCGdex checked
against the photos, and rules: see
[cardmarket-numbered-listings.md](cardmarket-numbered-listings.md).

## Checked, no change needed

- Shiny Treasure ex, VMAX Climax and VSTAR Universe (JP): the mirror reverse is
  sold under the card's own product, with reverse holo figures; Normal/Reverse
  is right.
- 30th Celebration (EN): no reverses; Cardmarket records no reverse holo sales,
  and its Additionals expansion holds code cards only.
- EX-era Darkness and Metal Energy (ex11–ex16) are special Energy Rares with a
  reverse holo; they now offer one. Holon Phantoms and Power Keepers holo basic
  Energy do not.

## Found on staging after the first deploy

- Pattern photos returned 404: Cardmarket's photo host labels its files
  `multerS3.AUTO_CONTENT_TYPE` instead of `image/jpeg`. The server now checks
  the file's first bytes.
- Japanese Terastal Festival, Black Bolt, White Flare and 28 MEGA Dream ex
  cards still offered a plain Reverse. Japanese sets with patterns print no
  plain mirror, so every Japanese card with pattern products now offers none.
