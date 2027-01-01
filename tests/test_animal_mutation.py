"""Into the Breeding Pits: Animal Mutation on soldiers, the blood crow and the
horse, and the Beastcrafter III Animal Feature on the apprentice and the PDF."""

import pytest

import expansions
import pdf_export
import warband_store
from app import app


@pytest.fixture
def wb(fresh_warband):
    wb = fresh_warband
    wb["homerules"]["enabled_sources"] = {
        "Into the Breeding Pits": True, "Fireheart": True, "The Maze of Malcor": True,
        "Spellcaster Magazine": True, "Thaw of the Lich Lord": True,
    }
    wb["soldiers"] = [
        {"id": "dog", "name": "Fang", "type_key": "war_hound"},
        {"id": "crow", "name": "Corvin", "type_key": "crow_master"},
        {"id": "con", "name": "Cog", "type_key": "small_construct"},
        {"id": "thug", "name": "Thug", "type_key": "thug"},
    ]
    wb["horse"] = {"owned": True, "rider": None, "upgrades": []}
    wb["vault_items"] = [{"name": "Scroll of Animal Mutation"}]
    warband_store._normalize_warband(wb)
    return wb


def _soldier(wb, sid):
    return next(s for s in wb["soldiers"] if s["id"] == sid)


@pytest.mark.parametrize("choice", list(expansions.ANIMAL_MUTATION_BY_ID))
def test_mutation_changes_stats_and_reverses(wb, choice):
    dog = _soldier(wb, "dog")
    before = warband_store.enrich_soldier(wb, dog)
    assert warband_store.set_animal_mutation(wb, "soldier", choice, "dog")[0]
    after = warband_store.enrich_soldier(wb, dog)
    for stat in ("move", "fight", "armour"):
        assert after[stat] == before[stat] + (stat == choice)
    assert after["will"] == before["will"] - 1
    assert not warband_store.set_animal_mutation(wb, "soldier", "move", "dog")[0]
    assert warband_store.remove_animal_mutation(wb, "soldier", "dog")[0]
    assert warband_store.enrich_soldier(wb, dog) == before


def test_companion_and_horse(wb):
    assert warband_store.set_animal_mutation(wb, "companion", "fight", "crow")[0]
    companion = warband_store.SOLDIER_COMPANION_BY_TYPE_KEY["crow_master"]
    stats = expansions.companion_stats(_soldier(wb, "crow"), companion)
    assert (stats["fight"], stats["will"]) == (1, 2)
    assert companion["stats"]["fight"] == 0
    assert warband_store.set_animal_mutation(wb, "horse", "move")[0]
    assert expansions.horse_riderless_stats(wb)["move"] == 8
    warband_store.sell_or_release_horse(wb)
    assert "animal_mutation" not in wb["horse"]


def test_only_animals(wb):
    assert not warband_store.set_animal_mutation(wb, "soldier", "move", "thug")[0]
    assert not warband_store.set_animal_mutation(wb, "companion", "move", "thug")[0]


def test_junk_from_an_imported_file_is_dropped(wb):
    _soldier(wb, "dog")["animal_mutation"] = ["x"]
    _soldier(wb, "crow")["companion"] = "junk"
    wb["horse"]["animal_mutation"] = "nope"
    warband_store._normalize_warband(wb)
    assert "animal_mutation" not in _soldier(wb, "dog")
    assert _soldier(wb, "crow")["companion"] == {}
    assert "animal_mutation" not in wb["horse"]


def test_feature_reaches_apprentice_and_pdf(wb, monkeypatch):
    wb["apprentice"] = {"name": "Ap"}
    warband_store._normalize_warband(wb)
    warband_store.sync_apprentice(wb)
    before = warband_store.apprentice_effective_stats(wb)["armour"]
    wb["wizard"]["state"] = {"kind": "beastcrafter", "tier": 3, "feature": "scales"}
    warband_store.sync_apprentice(wb)
    assert warband_store.apprentice_effective_stats(wb)["armour"] == before + 1
    warband_store.set_animal_mutation(wb, "soldier", "treasure", "dog")
    printed = []
    real = pdf_export._t
    monkeypatch.setattr(pdf_export, "_t", lambda text: printed.append(str(text)) or real(text))
    assert pdf_export.build_warband_pdf(wb).startswith(b"%PDF")
    text = "\n".join(printed)
    assert text.count("Animal Feature - Scales") == 2
    assert "pick up and carry treasure" in text


def test_page_offers_everything(wb):
    wb["wizard"]["state"] = {"kind": "beastcrafter", "tier": 3, "feature": "wings"}
    wb["base"]["resources"] = ["stable"]
    warband_store.set_animal_mutation(wb, "companion", "fight", "crow")
    warband_store.save_warband(wb)
    html = app.test_client().get(f"/warband/{wb['id']}").data.decode()
    assert html.count('value="set_animal_mutation"') == 2  # hound, horse
    assert html.count('value="remove_animal_mutation"') == 1  # crow
    assert "construct-mod-name-row-con" in html
    assert 'value="starfire_elemental"' in html
    assert "1&#34; horizontally" in html

    wb["vault_items"] = []
    warband_store.remove_animal_mutation(wb, "companion", "crow")
    wb["homerules"]["enabled_sources"]["Fireheart"] = False
    warband_store.save_warband(wb)
    html = app.test_client().get(f"/warband/{wb['id']}").data.decode()
    assert "animal_mutation" not in html
    assert "Enable Fireheart under" in html


def test_starfire_elemental_joins_as_temporary_member(wb):
    ok, msg = warband_store.add_soldier(wb, "starfire_elemental")
    assert ok, msg
    assert wb["soldiers"][-1]["name"].startswith("Starfire Elemental")
