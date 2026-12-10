"""eBay graded asking prices: which listings count, and what the app is sent.

The title rules are checked against titles eBay returned on 21 November 2026.
"""

import threading
from dataclasses import replace

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import connect, init_catalog
from app.ebay import (
    Ebay, GradedCard, graded_listings, listing_is, name_from_listing, names_grade,
)
from app.routes.ebay import router

CHARIZARD = GradedCard("Charizard", "4", "PSA", "9", total=102, year=1999, set_name="Base Set")
UMBREON = GradedCard("Umbreon VMAX", "215", "PSA", "10", total=203, year=2021, set_name="Evolving Skies")
MEW_JA = GradedCard("Mew ex", "205", "PSA", "10", total=165, year=2023, japanese=True,
                    set_name="Pokemon Card 151")


_ids = iter(range(1, 10**6))


def _item(title, value, *, currency="USD", options=("FIXED_PRICE",), country="US"):
    return {
        "itemId": f"v1|{next(_ids)}|0",
        "title": title,
        "price": {"value": str(value), "currency": currency},
        "buyingOptions": list(options),
        "itemLocation": {"country": country},
        "itemWebUrl": "https://www.ebay.com/itm/1",
    }


def test_a_title_must_name_the_grader_and_the_exact_grade():
    assert names_grade("Charizard 4/102 Base Set PSA 10 GEM MINT", "PSA", "10")
    assert names_grade("charizard psa10", "PSA", "10")
    assert names_grade("Charizard PSA-9", "PSA", "9")
    assert names_grade("Charizard (PSA MINT 9) - Unlimited", "PSA", "9")
    assert names_grade("[PSA: 9] Charizard 4/102", "PSA", "9")
    assert names_grade("Pikachu CGC Gem Mint 10", "CGC", "10")
    assert names_grade("Charizard BGS 9.5 Gem", "BGS", "9.5")
    assert not names_grade("Charizard PSA 10", "PSA", "1")
    assert not names_grade("Charizard PSA 9.5", "PSA", "9")
    assert not names_grade("Charizard PSA 9", "PSA", "9.5")
    assert not names_grade("Charizard CGC 10", "PSA", "10")
    assert not names_grade("Charizard 10 HP", "PSA", "10")
    assert not names_grade("Venusaur 15/102 Light Play PSA 7+", "PSA", "7")
    # Another slab in the same title.
    assert not names_grade("[BGS 9.5] PIKACHU BASE SET PSA 10", "PSA", "10")
    assert not names_grade("Eevee 51/64 Jungle Regular CGC 9 Mint Psa 9", "PSA", "9")


def test_real_titles_of_the_card_count():
    for title in (
        "Charizard 4/102 Base Set Holo Rare 1999 English PSA 9 Cert 01462769",
        "PSA 9 1999 Pokémon TCG Base Set Charizard 4/102 Holo English",
        "Charizard (PSA MINT 9) - Unlimited - Holo - Pokemon Base Set 1999 #4/102",
    ):
        assert listing_is(title, CHARIZARD), title
    assert listing_is("UMBREON VMAX 2021 POKEMON EVOLVING SKIES 215/203 SEC RARE HOLO FA PSA 10", UMBREON)
    assert listing_is("Mew ex #205/165 Special Art Rare Pokemon Card 151 (JP) 2023 PSA 10", MEW_JA)


def test_real_titles_of_something_else_do_not():
    for title in (
        # A 2021 reprint that kept the number.
        "Pokemon 2021 Charizard 4/102 Holo Celebrations Classic Collection PSA 9",
        "PSA 9 Charizard Holo 4/102 Celebrations Classic Collection Pokemon TCG",
        # Another card that only mentions this one.
        "PSA 9 Articuno 074/070 No Charizard 4/102 Lugia 149/147 30th Anniversary BGS",
        # Other languages, another edition, another grade.
        "1999 Pokemon FRENCH Unlimited Base Set Charizard Holo 4/102 PSA 9 MINT",
        "Charizard Holo PSA 9 ITALIAN - Base Set - 4/102 - WOTC",
        "1999 Pokemon Base Set 1st Edition Charizard 4/102 PSA 9",
        "Wizards of the Coast 1999 Pokemon Base Set Charizard 4/102 Holo PSA 8",
        "Charizard 4/102 Base Set Shadowless PSA 9",
    ):
        assert not listing_is(title, CHARIZARD), title
    for title in (
        # Raw cards dressed as slabs.
        "Umbreon VMAX (Alternate Art) 215/203 SWSH07: Evolving Skies NOT PSA 10",
        "Umbreon VMAX (Alternate Art Secret) 215/203 PSA 10 WORTHY!",
        "Umbreon VMAX | 215/203 | Evolving Skies | Mint | Alt Art | PSA10 ?",
        "Pokemon Umbreon Vmax Evolving Skies 215/203 Full Alt Art PSA 10 Korean",
        "1 of 1 Signed Erica Schroeder on slab Umbreon Vmax Evolving skies 215/203 PSA 10",
        "PSA 10 Umbreon VMAX - 215/203 - Evolving Skies - Read Description",
        "PSA 10 Umbreon VMAX SEQUENTIAL Set ~ 214/203 & 215/203 Evolving Skies",
        "Umbreon V 215/203 Evolving Skies PSA 10",
    ):
        assert not listing_is(title, UMBREON), title
    # A Japanese card needs a title that says so; an English one must not.
    assert not listing_is("Pokemon 2023 Sv2a Card 151 Mew ex 205/165 Special Art Rare Holo PSA 10", MEW_JA)
    assert not listing_is("PSA 10 Mew ex 205/165 Ultra Premium Collection Metal Pokemon 151 Japanese", MEW_JA)
    english = GradedCard("Rayquaza VMAX", "218", "PSA", "9", total=203, year=2021)
    assert not listing_is("PSA 9 Rayquaza VMAX Alternate Art 218/203 Evolving Skies Japanese 2021", english)


def test_the_printing_follows_the_copy():
    reprint = GradedCard("Charizard", "4", "PSA", "10", total=102, year=2021,
                         set_name="Celebrations: Classic Collection")
    assert listing_is("PSA 10 Charizard Holo 4/102 - 2021 Pokemon Celebrations Classic Collection", reprint)
    assert not listing_is("Charizard 4/102 Base Set Holo Rare 1999 English PSA 10", reprint)
    eevee = GradedCard("Eevee", "51", "PSA", "9", total=64, year=1999, set_name="Jungle",
                       first_edition=True)
    assert listing_is("1999 Pokemon Jungle 1st Edition #51/64 Eevee PSA 9 MINT", eevee)
    assert not listing_is("Pokemon TCG Eevee 51/64 Jungle Rare PSA 9", eevee)
    reverse = GradedCard("Pikachu", "025", "CGC", "10", total=165, year=2023, reverse=True)
    assert listing_is("Pikachu Pokemon 151 25/165 Reverse Holo CGC Gem Mint 10", reverse)
    assert not listing_is("Pikachu Pokemon 151 25/165 Holo CGC Gem Mint 10", reverse)
    # A shop's stamped copy is another printing.
    bulbasaur = GradedCard("Bulbasaur", "001", "PSA", "10", total=165, year=2023, set_name="151")
    assert listing_is("Bulbasaur 001/165 Pokemon 151 PSA 10 GEM MINT", bulbasaur)
    assert not listing_is("Bulbasaur 001/165 Best Buy Exclusive 151 Pokemon PSA 10", bulbasaur)
    # CGC's Pristine 10 is a dearer slab than its Gem Mint 10.
    plain = GradedCard("Pikachu", "025", "CGC", "10", total=165, year=2023)
    assert not listing_is("Pikachu 2023 Pokemon 151 CGC PRISTINE 10 #25/165", plain)


def test_a_slab_label_title_is_matched_by_its_set():
    # The catalogue numbers this reprint 001 of 30; sellers write the "#4"
    # printed on it, and no "x/y" at all.
    classic = GradedCard("Charizard", "001", "PSA", "10", total=30, year=2026,
                         set_name="30th Classic Collection", set_code="30th-c", unique_name=True)
    label = "2026 Pokemon 30C EN-30th Celebration Classic Collection #4 Charizard PSA 10"
    assert classic.search == "Charizard 001/30 PSA 10"
    # Asked for by its set and name: the catalogue number is not on it.
    assert _asked(classic) == "Charizard 30th classic collection"
    assert listing_is(label, classic)
    # Several cards in one listing are not the card.
    base_charizard = GradedCard("Charizard", "4", "PSA", "9", total=102, year=1999,
                                set_name="Base Set", unique_name=True)
    assert not listing_is(
        "1999 Pokemon Base Set Unlimited Charizard Blastoise Venusaur PSA 9 - BIG THREE", base_charizard)
    assert not listing_is("1999 Pokemon Base Set Unlimited Charizard Holo PSA 9", base_charizard)
    assert listing_is("1999 POKEMON BASE SET UNLIMITED #4 CHARIZARD-HOLO PSA 9", base_charizard)
    # Not the 2021 reprint, nor the 1999 card.
    assert not listing_is("PSA 10 Charizard Holo 4/102 - 2021 Pokemon Celebrations Classic Collection", classic)
    assert not listing_is("Charizard 4/102 Base Set Holo Rare 1999 English PSA 10", classic)
    # A name that is not the only one in its set still needs its number.
    shared = GradedCard("Pikachu", "5", "PSA", "10", total=30, year=2026,
                        set_name="30th Classic Collection", set_code="30th-c")
    assert listing_is("2026 Pokemon 30th Celebration Classic Collection #5 Pikachu PSA 10", shared)
    assert not listing_is("2026 Pokemon 30th Celebration Classic Collection #9 Pikachu PSA 10", shared)
    # Without "x/y" the set must be named: a bare number is any card.
    lugia = GradedCard("Lugia V", "186", "PSA", "10", total=195, year=2022, set_name="Silver Tempest")
    assert listing_is("2022 POKEMON SWORD & SHIELD SILVER TEMPEST #186 LUGIA V PSA 10", lugia)
    assert not listing_is("2022 POKEMON #186 LUGIA V FULL ART PSA 10", lugia)
    # With no set total on file, "x/y" alone is not enough either.
    radiant = GradedCard("Charizard", "001", "PSA", "10", set_name="30th Classic Collection")
    assert not listing_is("PSA 10 Radiant Charizard - svF - 001/038 - Kouki Saitou", radiant)
    # A Japanese set is named by its code.
    mew = GradedCard("Mew ex", "205", "PSA", "10", total=165, year=2023, japanese=True,
                     set_name="ポケモンカード151", set_code="sv2a")
    assert _asked(mew) == "Mew ex 205 Japanese"
    assert listing_is("2023 POKEMON JAPANESE SV2A-POKEMON CARD 151 #205 MEW EX PSA 10", mew)
    # The 151 set's labels read "MEW EN-151": another card of it holds
    # every word of "Mew ex" and the number 151, but says "#185".
    mew151 = GradedCard("Mew ex", "151", "PSA", "10", total=165, year=2023,
                        set_name="151", set_code="sv03.5")
    assert listing_is("2023 POKEMON MEW EN-151 #151 MEW EX PSA 10", mew151)
    assert not listing_is("2023 POKEMON MEW EN-151 #185 ARBOK ex ULTRA RARE PSA 10", mew151)
    assert not listing_is("2023 POKEMON MEW EN 151 ULTRA RARE #192 ZAPDOS EX PSA 10", mew151)
    # No "#" at all: the bare "151" is the set, not the card's number.
    assert not listing_is("Zapdos ex Ultra Rare Pokemon Scarlet & Violet 151 MEW PSA 10 GEM MT", mew151)
    assert not listing_is("Mew ex SR Pokemon Card 151 PSA 10", mew151)
    assert listing_is("MEW EX 151/165 Double Rare RR Pokemon EN 151 S&V English 2023 PSA 10 GEM", mew151)
    # A bare number that is not a set word still counts.
    umbreon = GradedCard("Umbreon VMAX", "215", "PSA", "10", total=203, year=2021,
                         set_name="Evolving Skies", set_code="swsh7")
    assert listing_is("Umbreon VMAX 215 Evolving Skies Secret Rare Holo 2021 PSA 10 67718943", umbreon)
    # Outside the reprint sets a name alone never stands in for the number.
    arbok = GradedCard("Arbok", "24", "PSA", "10", total=165, year=2023,
                       set_name="151", set_code="sv03.5", unique_name=True)
    assert not listing_is("2023 POKEMON MEW EN-151 #185 ARBOK ex ULTRA RARE PSA 10", arbok)
    # "Base Set 2" is another set.
    base = GradedCard("Charizard", "4", "PSA", "9", total=102, year=1999, set_name="Base Set")
    assert listing_is("1999 POKEMON GAME BASE SET #4 CHARIZARD HOLO PSA 9", base)
    assert not listing_is("2000 POKEMON BASE SET 2 #4 CHARIZARD HOLO PSA 9", base)


def test_a_promo_is_found_by_its_code():
    venusaur = GradedCard("Venusaur EX", "XY28", "PSA", "10", total=211, year=2014,
                          set_name="XY Black Star Promos", set_code="xyp")
    # Never "XY28/211": promos carry no total.
    assert venusaur.search == "Venusaur EX XY28 PSA 10"
    assert _asked(venusaur) == "Venusaur EX XY28"
    for title in (
        "2014 POKEMON XY BLACK STAR PROMO #XY28 VENUSAUR EX PSA 10",
        "Venusaur EX XY28 Black Star Promo Holo PSA 10 GEM MINT",
        "Pokemon Venusaur EX XY28 PSA 10",
    ):
        assert listing_is(title, venusaur), title
    assert not listing_is("2014 POKEMON XY BLACK STAR PROMO #XY29 CHARIZARD EX PSA 10", venusaur)
    assert not listing_is("Venusaur EX XY123 Black Star Promo PSA 10", venusaur)
    assert not listing_is("Venusaur EX XY28 Jumbo Oversized Promo PSA 10", venusaur)
    # Merchandise a seller filed as a graded single card.
    jirachi = GradedCard("Jirachi", "XY67a", "PSA", "10", total=211,
                         set_name="XY Black Star Promos", set_code="xyp")
    assert listing_is("2017 POKEMON XY BLACK STAR PROMO #XY67A FULL ART/JIRACHI PSA 10", jirachi)
    assert not listing_is(
        "READ Jirachi 2017 Premium Trainer XY Collection Promo XY67a LARGE BLANKET 50x60",
        jirachi, graded=True)
    # A promo series runs for years: the title's year is not held against it.
    assert listing_is("2017 POKEMON XY BLACK STAR PROMO #XY28 FULL ART/VENUSAUR EX PSA 10", venusaur)
    # A numbered promo is named by its series and "promo".
    resort = GradedCard("Paradise Resort", "150", "PSA", "10", total=225, year=2024,
                        set_name="SVP Black Star Promos", set_code="svp")
    assert listing_is("2024 POKEMON SVP EN-SV BLACK STAR PROMO #150 PARADISE RESORT PSA 10", resort)
    assert not listing_is("2024 POKEMON SVP EN-SV BLACK STAR PROMO #151 PARADISE RESORT PSA 10", resort)
    # A trainer gallery number.
    mimikyu = GradedCard("Mimikyu V", "TG16", "PSA", "10", total=30, year=2022,
                         set_name="Brilliant Stars Trainer Gallery", set_code="swsh9tg")
    assert mimikyu.search == "Mimikyu V TG16 PSA 10"
    assert listing_is("PSA 10 Mimikyu V TG16/TG30 Pokemon Brilliant Stars Trainer Gallery", mimikyu)
    assert not listing_is("PSA 10 Mimikyu VMAX TG17/TG30 Pokemon Brilliant Stars", mimikyu)
    # A reprint set's card under the number it reprints.
    magikarp = GradedCard("Shining Magikarp", "CC010", "PSA", "10", total=25, year=2021,
                          set_name="Celebrations Classic Collection", set_code="cel25cc",
                          unique_name=True)
    assert listing_is("2021 Pokemon Celebrations Classic Collection Shining Magikarp 66/64 PSA 10", magikarp)
    assert not listing_is("2001 Pokemon Neo Revelation Shining Magikarp 66/64 PSA 10", magikarp)


def test_a_word_of_the_sets_own_name_does_not_rule_a_listing_out():
    zygarde = GradedCard("Mega Zygarde ex", "124", "PSA", "10", total=88, year=2026,
                         set_name="Perfect Order", set_code="me03")
    assert listing_is("2026 POKEMON PERFECT ORDER #124 MEGA ZYGARDE EX PSA 10", zygarde)
    assert listing_is("Mega Zygarde ex 124/088 Perfect Order SIR PSA 10 GEM MINT", zygarde)
    # "Perfect 10" and "Pristine 10" are still dearer slabs, for any set.
    cgc = GradedCard("Mega Zygarde ex", "124", "CGC", "10", total=88, year=2026,
                     set_name="Perfect Order", set_code="me03")
    assert listing_is("Mega Zygarde ex 124/088 Perfect Order CGC 10 Gem Mint", cgc)
    assert not listing_is("Mega Zygarde ex 124/088 Perfect Order CGC Perfect 10", cgc)
    assert not listing_is("Mega Zygarde ex 124/088 Perfect Order CGC Pristine 10", cgc)
    assert not listing_is("Mega Zygarde ex 124/088 Perfect Order booster box PSA 10", zygarde)


def test_a_japanese_promo_is_found_by_its_series_and_number():
    pikachu = GradedCard("Pikachu ex", "132", "PSA", "10", total=132, year=2025, japanese=True,
                         set_name="メガ プロモカード", set_code="m-p")
    assert pikachu.promo
    assert pikachu.search == "Pikachu ex 132 Japanese PSA 10"
    assert _asked(pikachu) == "Pikachu ex 132 Japanese"
    assert listing_is("2026 POKEMON JAPANESE M-P PROMO #132 PIKACHU EX PSA 10", pikachu)
    assert not listing_is("2026 POKEMON JAPANESE M-P PROMO #131 PIKACHU EX PSA 10", pikachu)
    assert not listing_is("PSA 10 Pikachu ex McDONALD'S PROMO 132/M-P Pokemon card Set of 3 Japanese", pikachu)
    eevee = GradedCard("Eevee", "196", "PSA", "8", total=288, year=2022, japanese=True,
                       set_name="スカーレット&バイオレット プロモカード", set_code="sv-p")
    assert listing_is("Pokemon TCG SV-P Promo Eevee 196/SV-P Holo JP 2024 PSA 8 Graded", eevee)
    assert listing_is("2024 POKEMON JPN SV-P PROMO LET'S START POKECA BATTLE CAMPAIGN #196 EEVEE PSA 8", eevee)
    # No number, or a grade that is only a guess.
    assert not listing_is("2024 POKEMON JAPANESE SV-P PROMO BATTLE CAMPAIGN EEVEE PSA 8", eevee)
    assert not listing_is("PSA 8 2024 Pokemon Eevee SV-P JP Promo Card #196 PSA 8 or lower", eevee)
    # A Japanese set's code says Japanese where the word is missing.
    flygon = GradedCard("Flygon GX", "098", "PSA", "10", total=95, year=2019, japanese=True,
                        set_name="オルタージェネシス", set_code="sm12")
    assert listing_is("Flygon GX SR SM12 Alter Genesis 098/095 PSA 10", flygon)
    assert not listing_is("Flygon GX SR Alter Genesis 098/095 PSA 10", flygon)


def test_more_raw_cards_other_languages_and_reverse_copies_are_left_out():
    mew = GradedCard("Mew ex", "158", "PSA", "10", total=128, year=2026,
                     set_name="30th Celebration", set_code="30th")
    assert listing_is("2026 POKEMON 30C EN-30TH CELEBRATION FUTURISTIC RARE #158 MEW EX PSA 10", mew)
    for title in (
        "Mew Ex 158/128 Futuristic Rare Pokémon TCG: 30th Celebration PSA 10 CONTENDOR",
        "Mew ex 158/128 30th Celebration Futuristic Rare NM/Mint – Strong PSA 10 Candidat",
        "Mew ex 158/128 30th Celebration PSA10 Equivalent",
    ):
        assert not listing_is(title, mew), title
    herdier = GradedCard("Herdier", "155", "PSA", "10", total=86, year=2025, set_name="White Flare")
    assert listing_is("2025 POKEMON WHT EN-WHITE FLARE ILLUSTRATION RARE #155 HERDIER PSA 10", herdier)
    assert not listing_is("Pokemon Terribark Herdier 155/086 PSA 10 DE White Flames White Flare IR", herdier)
    # A Japanese reverse holo is a "Mirror" or "Rev.Foil".
    pikachu = GradedCard("Pikachu", "014", "PSA", "9", total=71, year=2022, japanese=True,
                         set_name="ダークファンタズマ", set_code="s10a")
    assert listing_is("Pikachu C S10a 014/071 PSA 9 Japanese Pokémon", pikachu)
    assert not listing_is("PSA 9 Pikachu Mirror s10a 014/071 Pokemon Japanese", pikachu)
    assert not listing_is("PSA 9 Pikachu C 014/071 S10a Rev.Foil Dark Phantasma 2022 Pokemon Card Japanese", pikachu)
    mirror = GradedCard("Pikachu", "014", "PSA", "9", total=71, japanese=True,
                        set_name="ダークファンタズマ", set_code="s10a", reverse=True)
    assert listing_is("PSA 9 Pikachu Mirror s10a 014/071 Pokemon Japanese", mirror)
    # A number the grader does not give is not this grade.
    assert not names_grade("PSA 20 Seismitoad 105/086 Sv: Black Bolt Holo PSA 10", "PSA", "10")


def test_guessed_grades_and_dearer_slabs_are_left_out():
    zygarde = GradedCard("Mega Zygarde ex", "124", "PSA", "9", total=88, year=2026,
                         set_name="Perfect Order", set_code="me03")
    assert not listing_is(
        "Mega Zygarde EX Hyper Rare Gold Perfect Order 124/088 English (Likely PSA 9)",
        zygarde, graded=True)
    zacian = GradedCard("Zacian V", "GG48", "CGC", "10", total=70, year=2023,
                        set_name="Crown Zenith Galarian Gallery", set_code="swsh12.5gg")
    assert listing_is("Pokemon ZACIAN V Galarian Gallery Holo #GG48/GG70 Crown Zenith CGC 10 Gem Mint", zacian)
    assert not listing_is("2023 POKEMON CROWN ZENITH GALARIAN GALLERY - HOLO #GG48 ZACIAN V CGC 10 PERFECT", zacian)
    surfer = GradedCard("Surfer", "293", "CGC", "10", total=217, year=2026, set_name="Ascended Heroes")
    assert not listing_is("Surfer SIR Holo 293/217 2026 Pokemon Ascended Heroes CGC 10 Pristine BL", surfer)
    # A promo's own stamp belongs to it; a staff copy never does.
    charizard = GradedCard("Charizard", "SWSH066", "PSA", "10", total=307,
                           set_name="SWSH Black Star Promos", set_code="swshp")
    assert listing_is("2020 Pokemon TCG Charizard SWSH066 Promo Holo Prerelease PSA 10", charizard)
    assert not listing_is("2020 Pokemon TCG Charizard SWSH066 Promo Prerelease STAFF PSA 10", charizard)
    # Outside promos a stamp is another printing, wherever it comes in the title.
    plain = GradedCard("Charizard", "25", "PSA", "10", total=185, year=2020, set_name="Vivid Voltage")
    assert not listing_is("Charizard 25/185 Vivid Voltage Holo Prerelease Stamped PSA 10", plain)


def test_only_buy_it_now_listings_count_and_a_stray_cheap_one_is_left_out():
    items = [_item(f"Charizard 4/102 Base Set 1999 PSA 9 #{n}", n) for n in (3500, 3900, 4000, 4000, 4200)]
    items += [
        _item("Charizard 4/102 Base Set 1999 PSA 9", 900),
        _item("Charizard 4/102 Base Set 1999 PSA 9", 3000, options=("AUCTION",)),
        _item("Charizard 4/102 Base Set 1999 PSA 9", 3100, currency="EUR"),
        _item("Charizard 4/102 Base Set 1999 PSA 9", "free"),
    ]
    listings = graded_listings(items, CHARIZARD, currency="USD")
    # 900 is under half the middle price: a mislisting, not the market.
    assert [item["amount"] for item in listings] == [3500, 3900, 4000, 4000, 4200]


def test_a_japanese_cards_english_name_comes_from_its_cardmarket_address():
    base = "https://www.cardmarket.com/en/Pokemon/Products/Singles/Pokemon-Card-151/"
    assert name_from_listing(base + "Mew-ex-V1-sv2a205") == "Mew ex"
    assert name_from_listing(base + "Mistys-Psyduck-sv9a022?language=7") == "Mistys Psyduck"
    assert name_from_listing(base + "Pikachu") == "Pikachu"
    assert name_from_listing(None) == ""


def _reader(calls, items, *, total=None, narrower=()):
    """[items] answer a search; [total] is how many eBay says there are in
    all, and [narrower] answers the second search that a larger total asks."""
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth2/token"):
            assert request.headers["authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "token", "expires_in": 7200})
        assert request.headers["authorization"] == "Bearer token"
        assert request.headers["x-ebay-c-marketplace-id"] == "EBAY_US"
        assert "/item_summary/search" in path, "a listing is never opened"
        assert request.url.params["category_ids"] == "183454"
        assert request.url.params["filter"] == "buyingOptions:{FIXED_PRICE},conditionIds:{2750}"
        assert request.url.params["sort"] == "price" and request.url.params["limit"] == "200"
        offset = request.url.params.get("offset")
        calls.append(request.url.params["q"] + (f" @{offset}" if offset else ""))
        calls.append(request.url.params["aspect_filter"])
        asked = [call for call in calls if not call.startswith("categoryId:")]
        second = bool(narrower) and asked[-1] != asked[0]
        found = list(narrower) if second else list(items)
        return httpx.Response(200, json={
            "itemSummaries": found, "total": len(found) if second or total is None else total,
        })

    return Ebay("id", "secret", client=httpx.Client(
        base_url="https://ebay.test", transport=httpx.MockTransport(handle)))


def _asked(card: GradedCard) -> str:
    """The words of the one search a lookup of the card makes."""
    calls: list[str] = []
    _reader(calls, []).graded(card)
    assert len(calls) == 2
    return calls[0]


PIKACHU = GradedCard("Pikachu", "58", "PSA", "10", total=102, year=1999, set_name="Base Set")


def test_the_cheapest_five_are_averaged_and_asked_once_a_day():
    calls: list[str] = []
    prices = [100, 110, 120, 130, 140, 900, 1500]
    reader = _reader(calls, [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in prices])
    first = reader.graded(PIKACHU)
    assert first["average"] == 120.0
    assert first["count"] == 7
    assert [item["amount"] for item in first["listings"]] == [100, 110, 120, 130, 140]
    assert "id" not in first["listings"][0]
    assert first["observed_at"].endswith("Z")
    assert reader.graded(PIKACHU) == first
    psa10 = "categoryId:183454,Professional Grader:{Professional Sports Authenticator (PSA)},Grade:{10}"
    # One search: eBay's own grade fields, the name and the number in each
    # form sellers write it. No listing is opened.
    assert calls == ["Pikachu (58, 058)", psa10]
    reader.close()


def test_the_number_is_asked_for_as_sellers_write_it():
    assert PIKACHU.number_search == "(58, 058)"
    assert GradedCard("Charizard", "4", "PSA", "9", total=102).number_search == "(4, 004)"
    assert GradedCard("Pikachu", "085", "PSA", "10").number_search == "(085, 85)"
    assert GradedCard("Umbreon VMAX", "215", "PSA", "10", total=203).number_search == "215"
    assert GradedCard("Pikachu", "XY28", "PSA", "10").number_search == "XY28"


def test_a_second_narrower_search_only_when_ebay_holds_more_than_a_page():
    calls: list[str] = []
    cheap = [_item(f"Charizard 4/102 Celebrations PSA 9 #{n}", n) for n in range(1, 4)]
    real = [_item(f"Charizard 4/102 Base Set Holo PSA 9 #{n}", n) for n in (900, 1000)]
    reader = _reader(calls, cheap, total=636, narrower=real)
    answer = reader.graded(CHARIZARD)
    # Too many for two pages: the second names the set's total or the set.
    assert [call for call in calls if not call.startswith("categoryId:")] == [
        "Charizard (4, 004)", "Charizard (4, 004) (102, base)",
    ]
    assert answer["average"] == 950.0 and answer["count"] == 2
    reader.close()
    # Two pages hold them all: the second is the next page.
    calls = []
    _reader(calls, cheap, total=300, narrower=real).graded(CHARIZARD)
    assert calls[::2] == ["Charizard (4, 004)", "Charizard (4, 004) @200"]
    # A page holds them all: one search.
    calls = []
    _reader(calls, cheap, total=3).graded(CHARIZARD)
    assert calls[::2] == ["Charizard (4, 004)"]
    # A promo has no total to narrow by: its series' name does it.
    calls = []
    promo = GradedCard("Pikachu with Grey Felt Hat", "085", "PSA", "10", set_name="SVP Black Star Promos")
    _reader(calls, [], total=500).graded(promo)
    assert calls[2] == "Pikachu with Grey Felt Hat (085, 85) svp"
    # A reprint set's cards carry the old number: the set's name finds them.
    calls = []
    classic = GradedCard("Charizard", "4", "PSA", "10", total=102, set_name="Celebrations: Classic Collection",
                         set_code="cel25c", unique_name=True)
    _reader(calls, []).graded(classic)
    assert calls[0] == "Charizard celebration classic collection"


def test_one_dear_listing_does_not_move_the_price():
    prices = [680, 750, 775, 800, 2999]
    reader = _reader([], [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in prices])
    # The middle of the five, where their mean would be 1,200.80.
    assert reader.graded(PIKACHU)["average"] == 775.0
    reader.close()


def test_an_answer_stands_a_day_for_everyone_and_survives_a_restart(tmp_path):
    found = [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in (100, 110, 120)]

    def reader(calls):
        return Ebay("id", "secret", path=tmp_path / "ebay.sqlite", client=httpx.Client(
            base_url="https://ebay.test",
            transport=httpx.MockTransport(lambda request: (
                calls.append(request.url.path),
                httpx.Response(200, json=(
                    {"access_token": "token", "expires_in": 7200}
                    if request.url.path.endswith("/token")
                    else {"itemSummaries": found} if "search" in request.url.path else {}
                )),
            )[1]),
        ))

    first_calls: list[str] = []
    first = reader(first_calls)
    # Nothing held yet: the cache alone has no answer, and eBay is not asked.
    assert first.kept(PIKACHU) is None and first_calls == []
    answer = first.graded(PIKACHU)
    assert answer["average"] == 110.0 and first_calls
    assert first.kept(PIKACHU) == answer
    first.close()

    # Another server process, another collector: read from disk, no eBay call.
    second_calls: list[str] = []
    second = reader(second_calls)
    assert second.kept(PIKACHU) == answer
    assert second.graded(PIKACHU) == answer and second_calls == []
    # Another grade of the same card is another question.
    other = GradedCard("Pikachu", "58", "PSA", "9", total=102, year=1999, set_name="Base Set")
    assert second.kept(other) is None
    # After a day it is asked again.
    second.reuse_s = 0
    assert second.kept(PIKACHU) is None
    second.close()


def test_ebays_own_grade_stands_in_for_a_title_that_does_not_say_it():
    catalogue = "Pikachu 58/102 Base Set Holo"
    assert not listing_is(catalogue, PIKACHU)
    assert listing_is(catalogue, PIKACHU, graded=True)
    # Still not another slab, card or language.
    assert not listing_is("Pikachu 58/102 Base Set Holo BGS 9.5", PIKACHU, graded=True)
    assert not listing_is("Pikachu 58/102 Base Set PSA 9", PIKACHU, graded=True)
    assert not listing_is("Pikachu 60/64 Jungle Holo", PIKACHU, graded=True)
    reader = _reader([], [
        _item(catalogue, 100), _item(catalogue, 200), _item("Pikachu 58/102 Base Set PSA 10", 300),
        _item("Raichu 14/102 Base Set", 5),
    ])
    answer = reader.graded(PIKACHU)
    assert [item["amount"] for item in answer["listings"]] == [100, 200, 300]
    assert answer["average"] == 200.0
    reader.close()


def test_a_tag_team_card_is_not_another_graders_slab():
    gengar = GradedCard("Gengar Mimikyu GX", "103", "PSA", "10", total=95, year=2019, japanese=True,
                        set_name="タッグボルト", set_code="sm9")
    # Staging found 87 listings of this card on 25 November 2026 and kept none.
    assert listing_is("Gengar & Mimikyu GX 103/095 Tag Bolt SR Japanese PSA 10", gengar)
    assert listing_is("2019 POKEMON JAPANESE SM9 TAG BOLT #103 GENGAR & MIMIKYU GX PSA 10", gengar)
    zekrom = GradedCard("Pikachu & Zekrom-GX", "162", "PSA", "10", total=181, year=2019, set_name="Team Up")
    assert listing_is("Pikachu & Zekrom GX 162/181 Tag Team Team Up PSA 10", zekrom)
    # A real TAG slab still is one.
    assert not listing_is("Pikachu & Zekrom GX 162/181 Tag Team Team Up TAG 10", zekrom, graded=True)
    assert not listing_is("Pikachu & Zekrom GX 162/181 Team Up PSA 10 TAG 9", zekrom)


def test_every_grader_the_app_offers_has_ebays_name():
    from app.ebay import GRADER_NAMES, GRADERS

    assert set(GRADER_NAMES) == set(GRADERS)
    calls: list[str] = []
    card = GradedCard("Pikachu", "58", "TAG", "9.5", total=102, set_name="Base Set")
    reader = _reader(calls, [])
    reader.graded(card)
    assert "categoryId:183454,Professional Grader:{Technical Authentication & Grading (TAG)},Grade:{9.5}" in calls
    reader.close()


def test_two_listings_are_a_price_and_one_is_only_listed():
    two = _reader([], [_item("Pikachu 58/102 PSA 10", 100), _item("Pikachu 58/102 PSA 10", 120)])
    answer = two.graded(PIKACHU)
    assert answer["average"] == 110.0 and answer["count"] == 2
    two.close()
    one = _reader([], [_item("Pikachu 58/102 PSA 10", 100)])
    answer = one.graded(PIKACHU)
    # One seller's price is shown as a listing, never used as the value.
    assert answer["average"] is None and [item["amount"] for item in answer["listings"]] == [100]
    one.close()


def test_the_route_builds_the_search_from_the_catalogue_card(tmp_path):
    calls: list[str] = []
    catalog = connect(tmp_path / "catalog.sqlite")
    init_catalog(catalog)
    for values in (
        {"id": "en:base1-58", "name": "Pikachu", "language": "en", "set_id": "base1",
         "set_name": "Base Set", "collector_number": "58"},
        {"id": "ja:SV2a-205", "name": "ミュウex", "language": "ja", "set_id": "SV2a",
         "set_name": "Pokemon Card 151", "collector_number": "205",
         "cardmarket_url": "https://www.cardmarket.com/en/Pokemon/Products/Singles/Pokemon-Card-151/Mew-ex-V1-sv2a205"},
        {"id": "de:x-1", "name": "Pikachu", "language": "de", "set_id": "x",
         "set_name": "X", "collector_number": "1"},
    ):
        values.update({
            row[1]: "" for row in catalog.execute("PRAGMA table_info(cards)")
            if row[3] and row[4] is None and row[1] not in values
        })
        catalog.execute(
            f"INSERT INTO cards ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
            list(values.values()),
        )
    catalog.execute("INSERT INTO set_totals VALUES ('en', 'base1', 102, '')")
    catalog.execute("INSERT INTO set_releases (language, set_id, release_date, fetched_at) VALUES ('en', 'base1', '1999-01-09', '')")
    catalog.execute("INSERT INTO set_totals VALUES ('ja', 'SV2a', 165, '')")
    catalog.commit()

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.dbs = type("Dbs", (), {"catalog": catalog})()
    app.state.ebay = _reader(calls, [
        _item(f"1999 Pokemon Base Set Pikachu 58/102 PSA 10 #{n}", n) for n in (10, 20, 30)
    ] + [_item("2021 Pikachu 58/102 Celebrations PSA 10", 1)])
    client = TestClient(app)
    ask = lambda **params: client.get("/api/v1/ebay/graded", params=params)  # noqa: E731

    body = ask(card_id="en:base1-58", grader="psa", grade="10").json()
    assert body["enabled"] is True and body["average"] == 20.0 and len(body["listings"]) == 3
    assert "Pikachu (58, 058)" in calls
    ask(card_id="ja:SV2a-205", grader="PSA", grade="10")
    assert "Mew ex 205 Japanese" in calls
    # No eBay search for a language sellers do not title reliably.
    before = len(calls)
    assert ask(card_id="de:x-1", grader="PSA", grade="10").json() == {
        "enabled": True, "average": None, "average_eur": None, "currency": "USD", "count": 0,
        "listings": [], "auctions": [], "limited": False, "observed_at": None,
        "change_percent": None, "change_days": None,
    }
    assert len(calls) == before
    assert ask(card_id="en:base1-58", grader="XYZ", grade="10").status_code == 422
    assert ask(card_id="en:base1-58", grader="PSA", grade="11").status_code == 422
    assert ask(card_id="nope", grader="PSA", grade="10").status_code == 404

    # The cache alone: the card just asked about is there, another is not,
    # and eBay is not asked for it.
    held = ask(card_id="en:base1-58", grader="PSA", grade="10", cached_only="true").json()
    assert held["average"] == 20.0
    before = len(calls)
    miss = ask(card_id="en:base1-58", grader="PSA", grade="9", cached_only="true").json()
    assert miss["enabled"] is True and miss["average"] is None and miss["listings"] == []
    assert held["average_eur"] is None  # no rate without a bank to ask
    assert len(calls) == before

    app.state.ebay = None
    assert ask(card_id="en:base1-58", grader="PSA", grade="10").json()["enabled"] is False


def test_dollars_become_euros_at_the_banks_rate(tmp_path):
    from app.fx import EuroRate

    asked: list[str] = []
    xml = "<Cube time='2026-11-20'><Cube currency='USD' rate='1.2500'/><Cube currency='JPY' rate='160'/></Cube>"

    def bank(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=xml)

    rate = EuroRate(tmp_path / "fx.json", client=httpx.Client(transport=httpx.MockTransport(bank)))
    assert rate.usd_to_eur(100) == 80.0 and rate.day == "2026-11-20"
    assert rate.usd_to_eur(None) is None
    assert rate.usd_to_eur(50) == 40.0 and len(asked) == 1
    rate.close()
    # After a restart with the bank unreachable, the last rate still serves.
    down = EuroRate(tmp_path / "fx.json", client=httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))))
    assert down.usd_to_eur(100) == 80.0
    down.close()
    never = EuroRate(tmp_path / "none.json", client=httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(503))))
    assert never.usd_to_eur(100) is None
    never.close()


def test_a_collections_graded_copies_are_valued_from_what_is_held(tmp_path):
    from app.fx import EuroRate

    catalog = connect(tmp_path / "catalog.sqlite")
    init_catalog(catalog)
    values = {"id": "en:base1-58", "name": "Pikachu", "language": "en", "set_id": "base1",
              "set_name": "Base Set", "collector_number": "58"}
    values.update({
        row[1]: "" for row in catalog.execute("PRAGMA table_info(cards)")
        if row[3] and row[4] is None and row[1] not in values
    })
    catalog.execute(
        f"INSERT INTO cards ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
        list(values.values()),
    )
    catalog.commit()
    calls: list[str] = []
    reader = _reader(calls, [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in (100, 120)])
    reader.background_daily = reader.asked_daily = 0  # nothing is fetched behind the test's back
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.dbs = type("Dbs", (), {"catalog": catalog})()
    app.state.ebay = reader
    app.state.fx = EuroRate(client=httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text="<Cube currency='USD' rate='1.2500'/>"))))
    client = TestClient(app)
    copies = [
        {"card_id": "en:base1-58", "grader": "PSA", "grade": "10"},
        {"card_id": "en:base1-58", "grader": "PSA", "grade": "9"},
        {"card_id": "nope", "grader": "PSA", "grade": "10"},
        {"card_id": "en:base1-58", "grader": "XYZ", "grade": "10"},
    ]
    ask = lambda: client.post("/api/v1/ebay/graded/values", json={"copies": copies}).json()  # noqa: E731

    # Nothing held: no values, and eBay was not asked while answering.
    before = ask()
    assert before["enabled"] is True and [v["value_eur"] for v in before["values"]] == [None] * 4
    assert calls == []
    # Once someone has looked at the PSA 10, the collection is valued from it.
    looked = client.get(
        "/api/v1/ebay/graded", params={"card_id": "en:base1-58", "grader": "PSA", "grade": "10"}
    ).json()
    after = ask()["values"]
    assert after[0]["value_eur"] == 88.0 and after[0]["average"] == 110.0 and after[0]["count"] == 2
    # Each value says when eBay was read: the read's own time, not this request's.
    assert looked["observed_at"].endswith("Z")
    assert after[0]["observed_at"] == looked["observed_at"]
    assert [v["value_eur"] for v in after[1:]] == [None, None, None]
    # An answer past its day still values the collection, rather than nothing.
    reader.reuse_s = 0
    assert ask()["values"][0]["value_eur"] == 88.0
    reader.close()


def test_the_price_move_needs_a_week_of_history_and_held_slabs_are_read_daily():
    from datetime import datetime, timedelta, timezone

    calls: list[str] = []
    reader = _reader(calls, [_item(f"Charizard 4/102 Base Set PSA 9 #{n}", n) for n in (100, 120)])
    reader.background_daily = reader.asked_daily = 0
    # Today's price alone is no move.
    assert reader.graded(CHARIZARD)["average"] == 110.0
    assert reader.change(CHARIZARD) is None
    today = datetime.now(timezone.utc).date()

    def earlier(days: int, average: float) -> None:
        reader._store.execute(
            "INSERT OR REPLACE INTO history VALUES (?, ?, ?)",
            (repr(CHARIZARD), (today - timedelta(days=days)).isoformat(), average),
        )

    # Three days back is too short a time to call a move.
    earlier(3, 90.0)
    assert reader.change(CHARIZARD) is None
    # The oldest price in the last 30 days is what today's is set against;
    # one older than that is not.
    earlier(20, 100.0)
    earlier(60, 10.0)
    assert reader.change(CHARIZARD) == {"percent": 10.0, "days": 20}
    assert reader.change(UMBREON) is None

    # A slab a collection holds is queued again once its price is a day old.
    reader.own(CHARIZARD)
    assert reader.refresh_owned() == 0
    reader.reuse_s = 0
    assert reader.refresh_owned() == 1
    reader.close()


SPRITZEE = GradedCard("Spritzee", "038", "CGC", "10", total=131, year=2025,
                      set_name="Prismatic Evolutions")
SPRITZEE_MASTER = GradedCard("Spritzee", "038", "CGC", "10", total=131, year=2025,
                             set_name="Prismatic Evolutions", pattern="masterball")


def test_a_pattern_copy_is_its_own_card_on_ebay():
    master = "CGC 10 Spritzee 038/131 Master Ball Reverse Holo Prismatic Evolutions 2025"
    poke = "2025 Pokemon Prismatic Evolutions Spritzee 038/131 Poke Ball CGC 10"
    plain = "2025 Pokemon Prismatic Evolutions Spritzee 038/131 CGC 10 Gem Mint"
    # The Master Ball copy: its own listings, with or without "reverse holo".
    assert listing_is(master, SPRITZEE_MASTER)
    assert listing_is("Spritzee 038/131 Masterball Prismatic Evolutions CGC 10", SPRITZEE_MASTER)
    assert not listing_is(poke, SPRITZEE_MASTER)
    assert not listing_is(plain, SPRITZEE_MASTER)
    assert not listing_is(
        "Spritzee 038/131 Poke Ball & Master Ball Prismatic Evolutions CGC 10", SPRITZEE_MASTER)
    # The plain copy never takes a pattern's listing.
    assert listing_is(plain, SPRITZEE)
    assert not listing_is(master, SPRITZEE) and not listing_is(poke, SPRITZEE)
    # It is asked for by name.
    assert SPRITZEE_MASTER.search == "Spritzee Master Ball 038/131 CGC 10"
    assert SPRITZEE.search == "Spritzee 038/131 CGC 10"
    # CGC's Pristine 10 stays out of a plain "10", as before: the dearer slab.
    assert not listing_is(master + " Pristine 10", SPRITZEE_MASTER)


def test_what_is_held_for_a_copy_without_a_pattern_keeps_its_key():
    assert repr(CHARIZARD) == (
        "GradedCard(name='Charizard', number='4', grader='PSA', grade='9', total=102, "
        "year=1999, japanese=False, reverse=False, first_edition=None, set_name='Base Set', "
        "set_code='', unique_name=False)"
    )
    assert repr(SPRITZEE_MASTER).endswith("unique_name=False, pattern='masterball')")
    assert repr(SPRITZEE_MASTER) != repr(SPRITZEE)


def test_the_route_asks_for_the_version_the_collector_chose(tmp_path):
    from app.pattern_products import SCHEMA

    own = "https://www.cardmarket.com/en/Pokemon/Products/Singles/Prismatic-Evolutions/Spritzee-PRE038"
    extra = "https://www.cardmarket.com/en/Pokemon/Products/Singles/Prismatic-Evolutions-Additionals/Spritzee-{}-xPRE038"
    calls: list[str] = []
    catalog = connect(tmp_path / "catalog.sqlite")
    init_catalog(catalog)
    values = {"id": "en:sv08.5-038", "name": "Spritzee", "language": "en", "set_id": "sv08.5",
              "set_name": "Prismatic Evolutions", "collector_number": "038", "cardmarket_url": own}
    values.update({
        row[1]: "" for row in catalog.execute("PRAGMA table_info(cards)")
        if row[3] and row[4] is None and row[1] not in values
    })
    catalog.execute(
        f"INSERT INTO cards ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
        list(values.values()),
    )
    catalog.execute("INSERT INTO set_totals VALUES ('en', 'sv08.5', 131, '')")
    catalog.executescript(SCHEMA)
    catalog.executemany(
        "INSERT INTO cardmarket_pattern_products (product_id, card_id, pattern, url, image)"
        " VALUES (?, 'en:sv08.5-038', ?, ?, '')",
        [(1, "pokeball", extra.format("V1")), (2, "masterball", extra.format("V2")),
         (3, "surprise-box-stamp", extra.format("V3"))],
    )
    catalog.commit()
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.dbs = type("Dbs", (), {"catalog": catalog})()
    reader = _reader(calls, [
        _item(f"Spritzee 038/131 Master Ball Reverse Holo Prismatic Evolutions CGC 10 #{n}", n)
        for n in (40, 50, 60)
    ] + [_item(f"Spritzee 038/131 Prismatic Evolutions CGC 10 #{n}", n) for n in (4, 5, 6)])
    app.state.ebay = reader
    client = TestClient(app)
    ask = lambda **params: client.get(  # noqa: E731
        "/api/v1/ebay/graded", params={"card_id": "en:sv08.5-038", "grader": "CGC", "grade": "10", **params}
    ).json()

    master = ask(listing=extra.format("V2") + "?language=1", reverse="true")
    assert master["average"] == 50.0
    assert "Spritzee Master Ball (038, 38)" in calls
    # The card's own listing, or none, is the plain card as before.
    assert ask(listing=own)["average"] == 5.0 and ask()["average"] == 5.0
    # A version with no settled wording on eBay is not priced as the plain card.
    before = len(calls)
    stamp = ask(listing=extra.format("V3"))
    assert stamp["enabled"] is True and stamp["average"] is None and stamp["listings"] == []
    assert len(calls) == before
    # A collection's Master Ball slab is valued from the Master Ball answer.
    values = client.post("/api/v1/ebay/graded/values", json={"copies": [
        {"card_id": "en:sv08.5-038", "grader": "CGC", "grade": "10", "listing": extra.format("V2")},
        {"card_id": "en:sv08.5-038", "grader": "CGC", "grade": "10"},
    ]}).json()["values"]
    assert [value["average"] for value in values] == [50.0, 5.0]
    reader.close()


SPRITZEE_PRISTINE = GradedCard("Spritzee", "038", "CGC", "P10", total=131, year=2025,
                               set_name="Prismatic Evolutions", pattern="masterball")


def test_a_cgc_pristine_10_is_its_own_grade():
    reported = "CGC 10 Spritzee 038/131 Master Ball Reverse Holo Prismatic Evolutions 2025 Pristine 10"
    gem = "CGC 10 Gem Mint Spritzee 038/131 Master Ball Reverse Holo Prismatic Evolutions 2025"
    # The listing a collector reported: a Master Ball in Pristine 10.
    assert listing_is(reported, SPRITZEE_PRISTINE)
    assert listing_is("Spritzee 038/131 Master Ball Prismatic Evolutions CGC PRISTINE 10", SPRITZEE_PRISTINE)
    assert listing_is("Spritzee 038/131 Master Ball Prismatic Evolutions CGC Perfect 10", SPRITZEE_PRISTINE)
    # eBay's own grade field reads 10 for both: without the word it is the Gem Mint.
    assert not listing_is(gem, SPRITZEE_PRISTINE)
    assert not listing_is(gem, SPRITZEE_PRISTINE, graded=True)
    assert listing_is(reported, SPRITZEE_PRISTINE, graded=True)
    assert not listing_is(reported.replace("CGC 10", "CGC 9.5"), SPRITZEE_PRISTINE)
    assert not listing_is(reported.replace("CGC", "PSA"), SPRITZEE_PRISTINE)
    # The Gem Mint 10 keeps leaving the dearer slab out.
    assert listing_is(gem, SPRITZEE_MASTER)
    assert not listing_is(reported, SPRITZEE_MASTER)
    # A set's own name is not the grade: "Perfect Order".
    ordered = GradedCard("Spritzee", "038", "CGC", "P10", total=131, set_name="Perfect Order")
    assert not listing_is("CGC 10 Gem Mint Spritzee 038/131 Perfect Order", ordered)
    assert not listing_is("Spritzee 038/131 Perfect Order", ordered, graded=True)
    assert listing_is("CGC Pristine 10 Spritzee 038/131 Perfect Order", ordered)
    assert listing_is("CGC 10 PERFECT Spritzee 038/131 Perfect Order", ordered)
    assert not listing_is("CGC 10 PERFECT Spritzee 038/131 Perfect Order", replace(ordered, grade="10"))
    # Asked for by name, and kept apart from the 10.
    assert SPRITZEE_PRISTINE.search == "Spritzee Master Ball 038/131 CGC Pristine 10"
    assert SPRITZEE_PRISTINE.grade_number == "10"
    assert repr(SPRITZEE_PRISTINE) != repr(SPRITZEE_MASTER)
    # eBay's grade field says 10 for it; the search asks for the word.
    calls: list[str] = []
    _reader(calls, []).graded(SPRITZEE_PRISTINE)
    assert calls == ["Spritzee Master Ball (038, 38) (Pristine, Perfect)",
                     "categoryId:183454,Professional Grader:{Certified Guaranty Company (CGC)},Grade:{10}"]


def test_only_cgc_has_a_pristine_10():
    from app.routes.ebay import _grade_known

    assert _grade_known("CGC", "P10") and _grade_known("CGC", "10") and _grade_known("PSA", "10")
    assert not _grade_known("PSA", "P10") and not _grade_known("BGS", "P10")
    assert not _grade_known("CGC", "P9") and not _grade_known("XYZ", "10")


def test_real_listings_the_rules_used_to_turn_away():
    """Titles from eBay's live listings on 26 November 2026, each the card in
    its grade, that an earlier version of the rules left out."""
    gengar = GradedCard("Gengar Mimikyu GX", "103", "PSA", "10", total=95, year=2019, japanese=True,
                        set_name="タッグボルト", set_code="sm9")
    # "TAG" as a word of the title, not a grade: no TAG slab.
    assert listing_is("PSA 10 2018 GENGAR & MIMIKYU GX 103/095 TAG BOLT-FA POKEMON JAPANESE SUN & MOON TAG", gengar)
    assert listing_is("[Pokémon] - Gengar & Mimikyu GX Tag Bolt Japanese 103/095 SR - PSA 10 Tag", gengar)
    assert not listing_is("Gengar & Mimikyu GX 103/095 Japanese TAG 10 PSA 10", gengar)
    umbreon_bgs = GradedCard("Umbreon VMAX", "215", "BGS", "9.5", total=203, year=2021,
                             set_name="Evolving Skies", set_code="swsh7")
    # Beckett is BGS.
    assert listing_is("POKEMON BECKETT BGS 9.5 UMBREON VMAX Alternate ALT ART 215/203 EVOLVING SKIES", umbreon_bgs)
    assert not listing_is("POKEMON BECKETT 9.5 UMBREON VMAX 215/203 EVOLVING SKIES PSA 10", UMBREON)
    # "GEM MNT" is PSA's label wording, not the grader MNT.
    assert listing_is("2021 Pokémon UMBREON VMAX Alt Art PSA 10 GEM MNT SWSH EVOLVING SKIES 215/203", UMBREON)
    assert not listing_is("Umbreon VMAX 215/203 Evolving Skies MNT 10 PSA 10", UMBREON)
    # A promo series is named by "promo" alone.
    felt = GradedCard("Pikachu with Grey Felt Hat", "085", "PSA", "10", year=2023,
                      set_name="SVP Black Star Promos", set_code="svp")
    assert listing_is("PSA 10 Pikachu with Grey Felt Hat 085 Black Star Promo Holo English 2023", felt)
    assert listing_is("Pokémon Pikachu with Grey Felt Hat Promo 085  PSA 10 Gem Mint", felt)
    assert not listing_is("Pokémon Pikachu with Grey Felt Hat Promo 086 PSA 10 Gem Mint", felt)
    # Its PSA label names neither: the long name is the card.
    assert listing_is("2023 POKEMON X VAN GOGH #085 PIKACHU WITH GREY FELT HAT PSA 10", felt)
    assert not listing_is("2023 POKEMON X VAN GOGH #086 PIKACHU WITH GREY FELT HAT PSA 10", felt)
    # A short name is not: "#132 PIKACHU EX" could be any series' promo.
    pikachu = GradedCard("Pikachu ex", "132", "PSA", "10", total=132, japanese=True,
                         set_name="メガ プロモカード", set_code="m-p")
    assert not listing_is("2026 POKEMON JAPANESE #132 PIKACHU EX PSA 10", pikachu)
    # Non-Shadowless is the unlimited card.
    assert listing_is("PSA 9 CHARIZARD 1999 Pokemon Base Unlimited #4/102 Holo Non-Shadowless Rare MINT", CHARIZARD)
    assert not listing_is("PSA 9 CHARIZARD 1999 Pokemon Base Set #4/102 Holo Shadowless Rare MINT", CHARIZARD)
    # PSA labels Base Set "POKEMON GAME", and the narrower search asks for it.
    base = replace(CHARIZARD, set_code="base1")
    assert listing_is("1999 POKEMON GAME #4 CHARIZARD-HOLO PSA 9", base)
    assert not listing_is("1999 POKEMON GAME #5 CHARIZARD-HOLO PSA 9", base)
    assert not listing_is("2000 POKEMON GAME BASE SET 2 #4 CHARIZARD-HOLO PSA 9", base)
    calls: list[str] = []
    _reader(calls, [], total=900).graded(base)
    assert calls[2] == "Charizard (4, 004) (102, base, game)"
    # PSA labels the 151 set "MEW EN".
    zard = GradedCard("Charizard ex", "199", "PSA", "10", total=165, year=2023, set_name="151", set_code="sv03.5")
    assert listing_is("Pokemon Charizard ex #199 2023 Mew EN Special Illustration Rare Holo PSA 10", zard)
    assert not listing_is("Pokemon Charizard ex #185 2023 Mew EN Special Illustration Rare Holo PSA 10", zard)


def test_answers_stand_six_hours_by_default_and_the_window_is_a_setting(tmp_path, monkeypatch):
    """eBay's API License Agreement: listing data shown is at most six hours
    older than eBay's. The window is EBAY_REUSE_MINUTES."""
    import json
    import time

    from app.config import Settings
    from app.ebay import from_settings

    monkeypatch.delenv("EBAY_REUSE_MINUTES", raising=False)
    settings = Settings(_env_file=None, ebay_client_id="id", ebay_client_secret="secret",
                        data_dir=tmp_path)
    assert settings.ebay_reuse_minutes == 360
    reader = from_settings(settings)
    assert reader.reuse_s == 6 * 3600
    reader.close()
    monkeypatch.setenv("EBAY_REUSE_MINUTES", "90")
    overridden = Settings(_env_file=None, ebay_client_id="id", ebay_client_secret="secret",
                          data_dir=tmp_path)
    assert overridden.ebay_reuse_minutes == 90
    reader = from_settings(overridden)
    assert reader.reuse_s == 90 * 60
    reader.close()
    assert Ebay("id", "secret").reuse_s == 6 * 3600

    calls: list[str] = []
    reader = _reader(calls, [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in (100, 120)])
    held = {"enabled": True, "average": 50.0, "currency": "USD", "count": 2, "listings": [],
            "observed_at": "2026-11-26T06:00:00Z"}

    def hold(age_s: float) -> None:
        with reader._store:
            reader._store.execute(
                "INSERT OR REPLACE INTO answers VALUES (?, ?, ?)",
                (repr(PIKACHU), time.time() - age_s, json.dumps(held)),
            )

    # Five hours old: reused as it is, with the time eBay was read.
    hold(5 * 3600)
    assert reader.graded(PIKACHU) == held and calls == []
    # Seven hours old: past the window, so eBay is asked again.
    hold(7 * 3600)
    fresh = reader.graded(PIKACHU)
    assert calls and fresh["average"] == 110.0
    assert fresh["observed_at"] != held["observed_at"]
    # A shorter window from the setting: the same five-hour answer is stale.
    calls.clear()
    reader.reuse_s = 4 * 3600
    hold(5 * 3600)
    assert reader.graded(PIKACHU)["average"] == 110.0 and calls
    reader.close()


BLASTOISE = GradedCard("Blastoise", "2", "PSA", "10", total=102, year=1999, set_name="Base Set")
BLASTOISE_SHADOWLESS = replace(BLASTOISE, pattern="shadowless")


def test_a_shadowless_copy_is_priced_from_shadowless_listings():
    shadowless = "Pokemon Card PSA 10 Blastoise 2/102 Base Set Shadowless Holo GEM MT"
    unlimited = "1999 Pokemon Base Set Blastoise 2/102 Holo PSA 10 GEM MINT"
    first = "1999 Pokemon Base Set 1st Edition Blastoise 2/102 Shadowless PSA 10"
    reprint = "PSA 10 Blastoise #2/102 Celebrations Holo Pokemon Shadowless"
    # The Shadowless copy takes Shadowless listings only.
    assert listing_is(shadowless, BLASTOISE_SHADOWLESS)
    assert listing_is(shadowless.replace("Shadowless", "Shadow-less"), BLASTOISE_SHADOWLESS)
    assert not listing_is(unlimited, BLASTOISE_SHADOWLESS)
    assert not listing_is(first, BLASTOISE_SHADOWLESS)
    assert not listing_is(reprint, BLASTOISE_SHADOWLESS)
    # "Non-Shadowless" is the Unlimited print.
    assert not listing_is(
        "Blastoise 2/102 Base Set Non-Shadowless PSA 10", BLASTOISE_SHADOWLESS)
    assert listing_is("Blastoise 2/102 Base Set Non-Shadowless PSA 10", BLASTOISE)
    # The Unlimited copy never takes a Shadowless listing.
    assert listing_is(unlimited, BLASTOISE)
    assert not listing_is(shadowless, BLASTOISE)
    # It is asked for by name.
    assert BLASTOISE_SHADOWLESS.titled == "Blastoise Shadowless"


def test_slabs_a_collector_waits_for_are_read_before_the_daily_rereads():
    calls: list[str] = []
    reader = _reader(calls, [_item(f"Charizard 4/102 Base Set PSA 9 #{n}", n) for n in (100, 120)])
    # Hold the reading back while both queues fill.
    with reader._lock:
        reader._filler = threading.current_thread()
    reader.want(UMBREON, waiting=False)
    reader.want(CHARIZARD)
    reader.want(MEW_JA, waiting=False)
    with reader._lock:
        order = [reader._next()[0] for _ in range(3)]
        assert reader._next() is None
    assert order == [CHARIZARD, UMBREON, MEW_JA]
    reader.close()


def test_the_allowance_counts_real_searches_and_keeps_the_queue():
    calls: list[str] = []
    reader = _reader(calls, [_item(f"Charizard 4/102 Base Set PSA 9 #{n}", n) for n in (100, 120)])
    reader.graded(CHARIZARD)  # held and fresh
    searched = len(calls)
    reader.background_daily = 1
    with reader._lock:
        reader._filler = threading.current_thread()
    reader.want(CHARIZARD, waiting=False)
    reader.want(UMBREON, waiting=False)
    with reader._lock:
        reader._filler = None
    reader._fill()
    # The fresh Charizard cost nothing; Umbreon took the one search allowed.
    assert len(reader._filled) == 1 and len(calls) > searched
    # Out of today's allowance, a reread waits in the queue, not dropped.
    def queue(card, waiting):
        with reader._lock:
            reader._filler = threading.current_thread()
        reader.want(card, waiting=waiting)
        with reader._lock:
            reader._filler = None
        reader._fill()

    queue(MEW_JA, False)
    assert MEW_JA in reader._refresh and not reader._asked
    # One a collector waits for still goes ahead, out of its own allowance.
    queue(MEW_JA, True)
    assert MEW_JA not in reader._refresh
    assert len(reader._asked) == 1
    reader.close()


def _auction(title, bid, *, ends="2999-01-01T00:00:00.000Z", bids=3, options=("AUCTION",)):
    return {
        "itemId": f"v1|{next(_ids)}|0",
        "title": title,
        "currentBidPrice": {"value": str(bid), "currency": "USD"},
        "bidCount": bids,
        "itemEndDate": ends,
        "buyingOptions": list(options),
        "itemWebUrl": "https://www.ebay.com/itm/2",
    }


def _visit_reader(searches, *, auctions, auction_status=200, **settings):
    """Answers both searches of a visit, noting which kind each one was."""
    listed = [_item(f"Pikachu 58/102 Base Set PSA 10 #{n}", n) for n in (100, 110, 120)]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "token", "expires_in": 7200})
        if "AUCTION" in request.url.params["filter"]:
            assert request.url.params["sort"] == "endingSoonest"
            searches.append("auctions")
            return httpx.Response(auction_status, json={"itemSummaries": auctions})
        searches.append("listed")
        return httpx.Response(200, json={"itemSummaries": listed, "total": len(listed)})

    return Ebay("id", "secret", client=httpx.Client(
        base_url="https://ebay.test", transport=httpx.MockTransport(handle)), **settings)


def test_a_visit_reads_price_and_auctions_once_and_auctions_never_move_the_price():
    searches: list[str] = []
    title = "Pikachu 58/102 Base Set PSA 10"
    reader = _visit_reader(searches, auctions=[
        _auction(title, 9, ends="2999-01-03T00:00:00.000Z"),
        _auction(title, 5, ends="2999-01-02T00:00:00.000Z", bids=7),
        _auction(title, 1, ends="2000-01-01T00:00:00.000Z"),  # ended
        _auction(title, 2, options=("AUCTION", "FIXED_PRICE")),  # a listing
        _auction("Charizard 4/102 PSA 10", 3),  # another card
    ])
    answer = reader.visit(PIKACHU)
    assert answer["average"] == 110.0 and answer["count"] == 3
    assert [(a["amount"], a["bids"]) for a in answer["auctions"]] == [(5.0, 7), (9.0, 3)]
    assert reader.visit(PIKACHU) == answer
    assert searches == ["listed", "auctions"]
    reader.close()


def test_a_visit_adds_auctions_to_a_price_already_held():
    searches: list[str] = []
    reader = _visit_reader(searches, auctions=[])
    first = reader.graded(PIKACHU)
    answer = reader.visit(PIKACHU)
    assert answer["auctions"] == [] and answer["observed_at"] == first["observed_at"]
    # Nobody selling at auction is an answer too: not asked again.
    reader.visit(PIKACHU)
    assert searches == ["listed", "auctions"]
    reader.close()


def test_a_failed_auction_search_keeps_the_price():
    searches: list[str] = []
    reader = _visit_reader(searches, auctions=[], auction_status=500)
    assert reader.visit(PIKACHU)["average"] == 110.0
    assert "auctions" not in reader.kept(PIKACHU)
    reader.close()


def test_visits_stop_at_the_days_searches_but_still_show_what_is_held():
    searches: list[str] = []
    reader = _visit_reader(searches, auctions=[], visit_daily=2)
    reader.visit(PIKACHU)
    assert reader.visit(CHARIZARD) is None
    assert reader.visit(PIKACHU)["average"] == 110.0
    # A press is not a visit.
    reader.graded(CHARIZARD)
    assert searches == ["listed", "auctions", "listed"]
    reader.close()


def test_the_route_reads_only_psa_10_on_a_visit_and_needs_no_permit(tmp_path, monkeypatch):
    from app.routes import ebay as routes

    def refuse(request, kind):
        raise AssertionError("a visit spends no permit")

    monkeypatch.setattr(routes, "require_live_permit", refuse)
    catalog = connect(tmp_path / "catalog.sqlite")
    init_catalog(catalog)
    values = {"id": "en:base1-58", "name": "Pikachu", "language": "en", "set_id": "base1",
              "set_name": "Base Set", "collector_number": "58"}
    values.update({
        row[1]: "" for row in catalog.execute("PRAGMA table_info(cards)")
        if row[3] and row[4] is None and row[1] not in values
    })
    catalog.execute(
        f"INSERT INTO cards ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
        list(values.values()),
    )
    catalog.commit()
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.state.dbs = type("Dbs", (), {"catalog": catalog})()
    app.state.fx = type("Fx", (), {"usd_to_eur": lambda self, v: None if v is None else v / 2})()
    app.state.ebay = _visit_reader([], auctions=[_auction("Pikachu 58/102 Base Set PSA 10", 8)])
    client = TestClient(app)
    ask = lambda **params: client.get(  # noqa: E731
        "/api/v1/ebay/graded", params={"card_id": "en:base1-58", "grader": "PSA", **params})

    body = ask(grade="10", auto="true").json()
    assert body["average_eur"] == 55.0 and body["limited"] is False
    assert [item["amount_eur"] for item in body["listings"]] == [50.0, 55.0, 60.0]
    assert body["auctions"][0]["amount_eur"] == 4.0
    assert ask(grade="9", auto="true").status_code == 422

    app.state.ebay = _visit_reader([], auctions=[], visit_daily=0)
    body = ask(grade="10", auto="true").json()
    assert body["limited"] is True and body["listings"] == []
