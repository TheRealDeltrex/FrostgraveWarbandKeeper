"""User-defined spells: stored in the data dir, learned like any spell."""

import json

import pytest

import expansions
import warband_store as ws
from app import app
from game_content import enrich_spells_with_descriptions
from pdf_export import build_warband_pdf

FORM = {"name": "Frost Lance", "school": "Elementalist", "cn": "11",
        "type": "Line of Sight (sight)", "description": "House-ruled bolt."}


@pytest.fixture(autouse=True)
def _own_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("FWK_DATA_DIR", str(tmp_path))


def _create(**overrides):
    ok, msg, key = ws.create_custom_spell({**FORM, **overrides})
    assert ok, msg
    return key


def _known(wb, key):
    return next((s for s in wb["wizard"]["spells"] if s["id"] == key), None)


def _post(wb, **data):
    resp = app.test_client().post(f"/warband/{wb['id']}/update", data=data)
    assert resp.status_code == 302
    return ws.load_warband(wb["id"])


def test_create_needs_a_name():
    ok, _, key = ws.create_custom_spell({**FORM, "name": " "})
    assert not ok and key is None


def test_add_applies_the_school_penalty(fresh_warband):
    own, neutral = _create(), _create(name="Hex", school="Witch")
    for key in (own, neutral):
        assert ws.add_spell(fresh_warband, key)[0]
    assert _known(fresh_warband, own)["cn"] == 11
    assert _known(fresh_warband, neutral)["cn"] == 15
    assert not ws.add_spell(fresh_warband, own)[0]


def test_forms_create_edit_remove_and_delete(fresh_warband):
    ws.save_warband(fresh_warband)
    wb = _post(fresh_warband, action="create_custom_spell", add_to_wizard="1", **FORM)
    key = ws.custom_spell_list()[0]["id"]
    assert _known(wb, key)
    wb = _post(wb, action="update_custom_spell", spell_key=key, **{**FORM, "cn": "9"})
    assert _known(wb, key)["cn"] == 9
    page = app.test_client().get(f"/warband/{wb['id']}").get_data(as_text=True)
    assert "House-ruled bolt." in page
    wb = _post(wb, action="delete_custom_spell", spell_key=key)
    assert ws.custom_spell_list() == [] and _known(wb, key)["name"] == "Frost Lance"
    wb = _post(wb, action="remove_spell", spell_id=key)
    assert _known(wb, key) is None


def test_edit_reaches_other_warbands_and_keeps_improvements(fresh_warband):
    key = _create()
    ws.add_spell(fresh_warband, key)
    _known(fresh_warband, key)["cn_improve"] = 1
    ws.save_warband(fresh_warband)
    assert ws.update_custom_spell({}, key, {**FORM, "name": "Ice Lance", "cn": "13"})[0]
    wb = ws.load_warband(fresh_warband["id"])
    ws.recompute_spell_cns(wb)
    assert (_known(wb, key)["name"], _known(wb, key)["cn"]) == ("Ice Lance", 12)


def test_learn_by_level_up_and_reverse(fresh_warband):
    key = _create()
    fresh_warband["wizard"]["xp"] = 100
    ok, msg = ws.apply_level_up(fresh_warband, "learn_spell", spell_key=key)
    assert ok, msg
    assert _known(fresh_warband, key)
    assert ws.reverse_last_level_up(fresh_warband)[0]
    assert _known(fresh_warband, key) is None


def test_import_elsewhere_keeps_the_spell(fresh_warband, monkeypatch, tmp_path):
    key = _create()
    ws.add_spell(fresh_warband, key)
    raw = ws.export_warband_json(fresh_warband)
    monkeypatch.setenv("FWK_DATA_DIR", str(tmp_path / "other"))
    wb = ws.import_warband_json(raw)
    assert _known(wb, key)["description"] == "House-ruled bolt."
    assert ws.custom_spell_list() == []


def test_book_name_does_not_pull_in_book_content(fresh_warband):
    key = _create(name="Elemental Ball")
    ws.add_spell(fresh_warband, key)
    row = enrich_spells_with_descriptions([_known(fresh_warband, key)])[0]
    assert row["description"] == "House-ruled bolt." and "codex" not in row
    assert not any(f["key"].startswith(key) for f in expansions.learnable_flourishes(fresh_warband))


@pytest.mark.parametrize("bad", [None, 7, [], {"spells": []}, {"spells": {"customspell_x": 3}}])
def test_damaged_library_is_ignored(bad):
    ws.custom_spells_path().write_text(json.dumps(bad), encoding="utf-8")
    assert ws.custom_spell_list() == []


def test_wrong_typed_custom_spell_in_a_file_still_renders(fresh_warband):
    ws.save_warband(fresh_warband)
    data = json.loads(ws.export_warband_json(fresh_warband))
    data["wizard"]["spells"] += [
        {"id": "customspell_a"},
        {"id": "customspell_b", "name": 5, "school": [], "type": {}, "description": 3, "base_cn": "x"},
        {"id": "customspell_c", "name": "Odd", "school": "Nope", "description": None, "base_cn": None},
    ]
    ws.warband_path(data["id"]).write_text(json.dumps(data), encoding="utf-8")
    assert app.test_client().get(f"/warband/{data['id']}").status_code == 200
    assert build_warband_pdf(ws.load_warband(data["id"]))
