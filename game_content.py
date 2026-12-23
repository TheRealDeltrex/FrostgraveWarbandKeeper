"""Load standard items and spell descriptions for UI tooltips/lists."""

from __future__ import annotations

import json
import logging
from functools import lru_cache

import paths
from frostgrave_data import animal_companion_type_keys, is_custom_spell

DATA = paths.bundle_dir() / "data"
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def load_standard_items() -> list[dict]:
    """Full list including armour (kept for later / reference).

    Unlike spells/soldiers/magic items, standard items are deliberately NOT
    filtered by enabled_sources — mundane gear (e.g. Ghost Archipelago's
    Throwing Knife) is available regardless of which source books are
    switched on for a warband. The `source` field here is informational only
    for those. The black-powder firearms and their upgrades (the only
    entries with a `cost`) are the exception: they're real source- and
    purchase-gated items — see warband_store.buy_standard_item() and
    CLAUDE.md — this loader still returns them unfiltered since it also
    backs the unconditional Lexicon reference list."""
    path = DATA / "standard_items.json"
    if not path.is_file():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    for it in items:
        it.setdefault("slot_cost", 1)
        it.setdefault("kind", "simple")
        it.setdefault("spellcaster_allowed", True)
        it.setdefault("caster_only", False)
        it.setdefault("source", "Core Rules")
        it.setdefault("issued_only", False)
        it.setdefault("compatible_bases", [])
    return items


def load_spellcaster_items() -> list[dict]:
    """Items shown on wizard/apprentice slots (no armour/shield; unarmed not listed)."""
    return [it for it in load_standard_items() if it.get("spellcaster_allowed", True)]


def load_soldier_capable_items() -> list[dict]:
    """Items shown on captain/soldier slots — the full catalog (armour/shield
    included, unlike load_spellcaster_items()) minus anything marked
    caster_only (the Spell Component Bag: only a wizard or apprentice has
    anywhere to put its contents, so it's meaningless gear for a captain or
    soldier to carry)."""
    return [it for it in load_standard_items() if not it.get("caster_only")]


@lru_cache(maxsize=1)
def load_potion_choices() -> list[str]:
    path = DATA / "potions.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return []


@lru_cache(maxsize=1)
def load_potion_descriptions() -> dict[str, str]:
    path = DATA / "potion_descriptions.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_potion_choices_detailed() -> list[dict]:
    """Potions with a derived category label and rules description, for the reference page."""
    descs = load_potion_descriptions()
    out = []
    for name in load_potion_choices():
        kind = name.split(" of ")[0] if " of " in name else name.split()[-1]
        out.append({
            "name": name,
            "kind": kind,
            "description": descs.get(name, "") or "No description available.",
        })
    return out


@lru_cache(maxsize=1)
def load_bestiary() -> list[dict]:
    path = DATA / "bestiary.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


OTHER_CREATURE_ROW = {
    "monster": "Other Creature",
    "rules": "",
    "source": "Other origin",
    "xp": 5,
    "bestiary_name": None,
    "prize": {"name": None, "kind": "none", "target": None, "gold": 0, "known": True},
}


@lru_cache(maxsize=1)
def load_monster_hunting() -> list[dict]:
    """The Master Monster Table (Spellcaster Magazine, Issue 5): per-monster
    XP and harvestable prize, {monster, rules, source, xp, bestiary_name,
    prize: {name, kind, target, gold, known}}. Taken from the source PDF, not
    the hand-compiled HTML reference (its columns are shifted). Prepends
    OTHER_CREATURE_ROW, a catch-all for a kill that isn't actually on the
    book's table — 5 XP (the table's own lowest tier), no prize — kept here
    rather than in the book-sourced JSON."""
    path = DATA / "monster_hunting.json"
    if not path.is_file():
        return [OTHER_CREATURE_ROW]
    return [OTHER_CREATURE_ROW] + json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_traits() -> list[dict]:
    """Creature traits glossary (Undead, Burrowing, Large, ...), {name, text}.
    Transcribed from the Core Rules' "Creature Traits" appendix. Reference
    only — not simulated."""
    path = DATA / "traits.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_quick_reference() -> list[dict]:
    """The Core Rules' own Quick Reference appendix (turn sequence, actions,
    combat/shooting/casting procedures, post-game checklist), transcribed
    directly. Reference only — not simulated."""
    path = DATA / "quick_reference.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_core_rules() -> list[dict]:
    """Core rulebook content the Quick Reference's cheat-sheet doesn't spell
    out in full: stat-line/equipment rules, warband composition, the
    post-game Survival Roll + Permanent Injury tables, XP/leveling, and
    spending treasure. Deliberately doesn't repeat the Treasure Table (Loot
    tables card) or Base Locations/Resources (already frostgrave_data.BASE_
    LOCATIONS/BASE_RESOURCES, rendered in the Lexicon from that same source
    the app plays from, not a separate transcription). Reference only."""
    path = DATA / "core_rules.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_magic_items() -> list[dict]:
    """Supplement treasure, {name, source, effect}."""
    path = DATA / "magic_items.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_common_items() -> list[dict]:
    """Core Rules items with a printed buy/sell price that the Magic Item
    Table (load_magic_items()) doesn't already cover: the Lesser and Greater
    Potion tables, the Magic Weapon and Armour table, plus grimoires and
    scrolls at their flat p.104 prices.

    Fields: name, category, source, purchase, sale — `purchase` is None for
    the three Greater Potions the book prints a dash for (they can be brewed
    or found but never bought), and Greater Potions also carry `ingredients`
    for Brew Potion. A `variant` of "spell" means the entry is one row plus a
    spell dropdown rather than one row per spell."""
    path = DATA / "common_items.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def common_item_index() -> dict[str, dict]:
    """load_common_items() keyed by name, for pricing a vault entry.

    A plain name key is safe *only* because every entry here is Core Rules,
    where names are unique. Supplement prices are keyed by (source, name)
    instead — see supplement_item_index()."""
    return {it["name"]: it for it in load_common_items()}


@lru_cache(maxsize=1)
def load_supplement_item_prices() -> list[dict]:
    """The supplements' treasure-table prices, the counterpart to
    load_common_items() for everything outside the Core Rules.

    Fields: source, name, purchase, sale, table, sale_estimated. `purchase` is
    None for The Red King's artefacts, which "may never be bought"; `sale` is
    always a number, but where `sale_estimated` is true the book printed no
    sale column and the figure is the app's own, so the Shop labels it."""
    path = DATA / "supplement_item_prices.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def supplement_item_index() -> dict[tuple[str, str], dict]:
    """load_supplement_item_prices() keyed by (source, name).

    Never by name alone, unlike common_item_index(): two books print "Book of
    the Construct" at 250gc and 300gc, and a name key would silently give one
    of them the other's price."""
    return {(it["source"], it["name"]): it for it in load_supplement_item_prices()}


# Shop rows whose rules text lives under another item-list name.
SHOP_NAME_ALIASES = {
    # The Wildwoods prices this one and defers to Frostgrave p.97 for what it
    # does; that text is generic to the effect, not to the armour it is on.
    "Light Armour with Elemental Absorption": "Heavy Armour, Elemental Absorption",
}


def item_effect_text(name: str) -> str:
    """This item's rules text, or "" for a name that matches no magic item.

    A thin read-only wrapper over item_restriction() for templates that want to
    show what an item does — the Shop's rows, where the name is the only thing
    a buyer has to go on."""
    name = SHOP_NAME_ALIASES.get(name, name)
    entry = item_restriction(name)
    text = (entry or {}).get("effect") or ""
    if text:
        return text
    # Core Rules potions, scrolls and grimoires are priced in common_items.json
    # rather than magic_items.json, and carry their write-up there.
    row = common_item_index().get(name) or {}
    return row.get("effect") or ""


@lru_cache(maxsize=1)
def _magic_item_entries_index() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for it in load_magic_items():
        out.setdefault(it["name"].replace("’", "'").lower(), []).append(it)
    return out


def magic_item_entries(name: str) -> list[dict]:
    """Every book's entry for this magic item. item_effect_text() returns only
    one of them, and a few names are printed in two books."""
    name = SHOP_NAME_ALIASES.get(name, name)
    return _magic_item_entries_index().get(name.lower(), [])


@lru_cache(maxsize=1)
def _mundane_item_texts() -> dict[str, str]:
    out = {it["name"].lower(): it.get("description") or "" for it in load_standard_items()}
    out.update({it["name"].lower(): it["effect"] for it in load_common_items() if it.get("effect")})
    return out


def mundane_item_text(name: str) -> str:
    """Rules text for anything outside magic_items.json: Core Rules potions,
    magic weapons, scrolls and grimoires, plus general arms and armour."""
    name = SHOP_NAME_ALIASES.get(name, name)
    return _mundane_item_texts().get(name.lower(), "")


def spell_text(name: str, schools: list[str]) -> str:
    """A spell's description by case-insensitive name, or "". `schools` picks
    between spells that share a name (see enrich_spells_with_descriptions())."""
    descs = {k.replace("’", "'").lower(): v for k, v in load_spell_descriptions().items()}
    name = name.lower()
    for school in schools:
        if text := descs.get(f"{school.lower()}::{name}"):
            return text
    return descs.get(name, "")


def magic_items_for_sources(sources) -> list[dict]:
    """Treasure from the books this warband has switched on."""
    return [it for it in load_magic_items() if it.get("source") in sources]


# Sentinel role in a restricted_to list meaning "any Animal Companion type_key",
# rather than enumerating every companion_* key by hand (which would silently
# miss a newly added companion type).
ANY_ANIMAL_COMPANION = "__animal_companion__"

# Some items are restricted by an exclusion rather than a whitelist — the Mind
# Lock Ring "cannot be worn by undead or demons" (The Maze of Malcor p.95) — and
# what a figure *is* isn't always its type_key: a revenant is an ordinary
# soldier carrying a flag, and an undead wizard is a wizard in a state. So a
# role passed to item_eligible_for_role() may carry trait tags after a colon
# ("wizard:undead", "infantryman:undead"); expansions.figure_item_role() builds
# them. A bare role has no traits and behaves exactly as it always did.
UNDEAD_TRAIT = "undead"
DEMON_TRAIT = "demon"

# Hand-curated restriction/bonus data for named magic items (data/magic_items.json
# stays plain {name, source, effect} triples). This table is hand-maintained here and
# merged with the Lexicon's `effect` text at lookup time via item_restriction().
#
# restricted_to: soldier type_keys, ANY_ANIMAL_COMPANION, or the role strings
# "wizard"/"apprentice"/"captain" for non-soldier figures. Absent entirely means
# unrestricted (matches magic_items.json's default behavior).
# armour_bonus/move_bonus/move_penalty/fight_bonus/shoot_bonus/will_bonus: flat,
# unconditional stat bonuses only — see equipment_bonuses() below. Situational or
# non-numeric effects are never encoded here; only restriction + (optionally) a
# flat bonus.
# note: only set when the item's rules text says something beyond what the
# restriction + numeric bonuses already convey (see pdf_export._restricted_item_notes).
MAGIC_ITEM_RESTRICTIONS: dict[str, dict] = {
    "Bear Armour": {
        "restricted_to": ["companion_bear"],
        "armour_bonus": 2,
        "move_penalty": 1,
    },
    "Iron Collar": {
        "restricted_to": ["companion_wolf", "war_hound"],
        "armour_bonus": 2,
        "fight_bonus": 2,
        "will_bonus": 1,
    },
    "Sickle of the Crowmaster": {
        "restricted_to": ["crow_master"],
        "fight_bonus": 1,
    },
    "Bracers of True Flight": {
        "restricted_to": ["javelineer"],
        "fight_bonus": 1,
        "shoot_bonus": 1,
        "move_bonus": 1,
    },
    "Karmic Belt": {
        "restricted_to": ["mystic_warrior"],
        "move_bonus": 1,
    },
    "Backpack of Hefty Haulage": {
        "restricted_to": ["pack_mule"],
        "armour_bonus": 2,
        "fight_bonus": 1,
        "move_bonus": 1,
    },
    "Bearclaw Pendant": {
        "restricted_to": ["tracker"],
        "note": "+2 Fight/+2 Shoot vs animals — situational, apply at the table.",
    },
    "Bladed Staff of Fire": {
        "restricted_to": ["monk"],
        "note": "+2 extra damage on the bladed staff.",
    },
    "Thunderstrike Javelin": {
        "restricted_to": ["javelineer"],
        "note": "Once/game +3 Shoot or +3 Fight javelin attack.",
    },
    "Mind Lock Ring": {
        "excluded_traits": [UNDEAD_TRAIT, DEMON_TRAIT],
        "note": "Immune to Mind Control spells. Cannot be worn by undead or demons.",
    },
    "Mind Lock Collar": {
        "restricted_to": [ANY_ANIMAL_COMPANION],
        "note": "Grants the Mind Lock creature trait; blocks other items.",
    },
    "Mantle of the Bear (or Leopard)": {
        "restricted_to": ["companion_bear", "companion_snow_leopard"],
        "note": "The matching Animal Companion counts as a standard soldier instead of a specialist.",
    },
    "The Betrayer's Blade": {
        "restricted_to": ["wizard"],
        "fight_bonus": 2,
        "note": (
            "In multi-figure combats where the wielder is attacker or declared "
            "target, supporting figures grant only +1 each instead of +2."
        ),
    },
    "The Blade of Barael": {
        "restricted_to": ["wizard", "apprentice"],
        "fight_bonus": 1,
        "note": (
            "No dagger or shield alongside it; +2 damage. The bearer can never be "
            "targeted by an attack or spell from beyond 12\" (friendly or enemy), "
            "and is immune to Glow (though Cordial of Clearsight still works "
            "normally against it). A natural 20 in melee lets the bearer "
            "immediately take another action (needn't be a move)."
        ),
    },
    "Ring of Foresight": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "Once/scenario, +8 to an Initiative Roll (comparison only, not trigger effects).",
    },
    "Spitfire Wand": {
        "restricted_to": ["wizard", "apprentice"],
        "note": '+1 elemental shooting attack at 16"; also grants Elemental Resistance (1).',
    },
    "Construct Key": {
        "restricted_to": ["wizard", "apprentice"],
        "note": '+4 to Control Construct within 4".',
    },
    "Dreadstone of the Fallen Mind": {
        "restricted_to": ["wizard", "apprentice"],
        "note": (
            "Opposed Will Rolls vs. a target — win and the target can't approach "
            "the bearer for the rest of the game."
        ),
    },
    "Ice Staff": {
        "restricted_to": ["wizard", "apprentice"],
        "note": (
            'Action creates a 3"-diameter ice circle that punishes movement '
            "in/out with a Move Roll or 2 damage."
        ),
    },
    "Wand of Fireballs": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "Casts Elemental Bolt (CV5) ignoring giant elemental resistance. Useless after 5 uses.",
    },
    "Script of the Golem": {
        "restricted_to": ["wizard"],
        "note": "Every successful Animate Construct produces a construct with +2 Health.",
    },
    "Black Pipe": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "-1 Will, +1 Fight vs shooting while smoking.",
    },
    "Ring of Command": {
        "restricted_to": ["wizard", "apprentice"],
        "note": 'Once/game, activate an extra soldier within 12" alongside your own activation.',
    },
    "Beartooth Talisman": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "+2 to Control Animal, controls 2 animals at once.",
    },
    "Demonic Talisman": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "+2 to Control Demon, controls 2 demons at once.",
    },
    "Talisman of Undead": {
        "restricted_to": ["wizard", "apprentice"],
        "note": "+2 to Control Undead, controls 2 undead at once.",
    },
    "Tiger Eye Ring": {
        "restricted_to": ["wizard"],
        "note": (
            'Extends line of sight 2" past any visible point, moving the '
            "Wizard Eye further; risk of 3 damage on a failed Will Roll each use."
        ),
    },
}
_MAGIC_ITEM_RESTRICTIONS_BY_LOWER = {k.lower(): v for k, v in MAGIC_ITEM_RESTRICTIONS.items()}


@lru_cache(maxsize=1)
def _magic_items_by_lower_name() -> dict[str, dict]:
    return {(it.get("name") or "").strip().lower(): it for it in load_magic_items()}


@lru_cache(maxsize=1)
def _artefact_names_lower() -> frozenset[str]:
    """The Red King's artefacts, by lowercased name.

    Artefacts are flagged in the JSON only by their effect text opening with
    "Artefact" (the JSON holds the whole entry as one `effect` string), so
    that prefix is the marker. Scoped to The Red King, the one book that prints
    them, so a supplement adding an item whose effect happens to start that way
    can't silently join the set.
    """
    return frozenset(
        (it.get("name") or "").strip().lower()
        for it in load_magic_items()
        if it.get("source") == "The Red King"
        and (it.get("effect") or "").startswith("Artefact")
    )


def is_artefact(name: str) -> bool:
    """Whether a vault entry is a Red King artefact, which unlocks rather than
    simply working (The Red King pp.76-77). The loot picker tags composed names
    with their book ("Wraith Bow (The Red King)"), so the bare name is compared
    too."""
    name = (name or "").strip().lower()
    if not name:
        return False
    known = _artefact_names_lower()
    return name in known or name.split(" (")[0].strip() in known


def item_restriction(name: str) -> dict | None:
    """This item's data for anything a caller might need at equip time: its
    hand-curated restriction/bonus entry (MAGIC_ITEM_RESTRICTIONS), if any, merged
    with its `effect` text from the Lexicon (magic_items.json). Returns a dict for
    *any* named magic item — even one with no restriction or bonus of its own — so
    pdf_export.py can print every equipped magic item's rules text, not just the
    restricted ones; callers that only care about restrictions (item_eligible_for_role,
    item_restricted_for_type_key) already treat a missing `restricted_to` key as
    unrestricted, so this doesn't change their behavior. None only for a name that
    matches no magic item at all (mundane gear, a typo, free text)."""
    key = (name or "").strip().lower()
    base = _MAGIC_ITEM_RESTRICTIONS_BY_LOWER.get(key)
    lexicon_entry = _magic_items_by_lower_name().get(key)
    if base is None and lexicon_entry is None:
        return None
    out = dict(base) if base else {}
    if lexicon_entry is not None:
        out["effect"] = lexicon_entry.get("effect", "")
    return out


def split_role(role: str) -> tuple[str, set[str]]:
    """A role token into its bare role and its trait tags ("wizard:undead")."""
    base, _, tags = (role or "").partition(":")
    return base, {t for t in tags.split(":") if t}


def item_role_matches(role: str, restricted_to: list[str]) -> bool:
    """Whether `role` (a soldier type_key, or 'wizard'/'apprentice'/'captain',
    optionally trait-tagged) satisfies a restriction's restricted_to list,
    expanding the ANY_ANIMAL_COMPANION sentinel against the live set of
    companion type_keys."""
    role, _ = split_role(role)
    if role in restricted_to:
        return True
    return ANY_ANIMAL_COMPANION in restricted_to and role in animal_companion_type_keys()


def item_eligible_for_role(name: str, role: str) -> bool:
    """True if this item (free-typed or vault name) carries no restriction, or
    `role` satisfies its restricted_to list. Used to prune the Vault picker's
    options to what a given figure can actually use — see _item_slots.html."""
    r = item_restriction(name)
    if not r:
        return True
    if set(r.get("excluded_traits") or ()) & split_role(role)[1]:
        return False
    if "restricted_to" not in r:
        return True
    return item_role_matches(role, r["restricted_to"])


def item_restricted_for_type_key(name: str, type_key: str) -> bool:
    """True only if this item is specifically restricted to type_key (narrower
    than item_eligible_for_role: an unrestricted item returns False here). Used to
    both detect "does the warband own gear for this creature/class" (see
    expansions._has_restricted_vault_item_for) and to filter the dropdown for a
    conditional bonus slot to just that gear."""
    r = item_restriction(name)
    return bool(r and item_role_matches(type_key, r.get("restricted_to") or []))


def group_magic_items(items: list[dict]) -> list[dict]:
    """[{"source": ..., "rows": [...]}] in SOURCE_BOOKS order, for the Lexicon.

    The list is keyed "rows", not "items": in Jinja `group.items` resolves to
    dict.items, the method, so a template would silently get something unusable.
    """
    from frostgrave_data import source_book_order

    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it.get("source", ""), []).append(it)
    return [
        {"source": src, "rows": sorted(rows, key=lambda r: r["name"].lower())}
        for src, rows in sorted(groups.items(), key=lambda kv: source_book_order(kv[0]))
    ]


@lru_cache(maxsize=1)
def load_expansion_rules() -> dict:
    """In-game table rules per source book (traps, demonic attributes, the
    optional Malcor core-rule updates...). Shown, not simulated."""
    path = DATA / "expansion_rules.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_demonic_attributes() -> dict[str, list[dict]]:
    """Forgotten Pacts' Minor and Major Demonic Attributes as
    {"minor": [{"name", "text"}], "major": [...]}, in the book's table order.

    Parsed from the one-line "Name (effect) · Name (effect)" strings in
    expansion_rules.json rather than duplicated, so the Lexicon and the picker
    can't drift apart."""
    section = next(
        (
            sec
            for sec in load_expansion_rules().get("Forgotten Pacts", [])
            if sec.get("title") == "Demonic Attributes"
        ),
        {},
    )
    out: dict[str, list[dict]] = {"minor": [], "major": []}
    for entry in section.get("entries", []):
        tier = "minor" if entry.get("name", "").startswith("Minor") else "major"
        for chunk in entry.get("text", "").split(" · "):
            name, sep, rest = chunk.strip().partition(" (")
            out[tier].append({"name": name.strip(), "text": rest.rstrip(")").strip() if sep else ""})
    return out


@lru_cache(maxsize=1)
def load_grave_mutation_meta() -> dict[int, dict]:
    """Authored per-mutation PDF summary + optional mechanical stat_delta,
    keyed by mutation number. Kept separate from expansion_rules.json's
    verbatim rulebook transcription."""
    path = DATA / "grave_mutation_meta.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {int(k): v for k, v in raw.items()}


@lru_cache(maxsize=1)
def load_grave_mutations() -> list[dict]:
    """The Grave Mutations d1000 table, same hundred/twenty nesting as
    /reference, with each row's "N. Title" split into a real number + bare
    name for the mutation-picker dropdowns."""
    sections = load_expansion_rules().get("Grave Mutations", [])
    out = []
    for sec in sections:
        if "subsections" not in sec:
            continue  # intro prose section, no rows
        subs = []
        for sub in sec["subsections"]:
            rows = []
            for row in sub.get("rows", []):
                name = row.get("name", "")
                number_str, _, bare_name = name.partition(". ")
                try:
                    number = int(number_str)
                except ValueError:
                    continue
                rows.append({"number": number, "name": bare_name, "text": row.get("text", "")})
            subs.append({"label": sub.get("title", ""), "rows": rows})
        out.append({"label": sec.get("title", ""), "subsections": subs})
    return out


@lru_cache(maxsize=1)
def grave_mutations_by_number() -> dict[int, dict]:
    """Every Grave Mutations row keyed by number, merged with its authored
    PDF-summary/stat_delta metadata. Falls back to a truncated version of the
    full text if a number is somehow missing from the meta file."""
    meta = load_grave_mutation_meta()
    out = {}
    for sec in load_grave_mutations():
        for sub in sec["subsections"]:
            for row in sub["rows"]:
                n = row["number"]
                m = meta.get(n) or {}
                fallback_text = row["text"][:80] + "…" if len(row["text"]) > 80 else row["text"]
                short = m.get("short") or f"{row['name']}: {fallback_text}"
                out[n] = {
                    "number": n,
                    "name": row["name"],
                    "text": row["text"],
                    "short": short,
                    "stat_delta": m.get("stat_delta"),
                }
    return out


@lru_cache(maxsize=1)
def load_construct_modification_meta() -> dict[str, dict]:
    """Authored per-modification stat_delta (+ any hard size restriction),
    keyed by modification name. Kept separate from expansion_rules.json's
    verbatim rulebook transcription.

    A stat_delta means "this permanently changes the printed stat line", so
    only an unconditional numeric effect earns one (Armour Plating's "+1
    Armour", Construct Oil's "+1 Move"). Anything qualified by circumstance
    stays text-only, however numeric it looks — a trailing "vs. <target>"
    governs the whole entry, so Projectile Shield's "+2 Armour, +2 Fight vs.
    bow/crossbow/javelin" applies only against projectiles and must not touch
    Armour; likewise "while" clauses (Drillhead's -1 Move while burrowing) and
    per-roll bonuses (Mind Shield's +5 Will vs. mind control). Damage, Survival
    Rolls and casting-roll modifiers are never stat-line stats at all. Same
    convention as Grave Mutations."""
    path = DATA / "construct_modification_meta.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def construct_modifications() -> list[dict]:
    """The Fireheart Construct Modification table, flattened out of
    expansion_rules.json's verbatim transcription for the modification picker:
    each entry as {name, text, no_penalty, stat_delta, disallow_types,
    forces_specialist}. Unlike Grave Mutations these aren't numbered — a
    modification is picked by name, not rolled."""
    meta = load_construct_modification_meta()
    sections = load_expansion_rules().get("Fireheart", [])
    for sec in sections:
        if sec.get("title", "").startswith("Construct Modification"):
            out = []
            for e in sec.get("entries", []):
                m = meta.get(e["name"]) or {}
                out.append({
                    "name": e["name"],
                    "text": e["text"],
                    "no_penalty": "no modification penalty" in e["text"].lower(),
                    "stat_delta": m.get("stat_delta"),
                    "disallow_types": set(m.get("disallow_types") or ()),
                    # Projectile Weapon: "small/medium constructs become
                    # specialist soldiers" — Large is already a specialist in
                    # the catalog, so this only ever matters for those two.
                    "forces_specialist": bool(m.get("forces_specialist")),
                })
            return out
    return []


@lru_cache(maxsize=1)
def load_random_encounters() -> dict:
    """Random encounter tables per source book (core + any supplement with a
    standalone table). Reference only — the app doesn't roll these."""
    path = DATA / "random_encounters.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_loot_tables() -> dict:
    """The top-level "roll to see what category of treasure you found" tables
    per source book. Named magic items themselves live in load_magic_items()."""
    path = DATA / "loot_tables.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_spell_names() -> list[str]:
    try:
        from frostgrave_data import SPELLS

        names = [sp["name"] for _, sps in SPELLS.items() for sp in sps]
        return sorted(set(names), key=str.lower)
    except (ImportError, KeyError) as exc:
        logger.warning("Could not load spell names: %s", exc)
        return []


@lru_cache(maxsize=1)
def load_spell_descriptions() -> dict[str, str]:
    path = DATA / "spell_descriptions.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_spell_codex() -> dict[str, dict]:
    """Advanced Spellcraft's per-spell flourishes, notes and Casting Roll
    Criticals, keyed by the plain-apostrophe
    name SPELLS uses."""
    path = DATA / "spell_codex.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k.replace("’", "'"): v for k, v in raw.items()}


@lru_cache(maxsize=1)
def load_expansion_overviews() -> dict[str, str]:
    """A short app-written overview per supplement, {book: text}, for the
    Lexicon's Expansion Rules card."""
    path = DATA / "expansion_overviews.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_spellcraft_rules() -> list[dict]:
    """Advanced Spellcraft's optional spellcasting rules, {id, title, page,
    text} in book order."""
    path = DATA / "spellcraft_rules.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def spell_codex_view(name: str, enabled: set[str] | None = None) -> dict | None:
    """The codex entry for a core spell, keeping only versions printed in a
    book in `enabled` (None keeps everything, as the Lexicon does)."""
    entry = load_spell_codex().get(name)
    if not entry:
        return None

    def shown(srcs: list[str]) -> bool:
        return enabled is None or any(s in enabled for s in srcs)

    as_on = shown(["Advanced Spellcraft"])
    desc = entry.get("description")
    criticals = [c for c in entry["criticals"] if shown(c["sources"])]
    if not as_on and not criticals:
        return None
    return {
        "criticals": criticals,
        "flourishes": entry["flourishes"] if as_on else [],
        "notes": entry["notes"] if as_on else [],
        "boxes": entry.get("boxes", []) if as_on else [],
        "description": desc if desc and as_on else None,
        "description_sources": [
            s for s in entry.get("description_sources", []) if s == "Core Rules" or shown([s])
        ],
        "page": entry["page"],
    }


def enrich_spells_with_descriptions(spells: list[dict], enabled: set[str] | None = None) -> list[dict]:
    """Attach each spell's description text, looked up by name.

    A handful of supplement spells across different books happen to share a
    core spell's name or each other's (e.g. Blood Legacy's "Pyre" and
    Spellcaster Magazine's Rangifer "Pyre" are unrelated effects) — those are
    stored under a "School::Name" compound key instead, checked first here,
    falling back to the plain name lookup every other spell uses.
    """
    descs = load_spell_descriptions()
    out = []
    for sp in spells:
        row = dict(sp)
        if is_custom_spell(sp):
            row["description"] = sp.get("description") or "No description available."
            out.append(row)
            continue
        name = sp.get("name", "")
        school = sp.get("school", "")
        text = descs.get(f"{school}::{name}") or descs.get(name, "")
        row["description"] = text or "No description available."
        if not sp.get("source") or sp.get("source") == "Core Rules":
            row["codex"] = spell_codex_view(name, enabled)
        out.append(row)
    return out


def equipment_bonuses(slots: list) -> dict:
    """Sum the Armour/Move/Fight/Shoot/Will bonuses granted by known items sitting
    in these item slots: standard Armour-category items (Shield, Light Armour,
    Heavy Armour) plus any restricted magic item carrying a flat bonus in
    MAGIC_ITEM_RESTRICTIONS (Bear Armour, Iron Collar, etc.). Matches by exact
    catalog name (case-insensitive), same idiom as item_slot_cost() below."""
    bonus = {"armour": 0, "move": 0, "fight": 0, "shoot": 0, "will": 0}
    for raw in slots or []:
        name = (raw or "").strip().lower()
        if not name:
            continue
        matched = False
        for it in load_standard_items():
            if it["name"].lower() == name:
                bonus["armour"] += int(it.get("armour_bonus", 0))
                bonus["move"] += int(it.get("move_bonus", 0)) - int(it.get("move_penalty", 0))
                matched = True
                break
        if matched:
            continue
        it = _MAGIC_ITEM_RESTRICTIONS_BY_LOWER.get(name)
        if it:
            bonus["armour"] += int(it.get("armour_bonus", 0))
            bonus["move"] += int(it.get("move_bonus", 0)) - int(it.get("move_penalty", 0))
            bonus["fight"] += int(it.get("fight_bonus", 0))
            bonus["shoot"] += int(it.get("shoot_bonus", 0))
            bonus["will"] += int(it.get("will_bonus", 0))
    return bonus


def item_slot_cost(name: str) -> int:
    """How many item slots this equipment uses (default 1)."""
    n = (name or "").strip().lower()
    if not n:
        return 1
    for it in load_standard_items():
        if it["name"].lower() == n:
            return int(it.get("slot_cost", 1))
    # Kept in sync by hand with isTwoHandedName() in static/item_slots.js (B5.5) —
    # that JS does the same detection client-side for instant slot-count feedback
    # before the form posts here.
    if any(k in n for k in ("two-handed", "two handed", "2h ", "2-handed", "2 handed")):
        return 2
    return 1


def parse_item_selection(value: str) -> tuple[str, str]:
    """
    Map a stored slot value to (main_pick, detail_value).
    main_pick is the primary dropdown value (Potion/Scroll/Grimoire/Hand Weapon/...).
    detail_value is potion name or spell name for the secondary dropdown, or '' for free text.
    """
    v = (value or "").strip()
    if not v:
        return "", ""

    # Exact main item (simple arms etc.)
    for it in load_standard_items():
        if it["name"] == v and it.get("kind", "simple") == "simple":
            return v, ""

    potions = load_potion_choices()
    if v in potions or v.lower().startswith("potion of "):
        return "Potion", v

    if v.startswith("Scroll of "):
        return "Scroll", v[len("Scroll of ") :]
    if v == "Scroll":
        return "Scroll", ""

    if v.startswith("Critical Scroll of "):
        return "Critical Scroll", v[len("Critical Scroll of ") :]
    if v == "Critical Scroll":
        return "Critical Scroll", ""

    if v.startswith("Grimoire of "):
        return "Grimoire", v[len("Grimoire of ") :]
    if v == "Grimoire":
        return "Grimoire", ""

    # Known simple name
    for it in load_standard_items():
        if it["name"] == v:
            return v, ""

    # Free-text / vault custom
    return "", v
