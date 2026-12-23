"""Clicking a vault item shows what it does (expansions.vault_item_info())."""

import re

import pytest

import app as app_module
import expansions
import game_content
import warband_store as ws
from frostgrave_data import SOURCE_BOOKS

ALL = set(SOURCE_BOOKS)


def info(name, enabled=ALL, **extra):
    return expansions.vault_item_info({"name": name, **extra}, set(enabled))


def test_every_offered_name_has_text():
    names = [i["name"] for i in game_content.load_magic_items()]
    names += [f"{i['name']} ({i['source']})" for i in game_content.load_magic_items()]
    names += [i["name"] for i in game_content.load_common_items()]
    names += game_content.load_potion_choices()
    names += expansions.CONSTRUCT_BOOK_SUGGESTED_NAMES + expansions.BANE_WEAPON_VARIANT_NAMES
    names += [expansions.CONSTRUCT_BOOK_FOLIO_NAME, "Pistol", "Scroll (random)", "Grimoire (unidentified)"]
    assert [n for n in names if not info(n)] == []


@pytest.mark.parametrize(
    "name",
    [
        "Grimoire: Bone Dart",
        "Grimoire: Bone Dart (Necromancer)",
        "Grimoire of Bone Dart",
        "Scroll of Bone Dart",
        "Critical Scroll: Bone Dart (Spellcaster Magazine)",
    ],
)
def test_spell_items_show_the_spell(name):
    assert info(name) == [
        {"label": "Bone Dart", "text": game_content.load_spell_descriptions()["Bone Dart"]}
    ]


def test_school_tells_same_named_spells_apart():
    descs = game_content.load_spell_descriptions()
    assert info("Scroll: Pyre (Rangifer)")[0]["text"] == descs["Rangifer::Pyre"]
    assert info("Scroll: Pyre")[0]["text"] == descs["Pyre"]


def test_name_printed_in_two_books():
    assert {p["label"] for p in info("Book of the Construct")} == {"Fireheart", "The Frostgrave Folio"}
    assert len(info("Book of the Construct", {"Core Rules", "Fireheart"})) == 1
    folio = info(expansions.CONSTRUCT_BOOK_FOLIO_NAME)
    assert folio == info("Book of the Construct", catalog_key="The Frostgrave Folio::Book of the Construct")
    assert folio != info("Book of the Construct (Blade-Dog)")


def test_upgraded_firearm_lists_gun_and_upgrades():
    assert [p["label"] for p in info("Pistol (Axe-gun, Silver Bullets)")] == [
        "Pistol", "Axe-gun (Firearm Upgrade)", "Silver Bullets (Firearm Upgrade)",
    ]


def test_unknown_item_has_no_text():
    assert info("Granny's lucky spoon (maybe)") == []


def test_vault_list_renders_known_items_as_expandable(fresh_warband):
    ws.add_vault_item(fresh_warband, "Potion of Healing")
    ws.add_vault_item(fresh_warband, "Granny's lucky spoon")
    ws.save_warband(fresh_warband)
    html = app_module.app.test_client().get(f"/warband/{fresh_warband['id']}").get_data(as_text=True)
    vault = re.search(r'<ul class="list-plain vault-list">.*?</ul>', html, re.S).group(0)
    assert vault.count("<details") == 1
    assert "restores up to 5 lost points" in vault
