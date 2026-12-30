"""G6: the PDF roster must show the wizard's buffed stats (wizard state bonus,
e.g. Beastcrafter III's Fast/Scales), same as the web view — not raw stats."""

import pdf_export
import warband_store
from game_content import spell_codex_view


def test_wizard_effective_stats_includes_state_bonus(fresh_warband):
    wb = fresh_warband
    base_move = wb["wizard"]["stats"]["move"]
    wb["wizard"]["state"] = {
        "kind": "beastcrafter",
        "tier": 3,
        "feature": "fast",
        "demon": "",
        "pacts": [],
    }
    effective = warband_store.wizard_effective_stats(wb)
    assert effective["move"] == base_move + 1
    # Raw stats on the wizard dict must be untouched — only the derived view changes.
    assert wb["wizard"]["stats"]["move"] == base_move


def test_pdf_export_uses_effective_stats(fresh_warband, monkeypatch):
    wb = fresh_warband
    wb["wizard"]["state"] = {
        "kind": "beastcrafter",
        "tier": 3,
        "feature": "fast",
        "demon": "",
        "pacts": [],
    }
    seen = {}
    real = warband_store.wizard_effective_stats

    def spy(wb_arg):
        result = real(wb_arg)
        seen["move"] = result["move"]
        return result

    monkeypatch.setattr(pdf_export, "wizard_effective_stats", spy)
    pdf_export.build_warband_pdf(wb)
    assert seen.get("move") == wb["wizard"]["stats"]["move"] + 1


def _pdf_text(monkeypatch, wb, **kwargs):
    """Everything printed, captured on its way through the latin-1 helper."""
    seen = []
    real = pdf_export._t
    monkeypatch.setattr(pdf_export, "_t", lambda text: seen.append(real(text)) or seen[-1])
    pdf_export.build_warband_pdf(wb, **kwargs)
    monkeypatch.setattr(pdf_export, "_t", real)
    return "\n".join(seen)


def test_dead_members_only_appear_in_the_memorial(fresh_warband, monkeypatch):
    wb = fresh_warband
    wb["gold"] = 1000
    for name in ("Living Lara", "Fallen Finn"):
        assert warband_store.add_soldier(wb, "thug", name)[0]
    wb["soldiers"][1]["status"] = "dead"
    wb["soldiers"][1]["item_slots"] = ["Rope"]
    wb["vault_items"] = [{"name": "Rope"}]
    wb["wizard"].update(name="Dead Wizard", status="dead")
    wb["apprentice"] = None

    text = _pdf_text(monkeypatch, wb)
    assert "Living Lara" in text
    assert "Fallen Finn" not in text and "Dead Wizard" not in text

    text = _pdf_text(monkeypatch, wb, memorial=True)
    assert text.count("Fallen Finn") == 1 and text.count("Dead Wizard") == 1


def test_memorial_checkbox_shows_only_with_a_dead_member(fresh_warband):
    import app

    wb = fresh_warband
    warband_store.save_warband(wb)
    client = app.app.test_client()
    url = f"/warband/{wb['id']}"
    assert b'name="memorial"' not in client.get(url).data
    wb["wizard"]["status"] = "dead"
    warband_store.save_warband(wb)
    assert b'name="memorial"' in client.get(url).data
    assert client.get(url + "/pdf?memorial=1").data.startswith(b"%PDF")


def test_learned_flourishes_print_under_their_spell(fresh_warband, monkeypatch):
    wb = fresh_warband
    wall = next(s for s in wb["wizard"]["spells"] if s["name"] == "Wall")
    assert "flourish" not in _pdf_text(monkeypatch, wb).lower()

    first, second = spell_codex_view("Wall")["flourishes"][:2]
    wall["flourishes"] = [first["name"], "Unknown Flourish"]
    text = _pdf_text(monkeypatch, wb)
    cn = wall["cn"] - first["modifier"]
    assert f"**{first['name']}** ({first['modifier']:+d}, difficulty {cn}/{cn + 2})" in text
    assert "**Unknown Flourish**" in text
    assert second["name"] not in text
