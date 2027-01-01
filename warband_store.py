"""Load / save Frostgrave warbands, portraits, leveling, loot."""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import shutil
import uuid
from collections.abc import Callable, Iterable
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

import expansions
import game_content
import paths
from frostgrave_data import (
    ALIGNED_SCHOOL_SPELLS,
    ANIMAL_SOLDIER_TYPE_KEYS,
    ANIMAL_TRAIT_TYPE_KEYS,
    APPRENTICE_BASE,
    APPRENTICE_COST,
    APPRENTICE_ITEM_SLOTS,
    BASE_LOCATIONS,
    BASE_RESOURCES,
    CAPTAIN_BASE,
    CAPTAIN_BONUS_STATS,
    CAPTAIN_HIRING_COST,
    CAPTAIN_ITEM_SLOTS,
    CAPTAIN_MAX_LEVEL,
    CAPTAIN_MIND_CONTROL_DEFAULT,
    CAPTAIN_MIND_CONTROL_OPTIONS,
    CAPTAIN_MODE_DEFAULT,
    CAPTAIN_MODE_OPTIONS,
    CAPTAIN_STARTING_TRICKS,
    CAPTAIN_STAT_ABSOLUTE_LIMITS,
    CAPTAIN_STAT_CAPS,
    CAPTAIN_TRICK_BY_ID,
    CAPTAIN_TRICK_IDS,
    CAPTAIN_TRICKS,
    CARGO_TRANSPORT_COST,
    CARGO_TRANSPORT_UPGRADES,
    CONSTRUCT_SOLDIER_TYPE_KEYS,
    CUSTOM_SOLDIER_PREFIX,
    CUSTOM_SOLDIER_SOURCE,
    CUSTOM_SPELL_PREFIX,
    CUSTOM_SPELL_SOURCE,
    DEMON_SOLDIER_TYPE_KEYS,
    EDITION1_LOOT_GOLD_VALUE,
    FIN_DALKA_BASE_SELL,
    FIN_DALKA_DECIPHER_COST,
    FIN_DALKA_ITEM_NAME,
    FIN_DALKA_SELL_PER_SPELL,
    FIRE_GIANT_WIZARD_BASE,
    FIREARM_SOLDIER_TYPE_KEYS,
    GIANT_BLOODED_COST,
    GIANT_BLOODED_STAT_DELTA,
    HORSE_COST,
    HORSE_UPGRADE_BY_ID,
    KNIGHTLY_ORDER_BY_ID,
    KNIGHTLY_ORDER_ELIGIBLE,
    KNIGHTLY_ORDER_IDS,
    LEGENDARY_SOLDIER_TYPE_KEYS,
    LEVELUP_STATS,
    MAX_SOLDIERS,
    MAX_SPECIALISTS,
    MAX_WIZARD_LEVEL,
    MONSTER_HUNTER_COMPONENTS_PER_KILL,
    MONSTER_HUNTER_PRIZE_BONUS,
    OWN_SCHOOL_SPELLS,
    PENTANGLE_SCHOOLS,
    PERMANENT_INJURY_BY_ID,
    PROMOTE_CAPTAIN_BONUS,
    PROMOTE_CAPTAIN_COST,
    PROMOTE_CAPTAIN_ITEM_SLOTS,
    PROMOTE_CAPTAIN_TRICKS,
    PROSTHETIC_UPGRADE_BY_ID,
    RANDOM_RECRUIT_STATUS_TABLE,
    RANDOM_RECRUIT_TABLE_I,
    RANDOM_RECRUIT_TABLE_II,
    RANDOM_RECRUIT_TABLE_III,
    RANGIFER_MAX_SOLDIERS,
    RANGIFER_STARTING_SPELL_COUNT,
    RANGIFER_WIZARD_BASE,
    SCHOOL_RELATIONS,
    SCHOOLS,
    SOLDIER_COMPANION_BY_TYPE_KEY,
    SOLDIER_MAX_LEVELS,
    SOLDIER_STAT_CAPS,
    SOLDIERS,
    SOURCE_BOOK_BY_SLUG,
    SOURCE_BOOKS,
    SPELL_COMPONENT_BAG_COST,
    SPELL_COMPONENT_BAG_LIMIT,
    SPELL_COMPONENT_BAG_NAME,
    SPELLCRAFT_RULE_IDS,
    SPELLS,
    STANDARD_CONSTRUCT_TYPE_KEYS,
    STARTING_GOLD,
    STARTING_SPELL_COUNT,
    SUPPLY_POINT_BUY_RATE,
    SUPPLY_POINT_SELL_RATE,
    TEMPORARY_MEMBER_LIMIT,
    UNDEAD_SOLDIER_TYPE_KEYS,
    UNDERWORLD_LOAN_MAX,
    UNDERWORLD_LOAN_MIN,
    UNDERWORLD_PAYOFF_COST,
    VAMPIRE_MIN_MAX_SOLDIERS,
    WILDERNESS_HALF_RATIONS_PER_MEMBER,
    WILDERNESS_SUPPLY_CONSUMPTION_PER_MEMBER,
    WIZARD_BASE,
    WIZARD_ITEM_SLOTS,
    WIZARD_MIN_CASTING_NUMBER_DEFAULT,
    WIZARD_STAT_LIMITS_DEFAULT,
    XP_PER_LEVEL,
    all_spells_flat,
    animal_companion_type_keys,
    bonus_choice_amount,
    cn_penalty,
    construct_type_keys,
    fin_dalka_spell_ids,
    find_spell,
    get_soldier,
    giant_blooded_eligible_type_keys,
    horse_rider_eligible_type_keys,
    illusion_source_choices,
    is_custom_spell,
    level_from_xp,
    permanent_injury_by_roll,
    range_table_lookup,
    school_relation,
    source_book_order,
    spell_id,
    unused_xp,
    xp_to_next_level,
)
from game_content import (
    construct_modifications,
    equipment_bonuses,
    grave_mutations_by_number,
    load_loot_tables,
    load_monster_hunting,
    load_potion_choices,
    magic_items_for_sources,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    # Only used for type hints — this module otherwise stays framework-
    # agnostic (it just duck-types "has .filename / .save()" / "has .get()").
    from werkzeug.datastructures import FileStorage, ImmutableMultiDict


class Warband(TypedDict, total=False):
    """Shape of the dict built by create_warband() (E3). total=False since
    every key is optional in principle — old files pre-migration, or a dict
    mid-construction, may be missing some. Sub-entities (wizard/apprentice/
    captain/soldier/vault item/base) aren't broken out into their own
    TypedDicts — the value here is documenting the warband's top-level shape
    for IDE support, not chasing full static coverage."""

    id: str
    schema_version: int
    name: str
    created: str
    updated: str
    gold: int
    notes: str
    wizard: dict
    apprentice: dict | None
    captain: dict | None
    homerules: dict
    soldiers: list[dict]
    vault_items: list[dict]
    base: dict
    history: list[dict]


class InvalidUpload(ValueError):
    """An uploaded file the user needs to fix (wrong image type, etc.).

    Subclasses ValueError so existing callers that catch that still do, but
    lets app.py tell "this message is meant for the user" apart from a bare
    int() parse failure — warband_update catches ValueError across every
    action handler, and reported both as "Please enter a valid number."."""


def warband_dir() -> Path:
    """Writable warbands folder — resolved (and created) fresh on every call
    rather than once at import time (B4), so changing the data folder under
    /settings takes effect without an app restart, and importing this module
    has no filesystem side effects (handy for scripts/tests)."""
    d = paths.user_data_dir() / "warbands"
    d.mkdir(parents=True, exist_ok=True)
    return d


def portraits_root_dir() -> Path:
    """Writable portraits folder — same lazy-resolution reasoning as warband_dir()."""
    d = paths.user_data_dir() / "portraits"
    d.mkdir(parents=True, exist_ok=True)
    return d

ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}

# Artwork shipped with the app, shown for anyone who hasn't uploaded their own
# picture. Named after what it depicts — "wizard", "apprentice", or a soldier
# type_key — see scripts/build_default_portraits.py.
DEFAULT_PORTRAIT_DIR = paths.bundle_dir() / "static" / "portraits"

# A soldier type_key with no artwork of its own that should reuse another
# type_key's picture instead of falling back to the "?" placeholder — used
# where the two depict the same thing. The Red King's permanent "Minor Demon"
# soldier looks the same as the Summon Minor Demon spell's temporary one.
SOLDIER_PORTRAIT_ALIAS = {
    "minor_demon": "summoned_minor_demon",
}


def default_portrait_name(
    kind: str, type_key: str | None = None, gender: str | None = None, state: str | None = None
) -> str | None:
    """Filename under static/portraits/ for a character with no custom picture,
    or None if nothing suitable ships with the app.

    gender/state apply to kind == "wizard"/"apprentice"/"captain": gender picks
    the male/female art (set once at creation/hire — see the toggle on those
    forms), state picks "lich"/"vampire" art for a wizard currently in that
    form (see expansions.is_lich()/is_vampire()). Falls back one axis at a
    time (state+gender -> state -> gender -> plain) so a missing combination
    never loses the default picture entirely."""
    if kind in ("soldier", "companion"):
        stems = [type_key, SOLDIER_PORTRAIT_ALIAS.get(type_key)]
    elif kind == "captain":
        # A promoted captain keeps the look of the soldier they were promoted
        # from; a hired one falls back to the generic (gendered) captain
        # artwork — type_key is only ever set for a promoted captain, so the
        # gender stem never masks that lookup.
        stems = [type_key, "captain_female" if gender == "female" else None, "captain"]
    elif kind in ("wizard", "apprentice"):
        suffix = f"_{state}" if state and kind == "wizard" else ""
        female = gender == "female"
        stems = []
        if suffix and female:
            stems.append(f"{kind}{suffix}_female")
        if suffix:
            stems.append(f"{kind}{suffix}")
        if female:
            stems.append(f"{kind}_female")
        stems.append(kind)
    else:
        stems = [kind]
    for stem in stems:
        if not stem:
            continue
        name = f"{stem}.png"
        if (DEFAULT_PORTRAIT_DIR / name).is_file():
            return name
    return None


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _slug(name: str) -> str:
    # An imported file's "name" is untrusted and need not be a string.
    name = name if isinstance(name, str) else ""
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (name or "warband").strip().lower()).strip("-")
    return s[:40] or "warband"


def new_warband_id(name: str) -> str:
    return f"{_slug(name)}-{uuid.uuid4().hex[:8]}"


def empty_slots(n: int) -> list[str]:
    return [""] * n


def _default_item_slots(defaults: list[str], n: int) -> list[str]:
    """`defaults` filled into the first slots, padded with blanks to length n
    (or truncated if there are more defaults than slots)."""
    slots = list(defaults[:n])
    slots += [""] * (n - len(slots))
    return slots


# Starting gear for a freshly created wizard/apprentice/hired captain. Still
# fully editable afterward via the normal item-slot inputs.
WIZARD_DEFAULT_GEAR = ["Staff", "Hand Weapon"]
CAPTAIN_DEFAULT_GEAR = ["Light Armour", "Shield", "Hand Weapon", "Crossbow", "Quiver"]


def empty_base() -> dict:
    return {
        "location": "laboratory",  # key in BASE_LOCATIONS — still changeable any time
        "resources": [],  # list of BASE_RESOURCES keys
        "notes": "",
        # Whether the Brewery's +1 Will is applied (see set_brewery_will()).
        # Every key _normalize_warband() coerces on an existing base has to
        # exist here too, or a warband created without one gains the key only
        # on its *second* load — which tests/test_migrations.py catches as a
        # non-idempotent load.
        "brewery_will": False,
    }


def _coerce_item_slot_strings(raw) -> list[str]:
    """Convert legacy item formats (a list of {"name": ...} dicts, a
    newline-separated string) into a plain list of slot-name strings, with no
    length applied yet — see normalize_item_slots(), which pads/trims this to
    a fixed length."""
    slots: list[str] = []
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                slots.append(str(entry.get("name") or "").strip())
            else:
                slots.append(str(entry or "").strip())
    elif isinstance(raw, str):
        slots = [line.strip() for line in raw.splitlines() if line.strip()]
    return slots


def normalize_item_slots(raw: Iterable[str], n: int) -> list[str]:
    """Convert legacy item formats into a fixed-length list of slot strings."""
    slots = _coerce_item_slot_strings(raw)
    # pad / trim
    if len(slots) < n:
        slots.extend([""] * (n - len(slots)))
    return slots[:n]


def empty_wizard(name: str = "", school: str = "Elementalist", gender: str = "male") -> dict:
    if school == "Fire Giant":
        base = FIRE_GIANT_WIZARD_BASE
    elif school == "Rangifer":
        base = RANGIFER_WIZARD_BASE
    else:
        base = WIZARD_BASE
    stats = deepcopy(base)
    return {
        "name": name,
        "school": school,
        "level": 0,
        "xp": 0,
        "stats": stats,
        "item_slots": _default_item_slots(WIZARD_DEFAULT_GEAR, WIZARD_ITEM_SLOTS),
        "has_dagger": True,  # free slot (2e: first dagger takes no slot), so on by default
        "spells": [],
        "mutations": [],
        "permanent_injuries": [],
        "notes": "",
        "portrait": None,
        "level_history": [],
        # Lich / Beastcrafter / pact-holder. See expansions.py.
        "state": expansions.default_wizard_state(),
        # Picks the default portrait only (see default_portrait_name()) — set
        # once here from the creation-page toggle and never shown/editable again.
        "gender": "female" if gender == "female" else "male",
    }


def empty_apprentice(name: str = "", gender: str = "male") -> dict:
    stats = deepcopy(APPRENTICE_BASE)
    return {
        "name": name,
        "level": 0,
        "stats": stats,
        "item_slots": _default_item_slots(WIZARD_DEFAULT_GEAR, APPRENTICE_ITEM_SLOTS),
        "has_dagger": True,
        "mutations": [],
        "permanent_injuries": [],
        "notes": "",
        "portrait": None,
        "gender": "female" if gender == "female" else "male",
    }


def default_homerules() -> dict:
    """Optional house rules. See frostgrave_data.CAPTAIN_* etc. for context.

    Default-value rule: anything taken from a rulebook defaults **on** (a group opts
    the printed rule out), anything devised for this app defaults **off** (a group
    opts the house rule in). Exceptions are deliberate and noted at the flag.
    """
    return {
        # Roster caps, settable at creation for a group that wants a bigger
        # (or smaller) warband than the 2e default — see expansions.max_soldiers/
        # max_specialists, which add their usual bonuses (Chilopendra Soldier,
        # Increased Specialist Soldier Allowance) on top of these.
        "max_soldiers": MAX_SOLDIERS,
        "max_specialists": MAX_SPECIALISTS,
        # "hire" by default because that is the Folio's own rule; "promote" and "both"
        # reach the maintainer-devised promotion path, which stays opt-in.
        "captain_mode": CAPTAIN_MODE_DEFAULT,  # "off" | "hire" | "promote" | "both"
        "captain_hiring_cost": CAPTAIN_HIRING_COST,
        "captain_item_slots": CAPTAIN_ITEM_SLOTS,
        "captain_base_stats": deepcopy(CAPTAIN_BASE),
        # The hired captain's player-chosen +1 to one stat. On by default: it is the
        # rulebook's own hiring rule, not a house addition.
        "captain_bonus_choice_enabled": True,
        "captain_stat_caps": deepcopy(CAPTAIN_STAT_CAPS),
        "captain_stat_absolute_limits": deepcopy(CAPTAIN_STAT_ABSOLUTE_LIMITS),
        "captain_max_level": CAPTAIN_MAX_LEVEL,
        "captain_mind_control": CAPTAIN_MIND_CONTROL_DEFAULT,
        "captain_starting_tricks": CAPTAIN_STARTING_TRICKS,
        # Maintainer-devised, so off by default (see the note at the top of this dict).
        "soldier_leveling_enabled": False,
        # Whether summoned animal companions / constructs may level up when
        # Soldier Leveling is on. Off by default — a group opts summons in
        # rather than out.
        "soldier_leveling_animal_companions": False,
        "soldier_leveling_constructs": False,
        # Off by default: the Permanent Injury Table (page 77) is written for
        # the wizard/apprentice/captain's Survival Roll. Soldiers instead die
        # or are dismissed on a failed roll — a group that wants ordinary
        # soldiers to shrug off a Survival Roll with a lasting injury instead
        # ticks this on.
        "soldier_permanent_injuries_enabled": False,
        # Off by default: ordinary soldiers' item slot is meant for potions
        # and found artefacts/loot, not the mundane Weapon/Missile/Armour/
        # Gear catalog — a soldier's fixed starting kit (its "gear" field)
        # already covers that. A group that wants soldiers to be able to
        # re-equip from the full standard-item catalog ticks this on.
        "soldier_normal_gear_enabled": False,
        # Off by default: the core rules give animal companions and constructs
        # no item slot at all. A group that wants to equip a companion-specific
        # artefact (Bear Armour, Iron Collar, Mind Lock Collar, ...) ticks this
        # on to grant every such creature exactly one slot — still restricted in
        # the dropdown to gear that creature can actually use (free text stays
        # unrestricted, same as every other slot). See
        # expansions.soldier_item_slots().
        "creature_item_slot_enabled": False,
        # General house rule, off by default and not tied to any specific
        # source book: every ordinary human soldier hire (the same "not an
        # animal, construct, demon, or non-human troop type" filter as
        # Giant-Blooded eligibility) gets a free backup dagger, since a
        # single dagger costs no item slot under the core rules. Gear-text
        # only — never touches item_slots. See expansions.free_dagger_gear().
        "free_dagger_enabled": False,
        # Off by default: an escape hatch, not a rule — floods the "Hire
        # soldier" panel with every catalog entry regardless of source book,
        # known spells, wizard state, or vault items, and lets add_soldier()
        # hire any of them. For working around an app oversight (a soldier
        # wrongly gated) or a house rule this app doesn't model. Roster/
        # specialist/legendary caps and gold cost still apply — this only
        # bypasses which *types* are eligible, not warband size or economy.
        "disable_app_mechanics_enabled": False,
        "soldier_max_levels": SOLDIER_MAX_LEVELS,
        "soldier_stat_caps": deepcopy(SOLDIER_STAT_CAPS),
        "promote_captain_cost": PROMOTE_CAPTAIN_COST,
        "promote_captain_bonus": deepcopy(PROMOTE_CAPTAIN_BONUS),
        # On by default despite promotion itself being maintainer-devised: once a group
        # has opted into promoting captains, the promoted one should match a hired one,
        # and captain_bonus_choice_enabled above is on. Nothing here is reachable until
        # captain_mode allows promotion.
        "promote_captain_bonus_choice_enabled": True,
        "promote_captain_item_slots": PROMOTE_CAPTAIN_ITEM_SLOTS,
        "promote_captain_tricks": PROMOTE_CAPTAIN_TRICKS,
        # Off by default: restricts promote_soldier_to_captain to soldiers
        # already counted as specialists (see _soldier_is_specialist) — a
        # group that wants "only your best troops make Captain" ticks this on.
        "promote_captain_specialist_only": False,
        # Per-source-book content toggles (soldiers/creatures/rules from the
        # supplements). On by default — most groups play with everything
        # available rather than opting in book by book.
        "enabled_sources": {book: True for book in SOURCE_BOOKS},
        # Blood Legacy's Giant-Blooded soldier modification (Chapter Three):
        # one soldier per warband may take it (+50gc, -1 Move, -2 Will,
        # +2 Health, Giant-Blooded trait). On by default; needs Blood Legacy
        # switched on to have any effect. See giant_blooded_eligible_type_keys()
        # and set_soldier_giant_blooded() below.
        "giant_blooded_enabled": True,
        # The Red King's Ragged Warbands & Random Recruits (endgame campaign
        # mode): fills the roster to 10 members with Random Recruit Table
        # rolls, bypassing gold/cap checks the way the book allows. Off by
        # default (the one General Rules toggle that stays opt-in — it's an
        # endgame mode, not a baseline rule); needs The Red King switched on
        # to have any effect. Only the roster-filling roll is implemented —
        # the surrounding campaign restrictions (no spending, no dismissing,
        # soldiers lost on a poor survival roll) are shown as reminder text
        # only, same as this app's other per-game upkeep rules. See
        # roll_random_recruits() below.
        "ragged_warbands_enabled": False,
        # Spellcaster Magazine's Monster Hunting: For Fun and Profit (Issue 5):
        # per-monster XP (see data/monster_hunting.json, the Master Monster
        # Table) plus harvestable gc prizes and +1 spell/potion components.
        # On by default, same as every other General Rules toggle; needs
        # Spellcaster Magazine switched on to have any effect. See
        # _monster_hunting_gate() and the functions below it.
        "monster_hunting_enabled": True,
        # Sub-toggle of the above: swaps a Master Monster Table prize that
        # targets a spell/potion this app has no record of (a likely
        # 1st-edition-only component — see frostgrave_data.EDITION1_LOOT_
        # GOLD_VALUE) for a flat gc prize instead, at the point the kill is
        # recorded. On by default, same as monster_hunting_enabled itself.
        "monster_hunting_edition1_loot_gold": True,
        # The Wildwoods' Supply Points (sp) economy + the optional Cargo
        # Transport asset for wilderness campaigns. Off by default (the other
        # General Rules toggle that stays opt-in, alongside Ragged Warbands
        # — it's a wilderness-campaign-specific resource economy rather than
        # a baseline rule); needs The Wildwoods switched on to have any
        # effect. See _wildwoods_supplies_gate() and the functions below it.
        "wildwoods_supplies_enabled": False,
        # House correction for six supplement soldiers costed closer to 1st
        # edition than the rest of the 2e tables. On by default; see
        # expansions.EDITION_2_SOLDIER_COSTS.
        "edition2_soldier_costs": True,
        # Whether school relations read both ways. On by default: the ten core
        # schools' relations are symmetric, and the supplement schools declare
        # theirs one-directionally only because the core rows were never
        # updated to name them back. Off makes a school relate solely to what
        # its own row names — see frostgrave_data.school_relation(). Flipping
        # it recalculates every known spell's Casting Number.
        "school_relations_symmetric": True,
        # Core Rules Optional Rule: Black Market Contacts (p.13) — replaces
        # open buying after a game with 4 rolls on the Treasure Table (one
        # may be swapped for an enabled supplement's own table), resolving
        # each before buying from it. Off by default, an opt-in variant not a
        # baseline rule, same as Ragged Warbands/Wildwoods Supplies. Needs no
        # source book — it's Core Rules. See _black_market_gate() and
        # black_market_roll() below; the actual dice are rolled at the table,
        # this only looks up the row and tracks the 4-roll cap per scenario.
        "black_market_enabled": False,
        # The Shop's Grimoire and Scroll rows take any spell from the enabled
        # books, which is hundreds of entries once a few supplements are on.
        # On by default, narrowing both dropdowns to Core Rules spells; it only
        # trims what the shop offers and never touches what a warband holds.
        # Sits beside the Black Market toggle on the Shop card, so like it, it
        # is read back from storage in update_homerules() rather than from an
        # absent form field.
        "shop_core_spells_only": True,
        # Legendary Soldiers (Issue 4) — a distinct, more expensive troop
        # category with its own wizard-level-gated hiring limit (see
        # expansions.max_legendary_soldiers()). On by default, same as the
        # book's other soldiers.
        "spellcaster_magazine_legendary_soldiers": True,
        # The Dire Hound (Spellcaster Magazine Legendary Soldier) is both a
        # beast and a Legendary, and no book settles which side wins. On, it
        # counts as a hound: it fills the Kennel's extra slot and is exempt
        # from the Beastcrafter surcharge like a war hound. Off, it is an
        # ordinary Legendary Soldier on both counts. One flag for both, so
        # they can never disagree — see expansions.dire_hound_is_hound().
        "dire_hound_counts_as_hound": True,
        # Black Powder Firearms (Issue 1): gates the Musketeer/Coachman/
        # Duellist, and the standalone Pistol/Musket/Blunderbuss items —
        # buy_standard_item(), upgrade_firearm() and app.py's
        # _filtered_standard_items() each check this flag on top of Spellcaster
        # Magazine being switched on, so turning it off hides the Workshop's
        # Firearms panel rather than leaving it visible but non-functional.
        # On by default.
        "firearms_rules_enabled": True,
        # Knightly Orders (Spellcaster Magazine, Issue 1). Needs Spellcaster
        # Magazine switched on in enabled_sources too.
        "knightly_orders_enabled": True,
        # Additional Weapons sub-card: independent on/off switches for three
        # standard weapons that are otherwise deliberately not source-gated
        # (see game_content.load_standard_items()) — a group that wants the
        # Javelineer's/Monk's issued weapon or Ghost Archipelago's Throwing
        # Knife showing up in the item-slot picker turns it on here. Off by
        # default, unlike the rest of this card. See app.py's
        # _filtered_standard_items().
        "javelin_enabled": False,
        "throwing_knife_enabled": False,
        "bladed_staff_enabled": False,
        # Bladed Staff's slot cost isn't specified consistently between
        # printings — on by default at 2 slots (the more common reading);
        # untick for the 1-slot reading instead.
        "bladed_staff_two_slots": True,
        # Blood Legacy's "High-Level Wizards" optional rules (Chapter Three).
        # Each needs Blood Legacy switched on in enabled_sources *and* its own
        # toggle here — the book insists each is agreed to separately. On by
        # default, alongside Blood Legacy itself. See expansions.py's
        # "Blood Legacy: High-Level Wizards" section for what each one does.
        "hlw_specialist_allowance": True,
        "hlw_item_slots": True,
        "hlw_max_health": True,
        "hlw_casting_min": True,
        "hlw_alt_xp": True,
        # Advanced Spellcraft's optional spellcasting rules, one toggle each,
        # read together with the book's own toggle. Forgetting Spells is the
        # exception that starts off: the book sets it apart as "a much larger,
        # more fundamental change" (p.15).
        **{f"as_{rid}": rid != "forgetting_spells" for rid in SPELLCRAFT_RULE_IDS},
        # Wizard stat limits: the hard ceilings a wizard's level-ups run into.
        # Level is unlimited by default (2e core doesn't actually cap it — the
        # 40 figure below is only the starting point if a group ticks a limit
        # on); Fight/Shoot/Will/Health/min Casting Number default to the 2e
        # core caps. Blood Legacy's Increased Maximum Health and Lower Casting
        # Number Minimum stack their bonuses on top of whatever is set here —
        # see expansions.wizard_stat_caps() / casting_number_minimum().
        "wizard_level_cap": {"limit": MAX_WIZARD_LEVEL, "unlimited": True},
        "wizard_stat_limits": deepcopy(WIZARD_STAT_LIMITS_DEFAULT),
        "wizard_min_casting_number": WIZARD_MIN_CASTING_NUMBER_DEFAULT,
    }


def playable_schools(wb: dict | None = None) -> list[str]:
    """Schools a wizard may actually be. The five Pentangle schools join the ten
    core ones once The Maze of Malcor is on; Fire Giant and Vampire once Blood
    Legacy is on; Rangifer once Spellcaster Magazine is on. No separate
    "playable" homerule any more — a group that wants only the ten standard
    schools uses the "Standard Wizards only" toggle on the creation page
    instead (app.py's _new_schools()), which never touches this list."""
    hr = (wb or {}).get("homerules") or {}
    es = hr.get("enabled_sources") or {}
    schools = list(SCHOOLS)
    if es.get("The Maze of Malcor"):
        schools += list(PENTANGLE_SCHOOLS)
    if es.get("Blood Legacy"):
        schools += ["Fire Giant", "Vampire"]
    if es.get("Spellcaster Magazine"):
        schools.append("Rangifer")
    return schools


def school_symmetry(wb: dict) -> bool:
    """Whether this warband's world reads school relations both ways. Pass into
    frostgrave_data.school_relation()/cn_penalty() — never read the homerule at
    the call site."""
    hr = wb.get("homerules") or {}
    return hr.get("school_relations_symmetric", True) is not False


def enabled_sources(wb: dict) -> set[str]:
    """Source-book names whose extra content is switched on for this warband
    (Core Rules is always implicitly included)."""
    hr = wb.get("homerules") or {}
    es = hr.get("enabled_sources") or {}
    return {"Core Rules"} | {book for book in SOURCE_BOOKS if es.get(book)}


def soldier_from_book_enabled(wb: dict, source: str, type_key: str = "") -> bool:
    """Whether soldiers from a source book may be hired, beyond the book
    itself being switched on.

    Only Spellcaster Magazine narrows further, and only for the two troop
    classes that carry their own rules: Legendary Soldiers and the
    firearm-armed ones each ride on the toggle for the rule that introduces
    them. Everything else the magazine prints is gated by the book toggle
    alone — the extra "allow its soldiers" flag it used to need was a third
    switch for the same decision.
    """
    if source != "Spellcaster Magazine":
        return True
    hr = wb.get("homerules") or {}
    if type_key in LEGENDARY_SOLDIER_TYPE_KEYS:
        return hr.get("spellcaster_magazine_legendary_soldiers", True)
    if type_key in FIREARM_SOLDIER_TYPE_KEYS:
        return hr.get("firearms_rules_enabled", True)
    return True


def soldier_source_allowed(wb: dict, type_key: str) -> bool:
    """Whether a soldier type may be hired given this warband's source toggles."""
    info = get_soldier(type_key)
    if not info:
        return False
    src = info.get("source", "Core Rules")
    return src in enabled_sources(wb) and soldier_from_book_enabled(wb, src, type_key)


def empty_captain(
    name: str = "", homerules: dict | None = None, origin: str = "hired", gender: str = "male"
) -> dict:
    hr = homerules or default_homerules()
    stats = deepcopy(hr.get("captain_base_stats") or CAPTAIN_BASE)
    n = int(hr.get("captain_item_slots", CAPTAIN_ITEM_SLOTS))
    return {
        "name": name,
        "stats": stats,
        "bonus_extra_stat": None,  # one of LEVELUP_STATS | None (hire/promote +1 pick)
        "item_slots": _default_item_slots(CAPTAIN_DEFAULT_GEAR, n),
        "has_dagger": True,
        "notes": "",
        "portrait": None,
        # Only ever picks the default art (captain.png / captain_female.png)
        # for a hired captain with no custom picture — a promoted captain's
        # type_key look (empty_captain() isn't even called there) takes
        # priority regardless, same as the pre-gender default did.
        "gender": gender if gender == "female" else "male",
        "xp": 0,
        "level": 0,
        "levelup_counts": {s: 0 for s in LEVELUP_STATS},
        "level_history": [],
        "origin": origin,  # "hired" | "promoted"
        "known_tricks": [],  # list of CAPTAIN_TRICK ids
        "mutations": [],
        "permanent_injuries": [],
    }


def captain_effective_stats(wb: dict, cap: dict) -> dict:
    """Base captain stats plus Armour/Move bonuses from equipped Shield/Armour items.
    Computed fresh from item_slots every time rather than stored — Armour and Move
    aren't level-up stats, so there's no persisted value that could drift out of
    sync with whatever the captain currently has equipped. If the captain is
    currently riding the warband's horse, Armour is floored at
    expansions.MOUNTED_ARMOUR_FLOOR after the item bonus is added, so equipping
    (or removing) Armour after mounting can't dodge or double-dip the floor."""
    stats = dict(cap.get("stats") or {})
    bonus = equipment_bonuses(cap.get("item_slots") or [])
    stats["armour"] = int(stats.get("armour", 0)) + bonus["armour"]
    if expansions.is_horse_rider(wb, "captain"):
        stats["armour"] = max(expansions.MOUNTED_ARMOUR_FLOOR, stats["armour"])
    stats["move"] = int(stats.get("move", 0)) + bonus["move"]
    stats["fight"] = int(stats.get("fight", 0)) + bonus["fight"]
    stats["shoot"] = int(stats.get("shoot", 0)) + bonus["shoot"]
    stats["will"] = int(stats.get("will", 0)) + bonus["will"]
    return expansions.apply_hunger_penalty(stats, cap.get("status"))


def wizard_effective_stats(wb: dict) -> dict:
    """The wizard's stats as they play, with any wizard-state bonus folded in
    (e.g. Beastcrafter III's Fast/Scales animal feature). Lives here rather than
    in app.py (G6) so pdf_export.py can use the same numbers the web UI shows,
    instead of reading raw stats and printing a wrong roster. See
    captain_effective_stats() for why the Mounted Armour floor is applied here
    rather than baked into the stored stat at mount_horse() time."""
    stats = dict((wb.get("wizard") or {}).get("stats") or {})
    for stat, amount in expansions.wizard_state_stat_bonus(wb).items():
        stats[stat] = int(stats.get(stat, 0)) + amount
    if expansions.is_horse_rider(wb, "wizard"):
        stats["armour"] = max(expansions.MOUNTED_ARMOUR_FLOOR, int(stats.get("armour", 0)))
    return expansions.apply_hunger_penalty(stats, (wb.get("wizard") or {}).get("status"))


def _record_stat_offset(record: dict, delta: dict | None) -> dict[str, int]:
    """Net {stat: change} one recorded grave mutation / permanent injury applied.

    Prefers a stored "stat_offsets" (add_mutation() writes one for the
    apprentice) and otherwise replays the table row's stat_delta against the
    record's own "stat_backup" of pre-event values, so an entry recorded before
    offsets were stored still answers correctly. Replaying is why the delta has
    to come from the table rather than be inverted from the after-value: a
    "Health halved" multiply/round op isn't reversible on its own.
    """
    if record.get("prosthetic"):
        # An Animated-Prosthetic-fitted injury's penalty is cancelled in the
        # stored stats (set_permanent_injury_prosthetic), so it contributes
        # nothing here.
        return {}
    stored = record.get("stat_offsets")
    if isinstance(stored, dict) and stored:
        return {k: _as_int(v, 0) for k, v in stored.items()}
    backup = record.get("stat_backup") or {}
    if not backup or not delta:
        return {}
    after = {k: _as_int(v, 0) for k, v in backup.items()}
    _apply_mutation_stat_delta(
        lambda k: after.get(k, 0), lambda k, v: after.__setitem__(k, v), delta
    )
    return {k: after[k] - _as_int(v, 0) for k, v in backup.items() if k in after}


def figure_stat_offsets(figure: dict) -> dict[str, int]:
    """Net {stat: change} this figure's grave mutations and permanent injuries
    have already applied to its stored stats. Subtract it to recover the stat
    line the figure would have without them."""
    out: dict[str, int] = {}
    table = grave_mutations_by_number()
    records = [
        (m, (table.get(_as_int(m.get("number"), 0)) or {}).get("stat_delta"))
        for m in figure.get("mutations") or []
    ] + [
        (i, (PERMANENT_INJURY_BY_ID.get(i.get("id")) or {}).get("stat_delta"))
        for i in figure.get("permanent_injuries") or []
    ]
    for record, delta in records:
        for stat, amount in _record_stat_offset(record, delta).items():
            out[stat] = out.get(stat, 0) + amount
    return out


def figure_injury_penalties(figure: dict) -> dict[str, int]:
    """{stat: penalty} (positive) that unhealed permanent injuries are costing
    this figure. Stat lines print the base value in brackets beside it."""
    out: dict[str, int] = {}
    for i in figure.get("permanent_injuries") or []:
        delta = (PERMANENT_INJURY_BY_ID.get(i.get("id")) or {}).get("stat_delta")
        for stat, amount in _record_stat_offset(i, delta).items():
            out[stat] = out.get(stat, 0) - amount
    return {k: v for k, v in out.items() if v > 0}


def sync_apprentice(wb: dict) -> None:
    """Apprentice stats from wizard (2e p.27): M same, F-2, S same, A10, W-2, H-2."""
    ap = wb.get("apprentice")
    wiz = wb.get("wizard") or {}
    if not ap or not wiz:
        return
    wstats = wiz.get("stats") or WIZARD_BASE
    # The wizard's *base* line: a grave mutation or permanent injury he suffered
    # is his own misfortune and must not propagate down the derivation to an
    # apprentice who was never there, so its recorded offset is backed out
    # before the p.27 offsets are applied.
    woff = figure_stat_offsets(wiz)
    # Likewise the horse's Mounted Modifier, which mount_horse() wrote into the
    # wizard's stored stats: only the rider is in the saddle.
    if expansions.is_horse_rider(wb, "wizard"):
        for stat, amount in _rider_mount_delta(wb, wb["horse"]["rider"]).items():
            woff[stat] = woff.get(stat, 0) + amount

    def wbase(stat: str, fallback: int) -> int:
        return int(wstats.get(stat, fallback)) - woff.get(stat, 0)

    ap_stats = {
        "move": wbase("move", 6),
        "fight": wbase("fight", 2) - 2,
        "shoot": wbase("shoot", 0),
        "armour": 10,
        "will": wbase("will", 4) - 2,
        "health": max(1, wbase("health", 14) - 2),  # starting: 14-2 = 12
    }
    # Re-apply the apprentice's own mutations and permanent injuries on top of
    # the derived base (G1) — without this, add_apprentice_mutation()'s and
    # add_apprentice_permanent_injury()'s effects are discarded the moment
    # sync_apprentice() runs again on the next save.
    for stat, offset in figure_stat_offsets(ap).items():
        if stat in ap_stats:
            ap_stats[stat] += offset
    # Re-apply the warband horse's Mounted Modifier for the same reason as the
    # mutation offsets above: mount_horse() writes it into ap["stats"], and this
    # rebuild would otherwise discard it, leaving a mounted apprentice showing
    # her on-foot Move and Fight. Taken from the current delta rather than from
    # what was applied at mount time, since that value is exactly what this
    # rebuild destroys — so an Advanced Horsemanship upgrade bought mid-mount
    # reaches her a game earlier than it does the other riders.
    if expansions.is_horse_rider(wb, "apprentice"):
        for stat, delta in expansions.horse_mount_delta(wb).items():
            if stat in ap_stats:
                ap_stats[stat] += delta
    ap_stats = expansions.apply_hunger_penalty(ap_stats, ap.get("status"))
    for stat in ap_stats:
        ap_stats[stat] = max(1, ap_stats[stat]) if stat == "health" else max(0, ap_stats[stat])
    ap["stats"] = ap_stats
    ap["level"] = int(wiz.get("level", 0)) // 2
    ap.setdefault("has_dagger", True)
    ap["item_slots"] = normalize_item_slots(
        ap.get("item_slots", ap.get("items")), expansions.apprentice_item_slots(wb)
    )


def unmounted_effective_stats(wb: dict) -> dict | None:
    """Move/Fight/Armour the current rider would have on foot, or None if
    nobody is mounted.

    mount_horse() backs up the *base* stats, so rider["backup"] carries none of
    the equipment or wizard-state bonuses the effective stats do. Showing that
    backup next to an effective figure compared two different things: a captain
    in heavy armour and shield read "10 (11)" — a bare base 10 against an
    equipped, mounted 11 — where both halves should have counted his gear and
    read "13 (11)". The same bonuses each *_effective_stats() applies are added
    back here, from the same sources.

    No Mounted Armour floor: this is the figure on foot, where it doesn't apply.
    """
    rider = ((wb.get("horse") or {}).get("rider")) or None
    if not rider:
        return None
    kind = rider.get("kind")
    if kind == "wizard":
        figure = wb.get("wizard") or {}
        bonus = expansions.wizard_state_stat_bonus(wb)
    elif kind == "apprentice":
        figure = wb.get("apprentice") or {}
        bonus = expansions.wizard_state_stat_bonus(wb)
    elif kind == "captain":
        figure = wb.get("captain") or {}
        bonus = equipment_bonuses(figure.get("item_slots") or [])
    else:
        figure = next(
            (s for s in wb.get("soldiers") or [] if s.get("id") == rider.get("soldier_id")), {}
        )
        bonus = equipment_bonuses(figure.get("item_slots") or [])
    # Today's stats minus the mount, not the snapshot taken when the figure
    # climbed on: that snapshot goes stale the moment anything else changes a
    # stat mid-ride, and would show the on-foot Move a mutation has since
    # raised as the old value.
    stats = figure.get("stats") or {}
    delta = _rider_mount_delta(wb, rider)
    return {
        stat: _as_int(stats.get(stat), 0) - _as_int(delta.get(stat), 0) + int(bonus.get(stat, 0))
        for stat in ("move", "fight", "armour")
    }


def apprentice_effective_stats(wb: dict) -> dict:
    """The apprentice's stored stats, with the Animal Feature he shares with a
    Beastcrafter III wizard, and the Mounted Armour floor applied if
    currently riding the warband's horse. Computed fresh rather than baked
    into the stored stat at mount time — sync_apprentice() fully rebuilds
    ap['stats'] from the wizard elsewhere, so a value written once at mount
    time can't be relied on to still reflect the mount penalty later; reading
    it dynamically here (same idiom as captain_effective_stats()) means the
    floor is always correct regardless of when it's checked."""
    ap = wb.get("apprentice") or {}
    stats = dict(ap.get("stats") or {})
    for stat, amount in expansions.wizard_state_stat_bonus(wb).items():
        stats[stat] = int(stats.get(stat, 0)) + amount
    if expansions.is_horse_rider(wb, "apprentice"):
        stats["armour"] = max(expansions.MOUNTED_ARMOUR_FLOOR, int(stats.get("armour", 0)))
    return stats


def spells_from_keys(
    keys: list[str], wizard_school: str, symmetric: bool = True
) -> list[dict]:
    """Build spell list with base CN and effective CN for this wizard."""
    spells = []
    for key in keys:
        sp = resolve_spell(key)
        if not sp:
            continue
        base = int(sp["cn"])
        pen = cn_penalty(wizard_school, sp["school"], symmetric)
        spells.append(
            {
                "id": sp["id"],
                "name": sp["name"],
                "school": sp["school"],
                "base_cn": base,
                "cn_penalty": pen,
                "cn": base + pen,  # effective casting number for this wizard
                "type": sp["type"],
                "relation": school_relation(wizard_school, sp["school"], symmetric),
                **({"description": sp["description"]} if is_custom_spell(sp) else {}),
            }
        )
    return spells


def recompute_spell_cns(wb: dict) -> None:
    """Refresh effective CN if school changed or spells improved."""
    wiz = wb.get("wizard") or {}
    school = wiz.get("school") or "Elementalist"
    symmetric = school_symmetry(wb)
    for s in wiz.get("spells") or []:
        base = int(s.get("base_cn", s.get("cn", 10)))
        # If spell was improved, base_cn is original, cn may be lower than base+penalty
        # Store improvements as cn_bonus (negative reduction)
        pen = cn_penalty(school, s.get("school", school), symmetric)
        improve = int(s.get("cn_improve", 0))  # number of -1 improvements
        s["cn_penalty"] = pen
        s["relation"] = school_relation(school, s.get("school", school), symmetric)
        s["base_cn"] = base
        s["cn"] = max(expansions.casting_number_minimum(wb), base + pen - improve)


def _validate_rangifer_starting_spells(
    spell_keys: list[str], sources: set[str] | None
) -> tuple[bool, str]:
    """Rangifer Shaman starting spells (Spellcaster Magazine, Issue 3, p.10):
    exactly 4, all from the Rangifer Spell List, no own/aligned/neutral split."""
    if len(spell_keys) != RANGIFER_STARTING_SPELL_COUNT:
        return False, f"Pick exactly {RANGIFER_STARTING_SPELL_COUNT} spells (got {len(spell_keys)})."
    if len(set(spell_keys)) != len(spell_keys):
        return False, "Duplicate spells selected."
    allowed_sources = sources or {"Core Rules"}
    for key in spell_keys:
        sp = find_spell(key)
        if not sp:
            return False, f"Unknown spell: {key}"
        if sp["school"] != "Rangifer":
            return False, "A Rangifer Shaman may only pick spells from the Rangifer Spell List."
        if sp["source"] not in allowed_sources:
            return False, (
                f"{sp['name']} is from {sp['source']}; switch that source book on to take it."
            )
    return True, "OK"


def validate_starting_spells(
    school: str, spell_keys: list[str], sources: set[str] | None = None
) -> tuple[bool, str]:
    """2e Choosing Spells p.24: 3 own, 1 each aligned, 2 neutral (diff schools), no opposed.

    `sources` is the set of source books switched on for the warband being created;
    supplement spells from a book that is off cannot be taken. Defaults to Core
    Rules only. Spell-only schools (Beastcrafter) are excluded automatically by the
    own/aligned/neutral check further down.

    Rangifer is a completely different rule (Spellcaster Magazine, Issue 3): 4
    spells, all from the Rangifer Spell List, no aligned/neutral cross-school
    picks at all — SCHOOL_RELATIONS["Rangifer"] (neutral: every other school)
    describes an *ordinary* wizard learning Rangifer spells as a neutral pick,
    not the Shaman's own rule, so it's deliberately not reused below.
    """
    if school == "Rangifer":
        return _validate_rangifer_starting_spells(spell_keys, sources)
    if len(spell_keys) != STARTING_SPELL_COUNT:
        return False, f"Pick exactly {STARTING_SPELL_COUNT} spells (got {len(spell_keys)})."
    if len(set(spell_keys)) != len(spell_keys):
        return False, "Duplicate spells selected."

    rel = SCHOOL_RELATIONS.get(school)
    if not rel:
        return False, "Invalid school."

    allowed_sources = sources or {"Core Rules"}
    by_school: dict[str, int] = {}
    for key in spell_keys:
        sp = find_spell(key)
        if not sp:
            return False, f"Unknown spell: {key}"
        if sp["source"] not in allowed_sources:
            return False, (
                f"{sp['name']} is from {sp['source']}; switch that source book on to take it."
            )
        by_school[sp["school"]] = by_school.get(sp["school"], 0) + 1

    # No opposed
    opp = rel["opposed"]
    bad_opp = [o for o in opp if by_school.get(o, 0) > 0]
    if bad_opp:
        return False, f"Starting wizards cannot take spells from opposed school(s) ({', '.join(bad_opp)})."

    # Own: exactly 3
    own_n = by_school.get(school, 0)
    if own_n != OWN_SCHOOL_SPELLS:
        return False, f"Need exactly {OWN_SCHOOL_SPELLS} spells from {school} (have {own_n})."

    # Each aligned: exactly 1
    for al in rel["aligned"]:
        n = by_school.get(al, 0)
        if n != ALIGNED_SCHOOL_SPELLS:
            return False, f"Need exactly 1 spell from aligned school {al} (have {n})."

    # Neutrals: whatever is left of the 8, one each from different schools.
    # Derived rather than hardcoded to NEUTRAL_SPELLS because a Pentangle school
    # has two aligned schools where a core school has three — so playing one
    # leaves three neutral picks instead of two, still totalling 8.
    n_neutral = STARTING_SPELL_COUNT - OWN_SCHOOL_SPELLS - len(rel["aligned"]) * ALIGNED_SCHOOL_SPELLS
    neutral_picks = {s: n for s, n in by_school.items() if s in rel["neutral"]}
    total_neutral = sum(neutral_picks.values())
    if total_neutral != n_neutral:
        return False, f"Need exactly {n_neutral} spells from neutral schools (have {total_neutral})."
    if any(n != 1 for n in neutral_picks.values()) or len(neutral_picks) != n_neutral:
        return False, f"Pick the {n_neutral} neutral spells from {n_neutral} different neutral schools."

    # No extras
    allowed = {school, *rel["aligned"], *rel["neutral"]}
    for s in by_school:
        if s not in allowed:
            return False, f"Spell school {s} is not allowed at creation."

    return True, "OK"


# Name pools for the "Random wizard" button and the per-field random-name
# buttons on the creation page — invented for this app (not from the
# rulebook), evoking the setting (a frozen, fallen city) without being tied
# to any one school. The player can always edit the result before accepting.
RANDOM_WARBAND_NAMES = [
    "The Crimson Compact", "The Frozen Drift", "The Crimson Reliquary",
    "The Hollow Thaw", "The Winter Standard", "The Cracked Legion",
    "The Shattered Oath", "The Wayfarer's Compact", "The Withered Compact",
    "The Pale Chapter", "The Nameless Compact", "The Grim Thaw", "The Last Guild",
    "The Last Crown", "The Drifting Ledger", "The Northwind Spire",
    "The Salt Standard", "The Bleak Thaw", "The Wayfarer's Drift",
    "The Wandering Vault", "The Grey Snow", "The Nameless Watch", "The Long Coven",
    "The Wayfarer's Pact", "The Salt Circle", "The Grim Compact", "The Last Company",
    "The Frostbound Ledger", "The Ice-Bound Crest", "The Cursed Compact",
    "The Shattered Circle", "The Drifting Host", "The Wandering Ledger",
    "The Grim Reliquary", "The Sunken Order", "The Ice-Bound Chapter",
    "The Sunken Thaw", "The Undying Company", "The Crimson Pact", "The Cursed Oath",
    "The Gilded Legion", "The Withered Chapter", "The Ruined Vanguard",
    "The Bonefire Spire", "The Frozen Company", "The Gilded Host", "The Grim Order",
    "The Last Standard", "The Iron Fellowship", "The Nameless Crest", "The Long Vault",
    "The Bleak Coven", "The Grey Legion", "The Bonefire Thaw", "The Winter Vanguard",
    "The Forsaken Ruinseekers", "The Gilded Compact", "The Cracked Retinue",
    "The Drifting Guild", "The Northwind Snow", "The Nameless Retinue",
    "The Withered Coven", "The Ruined Oath", "The Crimson Company", "The Cursed Watch",
    "The Ashfall Oath", "The Silent Ledger", "The Ruined Watch", "The Lost Crown",
    "The Long Wanderers", "The Wayfarer's Guild", "The Gilded Retinue",
    "The Winter Compact", "The Sunken Standard", "The Withered Oath",
    "The Salt Reliquary", "The Broken Vanguard", "The Cursed Crest",
    "The Ruined Cohort", "The Long Compact", "The Eternal Compact",
    "The Wandering Reliquary", "The Salt Cabal", "The Lost Circle",
    "The Forsaken Guild", "The Frozen Ledger", "The Grey Ledger", "The Iron Crown",
    "The Undying Brotherhood", "The Lost Oath", "The Frozen Wanderers",
    "The Silent Ruinseekers", "The Ice-Bound Cohort", "The Eternal Chapter",
    "The Wandering Compact", "The Withered Snow", "The Winter Wanderers",
    "The Nameless Chapter", "The Winter Cohort", "The Broken Drift",
    "The Veiled Ruinseekers", "The Nameless Hand", "The Grim Vault",
    "The Broken Cabal", "The Silent Thaw", "The Bleak Expedition",
    "The Hollow Solstice", "The Undying Snow", "The Wandering Lantern",
    "The Hollow Company", "The Iron Oath", "The Bonefire Host", "The Veiled Spire",
    "The Bleak Crown", "The Frozen Crown", "The Pale Ledger", "The Ashfall Host",
    "The Forsaken Standard", "The Frostbound Chapter", "The Frozen Spire",
    "The Ashfall Solstice", "The Bonefire Cabal", "The Crimson Solstice",
    "The Frozen Reliquary", "The Grey Solstice", "The Winter Snow", "The Iron Snow",
    "The Undying Order", "The Eternal Legion", "The Wandering Cohort",
    "The Wayfarer's Watch", "The Long Brotherhood", "The Forsaken Pact",
    "The Silent Cabal", "The Salt Drift", "The Shattered Watch", "The Drifting Hand",
    "The Cracked Guild", "The Grim Oath", "The Drifting Thaw", "The Silent Snow",
    "The Northwind Retinue", "The Winter Cabal", "The Eternal Retinue",
    "The Cursed Retinue", "The Last Legion", "The Bonefire Expedition",
    "The Nameless Order", "The Undying Coven", "The Bleak Drift",
    "The Northwind Coven", "The Grim Ledger", "The Withered Cohort",
    "The Northwind Chapter", "The Frostbound Guild", "The Nameless Reliquary",
    "The Pale Company", "The Silent Solstice", "The Long Ruinseekers",
    "The Northwind Hand", "The Wayfarer's Spire", "The Last Order",
    "The Gilded Company", "The Ice-Bound Ruinseekers", "The Ashfall Order",
    "The Lost Compact", "The Nameless Cohort", "The Long Spire", "The Bleak Cohort",
    "The Frozen Retinue", "The Frozen Vault", "The Nameless Circle",
    "The Frostbound Thaw", "The Ashfall Wanderers", "The Long Reliquary",
    "The Silent Legion", "The Ice-Bound Crown", "The Winter Thaw", "The Pale Cohort",
    "The Cracked Vanguard", "The Lost Host", "The Drifting Vanguard",
    "The Cursed Crown", "The Gilded Guild", "The Wandering Company",
    "The Ruined Solstice", "The Withered Reliquary", "The Withered Ledger",
    "The Bonefire Cohort", "The Drifting Order", "The Grey Drift",
    "The Drifting Ruinseekers", "The Ice-Bound Coven", "The Bleak Crest",
    "The Hollow Lantern", "The Hollow Drift", "The Ruined Snow", "The Grey Compact",
    "The Long Pact", "The Sunken Crown",
]
RANDOM_WIZARD_NAMES_MALE = [
    "Percy Thorne", "Falk", "Nils", "Nils Frost", "Roderic", "Quen", "Morvain Isley",
    "Jorund", "Tobin", "Urien Quill", "Dain Moss", "Ivor Fenn", "Eldric", "Kael",
    "Idris", "Corvinus", "Varin Sable", "Nils Falk", "Selwyn Drake", "Wystan Pryde",
    "Orin Falk", "Edric Isley", "Gustav", "Frode", "Farrin", "Eldric Lark",
    "Edric Fenn", "Grendric Marrow", "Joric Corvine", "Morvain", "Ivor", "Alaric",
    "Magnus", "Osric", "Pellan Rill", "Magnus Wick", "Alaric Thorne", "Cormac",
    "Xaver", "Waldric", "Urien", "Yannick", "Kael Moss", "Vidar Wick", "Jorund Vane",
    "Marlowe", "Baldemar Winters", "Baldemar", "Yorick", "Edric Gray", "Bran", "Ulric",
    "Marlowe Grey", "Magnus Frost", "Rutger Vane", "Leofric Cade", "Godric Hollow",
    "Zarek", "Tobin Quill", "Morvain Rill", "Varin Vane", "Hagen", "Farrin Oakes",
    "Thaddeus Pryde", "Godric", "Idris Fenn", "Aldous Rook", "Ivor Ash", "Vidar Marsh",
    "Edric", "Idris Marsh", "Frode Fenn", "Halvard Grey", "Leofric Hollow",
    "Idris Winters", "Draven Wolfe", "Draven Grey", "Fenrick", "Magnus Lark",
    "Quintus", "Loris Thorne", "Pellan", "Cedric", "Joric Hale", "Percy",
    "Erasmus Sorrow", "Corvan", "Loris Cade", "Draven Ash", "Corvan Keane", "Aldous",
    "Percy Hale", "Branick", "Devric", "Xaver Grey", "Draven", "Tobin Hollow", "Joric",
    "Yorick Corvine", "Norin Pryde", "Halric", "Rutger", "Xaver Vance", "Norin Sorrow",
    "Sten", "Quen Marsh", "Silas Rill", "Corvan Vane", "Halvard", "Farrin Fenn",
    "Gustav Marrow", "Godric Rill", "Wystan", "Grendric", "Kaspar", "Grendric Rook",
    "Nils Keane", "Aldous Gray", "Silas Pryde", "Leofric", "Yorick Lark",
    "Hagen Marsh", "Corvan Rill", "Erasmus Thorne", "Norin Wren", "Gustav Quist",
    "Dain Thorne", "Erasmus", "Baldemar Fenn", "Halric Cade", "Jorund Corvine",
    "Merek", "Varin", "Grendric Gray", "Gustav Ash", "Aldous Marrow", "Alaric Moss",
    "Merek Keane", "Falk Keane", "Baldemar Hollow", "Roderic Rill", "Halric Vance",
    "Dain", "Silas", "Hagen Sorrow", "Roderic Ash", "Grendric Ash", "Yannick Fenn",
    "Selwyn", "Ivor Oakes", "Cedric Fenn", "Farrin Pike", "Percy Marrow", "Nils Hale",
    "Nils Corvine", "Merek Hale", "Vidar", "Aldous Hale", "Loris", "Corvinus Falk",
    "Roderic Winters", "Branick Isley", "Gustav Winters", "Merek Moss", "Idris Quist",
    "Silas Marsh", "Frode Quist", "Percy Harrow", "Ulric Winters", "Thaddeus Hale",
    "Halric Cole", "Thaddeus", "Eldric Thorne", "Zarek Corvine", "Bran Wren",
    "Morvain Oakes", "Waldric Marsh", "Sten Wolfe", "Zarek Fenn", "Baldemar Marsh",
    "Idris Sable", "Quintus Thorne", "Yannick Cade", "Norin", "Marlowe Wolfe",
    "Baldemar Oakes", "Baldemar Cole", "Urien Rook", "Baldemar Wolfe", "Quen Sable",
    "Idris Thorne", "Gustav Lark", "Kaspar Winters", "Cedric Rill", "Farrin Gray",
    "Percy Pryde", "Fenrick Wick", "Dain Frost", "Devric Winters", "Morvain Harrow",
]
RANDOM_WIZARD_NAMES_FEMALE = [
    "Thessaly Moss", "Elsbeth", "Nessa Vane", "Ondine Ash", "Zelda", "Mira Keane",
    "Orla Moss", "Drusilla", "Sorrel Hollow", "Zelda Grey", "Ondine", "Quilla Sable",
    "Isolde", "Fenna", "Kirsi Cade", "Kirsi Hale", "Talia Cole", "Sigrid Fenn",
    "Kirsi", "Ilsa", "Freya Isley", "Coraline Sable", "Sigrid Keane", "Freya Wick",
    "Hilde Cade", "Dagny Lark", "Liora", "Jora Vance", "Brianna", "Marnie", "Nadia",
    "Wynne Wolfe", "Jovanka Pike", "Odalys", "Sigrid Frost", "Zelda Wick",
    "Orla Locke", "Katla", "Vasilisa", "Ines Moss", "Runa Keane", "Ithra",
    "Lark Corvine", "Solveig Cole", "Sigrid Wick", "Kirsi Gray", "Solveig",
    "Katla Thorne", "Ines Marsh", "Thessaly", "Jora Thorne", "Orla Pike",
    "Marnie Rook", "Petra", "Sorrel Sorrow", "Hilde", "Orla", "Petra Winters",
    "Ulrike", "Liora Cade", "Lysenne Hollow", "Lark Rook", "Una Quist", "Jora Sorrow",
    "Una", "Elsbeth Fenn", "Zofia Frost", "Verena", "Sigrid Oakes", "Zofia",
    "Elsbeth Isley", "Elowen", "Greta", "Tamsin", "Jora", "Katla Cade", "Yseult",
    "Helka Rook", "Nadia Vance", "Astrid Wren", "Linnea", "Thyra Wick", "Talia Cade",
    "Morwenna", "Wynne", "Yseult Winters", "Thyra Keane", "Vasilisa Cade", "Cera",
    "Vesper", "Talia", "Mira", "Wrenna Winters", "Runa Thorne", "Vesper Falk", "Ines",
    "Wrenna Wick", "Isolde Falk", "Lysenne Pike", "Marnie Hale", "Perdita Wick",
    "Coraline Quist", "Ithra Cole", "Astrid", "Zelda Winters", "Mira Frost", "Wrenna",
    "Tamsin Grey", "Odalys Quist", "Ithra Pike", "Lark", "Ithra Grey", "Vesper Pryde",
    "Freya", "Coraline", "Yseult Locke", "Linnea Thorne", "Nadia Ash", "Ravenna",
    "Talia Thorne", "Tamsin Gray", "Sorrel", "Cera Marsh", "Liora Sorrow", "Vesna",
    "Thyra", "Brigid", "Helka", "Elsbeth North", "Nadia Isley", "Liora Pike", "Sigrid",
    "Liora Marsh", "Jora Marrow", "Quilla", "Lysenne Vane", "Brigid Pryde", "Yara",
    "Gisela Frost", "Brianna Quist", "Gisela", "Wren", "Helka Thorne", "Talia Moss",
    "Lysenne", "Greta Vance", "Perdita", "Ines Locke", "Zelda Hollow", "Ondine Wren",
    "Ondine Hollow", "Odalys Vance", "Elowen Gray", "Zelda Fenn", "Solveig Falk",
    "Tamsin Pryde", "Hilde Gray", "Brigid Cade", "Sable", "Liora Sable",
    "Elsbeth Wolfe", "Fenna Sorrow", "Runa", "Wynne Rill", "Thessaly Keane",
    "Nessa Moss", "Gisela Thorne", "Zofia Marrow", "Wynne Vane", "Lysenne Marsh",
    "Odalys Hale", "Linnea Grey", "Vesper Hollow", "Jovanka", "Thessaly Wick",
    "Wynne Hollow", "Gisela Pryde", "Adelheid", "Zofia Quist", "Zelda Sorrow",
    "Cera Falk", "Elowen Moss", "Elsbeth Gray", "Isolde Grey", "Isolde Keane",
    "Verena Wolfe", "Nessa", "Runa Sorrow", "Sorrel Harrow", "Helka Pryde",
    "Solveig Isley", "Thyra Grey", "Fenna Falk", "Elsbeth Pike", "Solveig Hollow",
    "Marnie Sable", "Solveig Corvine", "Vesna Vance", "Verena Falk", "Vasilisa Pryde",
]
# random_core_wizard() (the big "Random wizard" button) doesn't ask a gender
# up front, so it draws from both pools combined.
RANDOM_WIZARD_NAMES = RANDOM_WIZARD_NAMES_MALE + RANDOM_WIZARD_NAMES_FEMALE
RANDOM_APPRENTICE_NAMES_MALE = [
    "Rye Vane", "Rooke Rook", "Crispin Gray", "Rowan", "Loach", "Quill Rill",
    "Wendel Thorne", "Hobb Frost", "Wendel", "Wick", "Jasper Moss", "Wilfrid Oakes",
    "Tuck Rook", "Fitch Quist", "Tuck Thorne", "Elton", "Crispin Lark", "Otto Moss",
    "Vance Cole", "Tuck Cole", "Moth Lark", "Farris Winters", "Gideon Frost",
    "Ives Cole", "Ashwin", "Otto", "Quill Gray", "Sedge Fenn", "Corin Rook",
    "Quill Frost", "Hobb", "Gideon Marsh", "Twig", "Ambrose Oakes", "Alder Quist",
    "Barnaby Cade", "Farris Thorne", "Wren", "Merric Fenn", "Finch", "Crispin Cole",
    "Finch Cade", "Merric Lark", "Osten Vane", "Gable Pike", "Elton Fenn", "Farris",
    "Pell Pike", "Nye Sable", "Jory Oakes", "Silas", "Rye", "Sprig Thorne",
    "Loach Thorne", "Fitch", "Farris Lark", "Osten Rook", "Perrin Fenn", "Hobb Fenn",
    "Dash Pike", "Ives Pike", "Rowan Sable", "Hobbes Gray", "Dune", "Cobb Fenn",
    "Ashwin Fenn", "Wilfrid", "Lowell", "Gideon Pike", "Isham Gray", "Oren Thorne",
    "Rowan Ash", "Sedge", "Gable Frost", "Zeb Oakes", "Gable Sable", "Bram",
    "Lowell Quist", "Loach Pike", "Barnaby Rill", "Ambrose Thorne", "Isham Marsh",
    "Crispin Fenn", "Ives Hale", "Crispin Frost", "Nye", "Ambrose Ash", "Farris Vane",
    "Dash", "Perrin Cole", "Wendel Ash", "Bram Quist", "Ives", "Sedge Hale", "Tobin",
    "Pip", "Bodkin Frost", "Kess", "Dune Lark", "Linus", "Zeb Lark", "Wren Thorne",
    "Ambrose Cole", "Vance", "Otto Wick", "Elton Marsh", "Bexley Frost", "Hobbes Rill",
    "Isham Vane", "Farris Rill", "Farris Moss", "Wick Oakes", "Bodkin", "Wendel Wick",
    "Sprig Wick", "Barnaby", "Nye Lark", "Isham Ash", "Finch Marsh", "Linus Frost",
    "Quill Cade", "Wren Vane", "Rowan Oakes", "Bram Marsh", "Yew", "Rooke", "Hollis",
    "Bodkin Gray", "Cobb", "Gideon Wick", "Perrin", "Vance Quist", "Alder Pike",
    "Sprig", "Oren", "Gideon Gray", "Wren Ash", "Jasper Oakes", "Osten Fenn",
    "Sprig Quist", "Bexley Gray", "Bram Frost", "Crispin Cade", "Cobb Thorne",
    "Vance Thorne", "Sedge Winters", "Zeb Sable", "Fitch Winters", "Wilfrid Ash",
    "Kess Rill", "Hobbes Cole", "Tuck Hale", "Quill Oakes", "Gable", "Jasper",
    "Elton Hale", "Sedge Rill", "Ambrose Frost", "Wick Ash", "Kess Hale", "Sedge Gray",
    "Crispin Vane", "Rye Pike", "Cobb Frost", "Ren Quist", "Linus Quist", "Tuck Ash",
    "Alder Rill", "Moth Quist", "Ren Cole", "Oren Gray", "Wren Winters", "Gideon Rill",
    "Ren Winters", "Quill", "Zeb", "Bexley Wick", "Hollis Oakes", "Alder",
    "Bodkin Fenn", "Crispin", "Gideon", "Wren Wick", "Bodkin Thorne", "Oren Pike",
    "Rowan Cade", "Sprig Marsh", "Cobb Ash", "Merric Winters", "Ulfric", "Jasper Rill",
    "Perrin Frost", "Hobbes Wick", "Rowan Cole", "Bram Fenn", "Oren Lark",
    "Finch Quist", "Dash Rill", "Dune Rill", "Corin",
]
RANDOM_APPRENTICE_NAMES_FEMALE = [
    "Nix", "Orla Thorne", "Zephyra", "Teal Quist", "Bex Marsh", "Elva Rill", "Lark",
    "Elva Marsh", "Fable Cade", "Lissa Vane", "Sprig Ash", "Tilda Gray", "Sorrel",
    "Lark Rill", "Tansy", "Mercy", "Una", "Wisteria", "Verity Ash", "Opal Moss",
    "Orla Vane", "Fable Frost", "Junie", "Sorrel Thorne", "Orla", "Marnie Lark",
    "Mercy Rill", "Wisp", "Birdie Sable", "Mab Rill", "Marnie", "Fable", "Verity Fenn",
    "Tally", "Dot", "Sprig Moss", "Elva", "Tilda Cade", "Dove Winters", "Ivy Wick",
    "Sprig Fenn", "Marnie Ash", "Hazel Wick", "Linden Rook", "Wick Lark",
    "Yarrow Lark", "Sparrow Cole", "Kip Winters", "Linden Cole", "Orla Fenn",
    "Sparrow", "Mercy Fenn", "Elva Ash", "Nell", "Isolde", "Opal Frost", "Mercy Gray",
    "Marnie Sable", "Fern Rook", "Thistle Frost", "Zinnia Cole", "Quince Marsh",
    "Rue Vane", "Hazel Rook", "Sena Gray", "Nessa Rook", "Robin", "Mab Cole",
    "Una Rill", "Wren Vane", "Fenn Sable", "Teal", "Wisp Marsh", "Tilda Rook",
    "Kestrel Lark", "Nix Lark", "Lissa Pike", "Posy Ash", "Wren", "Posy Oakes",
    "Robin Moss", "Reeve", "Mab Marsh", "Petra", "Nix Sable", "Cricket Quist",
    "Nell Quist", "Kip Lark", "Vale", "Thistle Sable", "Yarrow Fenn", "Rue Oakes",
    "Sena Quist", "Yarrow", "Wick", "Nessa", "Teal Cole", "Fenn Cade", "Vale Lark",
    "Robin Sable", "Sprig Wick", "Wren Hale", "Tansy Rill", "Sena Cole", "Fenn Frost",
    "Una Ash", "Fenn Moss", "Sprig Cade", "Kestrel", "Sprig", "Mercy Ash",
    "Thistle Cade", "Vale Rook", "Sorrel Ash", "Kip Wick", "Una Gray", "Wick Sable",
    "Posy", "Sprig Vane", "Kestrel Pike", "Wisp Ash", "Briar", "Kestrel Frost",
    "Opal Cole", "Orla Gray", "Zinnia", "Elva Moss", "Kip Thorne", "Ivy Rill",
    "Fern Cole", "Mercy Lark", "Mab Wick", "Ivy Gray", "Ilsa Oakes", "Sprig Pike",
    "Isolde Oakes", "Nessa Vane", "Rue", "Sable Thorne", "Plum", "Linden Moss",
    "Rue Rill", "Fern Wick", "Mab Rook", "Tansy Thorne", "Sparrow Frost",
    "Tilda Oakes", "Quince Oakes", "Zinnia Fenn", "Teal Thorne", "Kestrel Ash",
    "Yarrow Frost", "Teal Cade", "Quince", "Mercy Thorne", "Dove Frost", "Birdie",
    "Vesna Wick", "Vale Marsh", "Tally Vane", "Gale Frost", "Kip", "Thistle Pike",
    "Sparrow Rook", "Isolde Rook", "Fenn Wick", "Opal Rill", "Nessa Hale", "Teal Hale",
    "Yarrow Oakes", "Fenn Cole", "Rue Thorne", "Cricket Moss", "Pip Thorne",
    "Kestrel Fenn", "Mab", "Nix Cole", "Orla Moss", "Tilda Sable", "Sparrow Moss",
    "Fenn Thorne", "Dove Wick", "Una Rook", "Una Sable", "Nix Wick", "Sable",
    "Thistle Quist", "Zinnia Pike", "Briar Wick", "Teal Winters", "Sable Rook",
    "Petra Pike", "Kestrel Oakes", "Posy Rill", "Fable Gray", "Posy Quist",
    "Sable Wick", "Elke Rook", "Gale Ash", "Vale Oakes",
]
# random_core_wizard() draws the apprentice name unisex (no gender chosen yet
# at that point in the flow), so it uses both pools combined.
RANDOM_APPRENTICE_NAMES = RANDOM_APPRENTICE_NAMES_MALE + RANDOM_APPRENTICE_NAMES_FEMALE

# Captain hire-panel name pools — a captain isn't a spellcaster (closer to the
# soldier roster) but is a named leader, not rank-and-file, so its own pool
# sits between RANDOM_SOLDIER_NAMES_MALE and the wizard pools in flavor.
RANDOM_CAPTAIN_NAMES_MALE = [
    "Marek Yarrow", "Dorian", "Icarus Thorne", "Ulysses Thane", "Vaughn Drake",
    "Fenwick Kael", "Roric Novak", "Severin Marrow", "Xander", "Sabin Quade",
    "Roric Yarrow", "Vaughn Halloway", "Quiller Underwood", "Yannis Greymane",
    "Orsino Ravensworth", "Ulric Vance", "Nikolai Wraith", "Warric Osric", "Sabin",
    "Malric Vance", "Nikolai Marrow", "Hollis Ironside", "Hadrian Osric",
    "Jareth Novak", "Warric", "Edrik Osric", "Rurik Yarrow", "Fenwick",
    "Tarquin Wraith", "Roric Kael", "Yannis Maddox", "Hollis Osric", "Roric Thane",
    "Ignis Marrow", "Ewan Marrow", "Orin Wraith", "Varek Novak", "Zane Lockhart",
    "Hollis Kael", "Dorian Maddox", "Torvald Voss", "Quillon Jasker",
    "Vaughn Blackwood", "Bastian Halloway", "Zeph Delacroix", "Renard Ashford",
    "Ignis Quade", "Ignis Everhart", "Kellan Falke", "Kester Corvain",
    "Bastian Thorne", "Payne", "Hollis Kestrel", "Gallus Thane", "Aric",
    "Icarus Ravensworth", "Wyatt Strand", "Quiller Novak", "Gallus Vance",
    "Zane Pellman", "Orin Greymane", "Leoric Pellman", "Xander Ravensworth",
    "Sabin Underwood", "Kester Novak", "Fenwick Everhart", "Nero Halloway", "Ulysses",
    "Zane Vance", "Quillon Lockhart", "Marek Halloway", "Cassian Ashford",
    "Gallus Maddox", "Darius Voss", "Nikolai Kestrel", "Kellan Strand",
    "Bastian Osric", "Ewan Underwood", "Garrick Yarrow", "Yale Greymane",
    "Payne Vance", "Nikolai Quade", "Cassian", "Quillon", "Ignis Underwood",
    "Ulric Blackwood", "Lucan Stark", "Leoric Lockhart", "Ignis Falke",
    "Garrick Everhart", "Rurik", "Jareth", "Cassius Halloway", "Marek", "Dorian Vance",
    "Sabin Greymane", "Severin Blackwood", "Marek Delacroix", "Gallus Greymane",
    "Yale Strand", "Jasper Underwood", "Quillon Vance", "Gallus Thorne",
    "Varek Underwood", "Zeph Falke", "Zane", "Yannis Strand", "Ulysses Stark",
    "Garrick Novak", "Roric Stark", "Perrault Ravensworth", "Edrik Corvain",
    "Ewan Pellman", "Ulysses Corvain", "Icarus Kael", "Zane Thorne", "Nero",
    "Leoric Wraith", "Jareth Maddox", "Jasper Ravensworth", "Quiller Voss",
    "Aric Jasker", "Tarquin Corvain", "Varek Ironside", "Fenwick Delacroix",
    "Jasper Kael", "Tarquin Underwood", "Quillon Novak", "Barric Novak",
    "Roric Ironside", "Cassian Blackwood", "Kester Pellman", "Severin Wraith",
    "Nero Wraith", "Yale Ironside", "Wyatt", "Payne Quade", "Malric Drake", "Zeph",
    "Garrick Thorne", "Ewan Blackwood", "Severin Quade", "Gallus Quade",
    "Ulric Corvain", "Quiller", "Icarus Voss", "Hadrian Strand", "Hollis",
    "Tarquin Osric", "Quillon Everhart", "Orin Blackwood", "Kellan", "Torvald Kael",
    "Lucan Marrow", "Gallus Ashford", "Zeph Ironside", "Garrick Greymane",
    "Warric Jasker", "Torvald Underwood", "Roric Halloway", "Cassius Ashford",
    "Warric Blackwood", "Yannis Ironside", "Perrault Yarrow", "Darius Vance",
    "Orin Pellman", "Sabin Thorne", "Cassius Marrow", "Roric Wraith", "Renard Wraith",
    "Orsino Jasker", "Kester Delacroix", "Vaughn Ashford", "Yannis Stark",
    "Yannis Quade", "Zane Ashford", "Varek Delacroix", "Perrault Osric",
    "Kellan Jasker", "Icarus Thane", "Bastian Drake", "Kester Everhart",
    "Darius Thorne", "Garrick Falke", "Orsino Greymane", "Ignis Kael", "Leoric Maddox",
    "Renard Ironside", "Ewan", "Kellan Lockhart", "Icarus Osric", "Xander Thorne",
    "Xander Voss", "Perrault Quade", "Ewan Ashford", "Edrik Voss", "Dorian Greymane",
    "Darius Thane", "Hadrian Wraith", "Cassius Voss",
]
RANDOM_CAPTAIN_NAMES_FEMALE = [
    "Tamsin", "Una Ironside", "Rosalind Stark", "Giselle Pellman", "Liriel Thorne",
    "Isadora Ashford", "Fira Jasker", "Morgaine Underwood", "Galadris Marrow",
    "Xanthe", "Havilah Everhart", "Wilhelmina Lockhart", "Quenna Halloway",
    "Petra Underwood", "Quilla Blackwood", "Lucienne Ashford", "Thessaly",
    "Oriana Drake", "Nerissa Underwood", "Jovienne Novak", "Wilhelmina Maddox",
    "Quilla Osric", "Ursula Ironside", "Morgaine Wraith", "Cassia Yarrow",
    "Liriel Quade", "Havilah", "Wren Wraith", "Morgaine Osric", "Brynhild Corvain",
    "Joslyn Everhart", "Nerissa Novak", "Tamsin Wraith", "Zinnia Osric",
    "Sabine Pellman", "Fiora Ashford", "Fiora", "Phaedra Falke", "Verity Quade",
    "Yolanda Drake", "Oriana", "Jovienne Kestrel", "Ariadne Stark", "Zinnia Jasker",
    "Zinnia Ravensworth", "Verity Strand", "Katriel Novak", "Xanthe Falke",
    "Wren Osric", "Fira Falke", "Kirian Voss", "Cassia Jasker", "Calla Drake",
    "Fira Thorne", "Valeria Pellman", "Jovienne Jasker", "Verity", "Liriel Marrow",
    "Elswyth Strand", "Eirwen", "Marisol Maddox", "Giselle Delacroix", "Fira Kael",
    "Joslyn Ironside", "Katriel Vance", "Delphine Marrow", "Delphine Lockhart",
    "Tamsin Ironside", "Odile Yarrow", "Wren Ravensworth", "Fira Quade",
    "Nerissa Ravensworth", "Havilah Underwood", "Valeria Delacroix", "Delyth Wraith",
    "Fiora Novak", "Brienne Strand", "Delphine Jasker", "Galadris Wraith", "Petra",
    "Fira Osric", "Wren Ashford", "Galadris Stark", "Calla Ashford", "Delyth Lockhart",
    "Petra Falke", "Tamsin Delacroix", "Seraphine", "Yolanda Marrow", "Yseult Thorne",
    "Eirwen Marrow", "Zinnia Drake", "Rosalind Jasker", "Tamsin Novak",
    "Ariadne Maddox", "Kirian Drake", "Odile Thorne", "Ursula Novak", "Fira",
    "Quenna Pellman", "Quenna", "Eirwen Strand", "Wilhelmina Greymane", "Liriel",
    "Giselle Ashford", "Wilhelmina Marrow", "Eirwen Maddox", "Aveline",
    "Phaedra Greymane", "Ariadne Drake", "Fiora Quade", "Aveline Voss", "Tamsin Vance",
    "Thessaly Falke", "Joslyn Marrow", "Brienne Greymane", "Calla Delacroix", "Quilla",
    "Rosalind Strand", "Ariadne Greymane", "Thessaly Osric", "Kirian", "Calla Voss",
    "Nerissa Stark", "Aveline Everhart", "Yolanda", "Jovienne Corvain",
    "Jovienne Ravensworth", "Tamsin Strand", "Eirwen Novak", "Rosalind",
    "Quilla Yarrow", "Nyssa Vance", "Morgaine", "Galadris Osric", "Phaedra Jasker",
    "Wren", "Jovienne Quade", "Calla", "Joslyn Blackwood", "Lucienne Pellman",
    "Marisol Jasker", "Liriel Strand", "Wilhelmina Vance", "Morgaine Corvain",
    "Petra Blackwood", "Ursula Vance", "Odile Halloway", "Eirwen Vance", "Marisol",
    "Wilhelmina Novak", "Ismay Underwood", "Brynhild Quade", "Seraphine Halloway",
    "Seraphine Quade", "Lucienne Quade", "Isadora Quade", "Eirwen Voss", "Ismay Voss",
    "Petra Ashford", "Verity Kael", "Yolanda Underwood", "Quenna Thane",
    "Fiora Greymane", "Rhiannon Corvain", "Nyssa Ashford", "Ursula Kestrel",
    "Kirian Delacroix", "Morgaine Ironside", "Brynhild Kestrel", "Lucienne Jasker",
    "Joslyn Thorne", "Giselle Kestrel", "Zinnia Novak", "Havilah Lockhart",
    "Ariadne Quade", "Zinnia Wraith", "Cassia Drake", "Quenna Stark",
    "Katriel Corvain", "Kirian Osric", "Xanthe Novak", "Verity Novak",
    "Rhiannon Falke", "Helwyn Strand", "Marisol Stark", "Petra Delacroix",
    "Rhiannon Osric", "Tamsin Kestrel", "Delphine Thane", "Kirian Corvain", "Rhiannon",
    "Petra Yarrow", "Calla Halloway", "Nyssa", "Ismay Marrow", "Zinnia Thorne",
    "Lucienne Ironside", "Una Halloway", "Sabine Ashford",
]


def random_core_wizard(exclude_school: str | None = None) -> tuple[str, list[str], dict]:
    """Generates a random, legal core-rules wizard for the "Random wizard"
    button on the creation page: a school (never exclude_school, so pressing
    the button again always changes it), 8 starting spells satisfying
    validate_starting_spells (3 own + 1 per aligned school + the rest from
    distinct neutral schools, all Core Rules), and random warband/wizard/
    apprentice names.

    Self-validates before returning — cheap insurance against ever handing
    the creation page an illegal spell set, and the natural unit-test seam
    (call this many times with a seeded RNG rather than testing the route)."""
    candidates = [s for s in SCHOOLS if s != exclude_school] or list(SCHOOLS)
    school = random.choice(candidates)
    rel = SCHOOL_RELATIONS[school]

    def core_pool(for_school: str) -> list[str]:
        return [
            sp["name"] for sp in all_spells_flat()
            if sp["school"] == for_school and sp["source"] == "Core Rules"
        ]

    keys = [spell_id(school, n) for n in random.sample(core_pool(school), OWN_SCHOOL_SPELLS)]
    for aligned_school in rel["aligned"]:
        keys.append(spell_id(aligned_school, random.choice(core_pool(aligned_school))))
    neutral_needed = STARTING_SPELL_COUNT - OWN_SCHOOL_SPELLS - len(rel["aligned"]) * ALIGNED_SCHOOL_SPELLS
    for neutral_school in random.sample(rel["neutral"], neutral_needed):
        keys.append(spell_id(neutral_school, random.choice(core_pool(neutral_school))))

    ok, err = validate_starting_spells(school, keys, {"Core Rules"})
    assert ok, f"random_core_wizard produced an illegal spell set ({err}): {keys}"

    names = {
        "warband_name": random.choice(RANDOM_WARBAND_NAMES),
        "wizard_name": random.choice(RANDOM_WIZARD_NAMES),
        "apprentice_name": random.choice(RANDOM_APPRENTICE_NAMES),
    }
    return school, keys, names


def create_warband(
    warband_name: str,
    wizard_name: str,
    school: str,
    spell_keys: list[str],
    with_apprentice: bool = False,
    apprentice_name: str = "",
    soldiers: list[dict] | None = None,
    enabled_sources_map: dict | None = None,
    starting_gold: int | None = None,
    wizard_starting_xp: int = 0,
    max_soldiers: int | None = None,
    max_specialists: int | None = None,
    wizard_gender: str = "male",
    apprentice_gender: str = "male",
) -> tuple[Warband | None, str]:
    """
    soldiers: optional list of {type_key, name} hired at creation (costs deducted).
    enabled_sources_map: {book name: bool} source books to switch on for the new
        warband, so supplement spells and soldiers can be picked at creation.
        Also decides which extra schools (Pentangle, Fire Giant, Vampire,
        Rangifer) `school` may legally be — see playable_schools(). The
        creation page's own "Standard Wizards only" toggle narrows what it
        *offers*, but doesn't change what this function accepts.
    starting_gold: house-ruled starting gold; defaults to STARTING_GOLD (400).
    wizard_starting_xp: house-ruled starting XP for the wizard; defaults to 0.
    max_soldiers: house-ruled roster cap; defaults to MAX_SOLDIERS (8).
    max_specialists: house-ruled specialist cap; defaults to MAX_SPECIALISTS (4).
    wizard_gender/apprentice_gender: picks default portrait art only (see
        empty_wizard()/empty_apprentice()) — set once here from the creation
        page's toggle, never surfaced again afterwards.
    """
    homerules = default_homerules()
    if max_soldiers is not None:
        homerules["max_soldiers"] = max(1, int(max_soldiers))
    if max_specialists is not None:
        homerules["max_specialists"] = max(0, int(max_specialists))
    if enabled_sources_map:
        homerules["enabled_sources"] = {
            book: bool(enabled_sources_map.get(book)) for book in SOURCE_BOOKS
        }
        if homerules["enabled_sources"].get("Blood Legacy"):
            # Turning Blood Legacy on defaults its whole High-Level Wizards
            # chapter on too — matches the same auto-tick the homerules page
            # does when the book is switched on after creation.
            for key in (
                "hlw_specialist_allowance", "hlw_item_slots", "hlw_max_health",
                "hlw_casting_min", "hlw_alt_xp",
            ):
                homerules[key] = True
    if school not in playable_schools({"homerules": homerules}):
        if school in PENTANGLE_SCHOOLS:
            return None, f"{school} is a Pentangle school — switch on The Maze of Malcor to use it."
        if school == "Fire Giant":
            return None, (
                "Fire Giant is Blood Legacy's Fire Giant Wizard build — switch on Blood Legacy to use it."
            )
        if school == "Vampire":
            return None, "Vampire is Blood Legacy's Vampire Wizard build — switch on Blood Legacy to use it."
        if school == "Rangifer":
            return None, (
                "Rangifer is Spellcaster Magazine's Rangifer Shaman — switch on "
                "Spellcaster Magazine to use it."
            )
        return None, "Invalid school."
    picked_sources = {"Core Rules"} | {
        book for book, on in homerules["enabled_sources"].items() if on
    }
    ok, msg = validate_starting_spells(school, spell_keys, picked_sources)
    if not ok:
        return None, msg
    if school == "Fire Giant":
        # "can't learn/use Chronomancer spells or Write Scroll" — Chronomancer
        # itself is already excluded (it's Fire Giant's one opposed school,
        # so validate_starting_spells above already rejects it), but Write
        # Scroll is offered by every other school too and needs its own check.
        if any((find_spell(k) or {}).get("name") == "Write Scroll" for k in spell_keys):
            return None, "A Fire Giant Wizard cannot take Write Scroll as a starting spell (Blood Legacy)."
        if with_apprentice:
            return None, "A Fire Giant Wizard has no apprentice (Blood Legacy)."
    if school == "Vampire":
        # Thaumaturge is Vampire's one opposed school (never learnable), so
        # validate_starting_spells above already rejects it as a starting pick.
        if with_apprentice:
            return None, "A Vampire Wizard has no apprentice (Blood Legacy)."
        # "9 soldiers (4 specialist)" — a floor, not a suggestion; never
        # lowers a bigger cap the group asked for of their own.
        homerules["max_soldiers"] = max(homerules["max_soldiers"], VAMPIRE_MIN_MAX_SOLDIERS)
    if school == "Rangifer":
        if with_apprentice:
            return None, (
                "A Rangifer Shaman has no apprentice (Spellcaster Magazine) — rangifer "
                "children are invited to a gathering instead."
            )
        # "a maximum of five figures" — a ceiling, unlike the Vampire's 9-soldier
        # floor above; never raises a smaller cap the group asked for.
        homerules["max_soldiers"] = min(homerules["max_soldiers"], RANGIFER_MAX_SOLDIERS)

    gold = STARTING_GOLD if starting_gold is None else int(starting_gold)
    apprentice = None
    if with_apprentice:
        if gold < APPRENTICE_COST:
            return None, f"Not enough gold for apprentice ({APPRENTICE_COST} gc)."
        gold -= APPRENTICE_COST
        apprentice = empty_apprentice(apprentice_name or "Apprentice", apprentice_gender)
        # A brand-new wizard is level 0, where expansions.apprentice_cost()
        # returns exactly APPRENTICE_COST — recorded so the refund matches.
        apprentice["cost_paid"] = APPRENTICE_COST

    if soldiers and len(soldiers) > homerules["max_soldiers"]:
        return None, f"Max {homerules['max_soldiers']} soldiers."

    wb = {
        "id": new_warband_id(warband_name),
        "schema_version": SCHEMA_VERSION,
        "name": warband_name.strip() or "Unnamed Warband",
        "created": _now(),
        "updated": _now(),
        "gold": gold,
        "notes": "",
        "wizard": empty_wizard(wizard_name.strip() or "Wizard", school, wizard_gender),
        "apprentice": apprentice,
        "captain": None,
        "homerules": homerules,
        "soldiers": [],
        "vault_items": [],
        "base": empty_base(),
        "history": [],
    }
    wb["wizard"]["spells"] = spells_from_keys(
        spell_keys, school, homerules.get("school_relations_symmetric", True)
    )
    if wizard_starting_xp:
        wb["wizard"]["xp"] = int(wizard_starting_xp)
    if apprentice:
        sync_apprentice(wb)

    # Soldiers requested at creation are hired through add_soldier() itself
    # rather than a hand-rolled subset of its checks — that hand-rolled
    # version used to skip soldier_from_book_enabled() (Legendary Soldiers/
    # firearms' own extra homerule toggles), expansions.soldier_state_block()
    # (wizard-state/vault-item/pact gates), and requires_spell/legendary-cap
    # checks that every other hire is subject to, and its manually-built
    # soldier dict was missing item_slots entirely. Failing partway through
    # just discards this in-memory wb (it's never saved until this function
    # returns it), so add_soldier()'s own no-partial-apply contract doesn't
    # need re-implementing here.
    if soldiers:
        for entry in soldiers:
            ok, msg = add_soldier(wb, entry.get("type_key") or "", entry.get("name") or "")
            if not ok:
                return None, msg

    hired = wb["soldiers"]
    parts = [f"Warband founded with {wb['gold']} gc remaining"]
    if with_apprentice:
        parts.append("apprentice hired")
    if hired:
        parts.append(f"{len(hired)} soldiers recruited")
    wb["history"].append({"when": _now(), "text": "; ".join(parts) + "."})
    return wb, "Created."


def reorder_spells(wb: dict, spell_ids_in_order: list[str]) -> tuple[bool, str]:
    wiz = wb.get("wizard") or {}
    spells = wiz.get("spells") or []
    by_id = {s.get("id"): s for s in spells}
    if set(spell_ids_in_order) != set(by_id.keys()) or len(spell_ids_in_order) != len(spells):
        return False, "Spell list does not match known spells."
    wiz["spells"] = [by_id[i] for i in spell_ids_in_order]
    return True, "Spell order updated."


def add_spell(wb: dict, spell_key: str) -> tuple[bool, str]:
    """Add a spell outside a level-up: no XP spent, no grimoire consumed."""
    sp = resolve_spell(spell_key or "")
    if not sp:
        return False, "Pick a spell to add."
    wiz = wb.get("wizard") or {}
    if any(s.get("id") == sp["id"] for s in wiz.get("spells") or []):
        return False, f"{sp['name']} is already known."
    wiz.setdefault("spells", []).extend(
        spells_from_keys([sp["id"]], wiz.get("school") or "Elementalist", school_symmetry(wb))
    )
    recompute_spell_cns(wb)
    add_history(wb, f"Added spell {sp['name']}.")
    return True, f"Added {sp['name']}."


def remove_spell(wb: dict, spell_id: str) -> tuple[bool, str]:
    wiz = wb.get("wizard") or {}
    spells = wiz.get("spells") or []
    for i, s in enumerate(spells):
        if s.get("id") == spell_id:
            spells.pop(i)
            add_history(wb, f"Removed spell {s.get('name')}.")
            return True, f"Removed {s.get('name')}."
    return False, "Select a spell to remove."


def reorder_soldiers(wb: dict, soldier_ids_in_order: list[str]) -> tuple[bool, str]:
    soldiers = wb.get("soldiers") or []
    by_id = {s.get("id"): s for s in soldiers}
    if set(soldier_ids_in_order) != set(by_id.keys()) or len(soldier_ids_in_order) != len(soldiers):
        return False, "Soldier list does not match roster."
    wb["soldiers"] = [by_id[i] for i in soldier_ids_in_order]
    return True, "Soldier order updated."


def _warband_order_path() -> Path:
    return warband_dir() / ".order.json"


def _load_warband_order() -> list[str]:
    try:
        data = json.loads(_warband_order_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def reorder_warbands(order_ids: list[str]) -> tuple[bool, str]:
    """Persist a manual home-page order. list_warbands() sorts by this file
    when present; an id it doesn't cover (a warband created since the last
    save) falls back to file mtime, newest first."""
    existing = {p.stem for p in warband_dir().glob("*.warbands")}
    filtered = [i for i in order_ids if i in existing]
    if set(filtered) != existing:
        return False, "Warband order does not match your warband list."
    _warband_order_path().write_text(json.dumps(filtered), encoding="utf-8")
    return True, "Order updated."


def _warband_list_row(path: Path, data) -> dict:
    """One home-page row from raw JSON. Raises on a wrong-shaped file (valid
    JSON, but a non-object root, wizard or soldier); both list functions call
    this, so whatever the list skips is exactly what the warning reports."""
    if not isinstance(data, dict):
        raise ValueError("not a warband object")
    wiz = data.get("wizard") or {}
    if not isinstance(wiz, dict):
        raise ValueError("wizard is not an object")
    soldiers = data.get("soldiers") or []
    if not isinstance(soldiers, list) or not all(isinstance(s, dict) for s in soldiers):
        raise ValueError("soldiers is not a list of objects")
    wid = data.get("id")
    return {
        "id": wid if isinstance(wid, str) and wid else path.stem,
        "name": data.get("name", path.stem),
        "wizard": wiz.get("name", "—"),
        "school": wiz.get("school", "—"),
        "level": wiz.get("level", 0),
        "gold": data.get("gold", 0),
        "soldiers": len([s for s in soldiers if s.get("status") != "dead"])
        + (1 if isinstance(data.get("captain"), dict) and data["captain"] else 0),
        "updated": data.get("updated", ""),
        "portrait": wiz.get("portrait"),
        "gender": wiz.get("gender"),
        "state": expansions.wizard_portrait_state(data),
    }


def list_unreadable_warbands() -> list[dict]:
    """Warband files that exist on disk but fail to parse, for a home-page warning."""
    unreadable = []
    for path in warband_dir().glob("*.warbands"):
        try:
            _warband_list_row(path, json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("Warband file %s could not be read: %s", path, exc)
            unreadable.append({"filename": path.name, "path": str(path), "error": str(exc)})
    return unreadable


def list_warbands() -> list[dict]:
    """Home-page rows, read straight from raw JSON with no normalization.

    Deliberate: a file corrupted in place raises out of _normalize_warband()
    (which load_warband() doesn't catch), so normalizing here would take the
    whole list down with one bad warband — including the delete button that is
    the only way to get rid of it. Bad files surface via
    list_unreadable_warbands() instead. Keep this path normalization-free."""
    items = []
    for path in sorted(
        warband_dir().glob("*.warbands"), key=lambda p: p.stat().st_mtime, reverse=True
    ):
        try:
            items.append(_warband_list_row(path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    order = _load_warband_order()
    if order:
        rank = {wid: i for i, wid in enumerate(order)}
        items.sort(key=lambda it: rank.get(it["id"], len(order)))
    return items


def _sanitize_filename(s: str) -> str:
    """Strip everything but the safe filename charset, for building paths out
    of user-supplied ids/roles (warband id, portrait role).

    The charset keeps ".", so it alone would pass "." and ".." straight
    through — and portrait_dir("..") resolves to the data-dir root, one level
    above portraits/. Nothing reaches that today (Werkzeug normalises ".." out
    of a URL path before routing, so such a warband is simply unreachable), but
    an id also arrives from imported JSON via restore_portraits_by_name(), so
    those two names are rejected outright rather than relying on that."""
    safe = re.sub(r"[^a-zA-Z0-9._-]", "", s)
    return "warband" if safe in ("", ".", "..") else safe


def warband_path(warband_id: str) -> Path:
    """Warband files use a .warbands extension; the content is plain JSON."""
    safe = _sanitize_filename(warband_id)
    return warband_dir() / f"{safe}.warbands"


def portrait_dir(warband_id: str) -> Path:
    safe = _sanitize_filename(warband_id)
    d = portraits_root_dir() / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


SCHEMA_VERSION = 5
# Bump this and append a new (version, function) pair to MIGRATIONS whenever a
# future format change needs one-time cleanup on old files. Each migration
# only runs once per file: files with no "schema_version" are treated as
# version 0 (run everything), then get stamped with SCHEMA_VERSION so later
# loads skip work they've already done (B3).


def _migrate_wizard_health_2e(wb: dict) -> None:
    """Pre-2e health base was 10; 2e starting wizard is 14."""
    wstats = wb["wizard"]["stats"]
    if int(wstats.get("health", 14)) == 10:
        wstats["health"] = 14


def _migrate_item_slots(wb: dict) -> None:
    """items (freeform list) -> item_slots (fixed-length slot list), wizard + apprentice."""
    wiz = wb["wizard"]
    wiz_slot_n = expansions.wizard_item_slots(wb)
    if "item_slots" not in wiz or not isinstance(wiz.get("item_slots"), list):
        wiz["item_slots"] = normalize_item_slots(wiz.get("items"), wiz_slot_n)
    ap = wb.get("apprentice")
    if ap and ("item_slots" not in ap or not isinstance(ap.get("item_slots"), list)):
        ap["item_slots"] = normalize_item_slots(ap.get("items"), expansions.apprentice_item_slots(wb))


def _migrate_vault_string_to_list(wb: dict) -> None:
    """vault (freeform textarea string) -> vault_items (structured list)."""
    if isinstance(wb.get("vault"), str) and wb["vault"] and not wb.get("vault_items"):
        wb["vault_items"] = [
            {"name": line, "notes": "migrated", "source": "vault"}
            for line in wb["vault"].splitlines()
            if line.strip()
        ]


def _migrate_captain_stat_caps(wb: dict) -> None:
    """Old flat per-stat cap fields (fight/shoot only) + XP multiplier -> captain_stat_caps."""
    hr = wb.get("homerules") or {}
    if "captain_fight_levelup_cap" in hr or "captain_shoot_levelup_cap" in hr:
        caps = deepcopy(CAPTAIN_STAT_CAPS)
        if "captain_fight_levelup_cap" in hr:
            caps["fight"] = {"limit": int(hr["captain_fight_levelup_cap"]), "unlimited": False}
        if "captain_shoot_levelup_cap" in hr:
            caps["shoot"] = {"limit": int(hr["captain_shoot_levelup_cap"]), "unlimited": False}
        hr["captain_stat_caps"] = caps
    for old_key in ("captain_fight_levelup_cap", "captain_shoot_levelup_cap", "captain_xp_multiplier"):
        hr.pop(old_key, None)


def _migrate_captain_mode_flags(wb: dict) -> None:
    """Old independent captains_enabled/promote_captain_enabled booleans -> single captain_mode select."""
    hr = wb.get("homerules") or {}
    if "captain_mode" not in hr:
        old_hire = bool(hr.get("captains_enabled", False))
        old_promote = bool(hr.get("promote_captain_enabled", False))
        if old_hire and old_promote:
            hr["captain_mode"] = "both"
        elif old_hire:
            hr["captain_mode"] = "hire"
        elif old_promote:
            hr["captain_mode"] = "promote"
        else:
            hr["captain_mode"] = "off"
    hr.pop("captains_enabled", None)
    hr.pop("promote_captain_enabled", None)


def _migrate_drop_spellcaster_soldiers_flag(wb: dict) -> None:
    """Retire the "allow its soldiers" toggle (spellcaster_magazine_soldiers).

    It was a third switch for a decision the Spellcaster Magazine source-book
    toggle already makes; the magazine's two troop classes with rules of their
    own — Legendary Soldiers and the firearm-armed ones — keep riding on the
    toggle for the rule that introduces them instead.

    A warband that had it switched *off* gets those soldiers back, since the
    book toggle is now the only gate. Deliberate: the alternative is silently
    switching the whole book off, which would take its spells, treasure and
    bestiary with it.
    """
    hr = wb.get("homerules")
    if isinstance(hr, dict):
        hr.pop("spellcaster_magazine_soldiers", None)


def _migrate_captain_levelup_counts(wb: dict) -> None:
    """fight_levelup_count/shoot_levelup_count (captain-only) -> levelup_counts."""
    cap = wb.get("captain")
    if not cap:
        return
    counts = cap.setdefault("levelup_counts", {s: 0 for s in LEVELUP_STATS})
    for s in LEVELUP_STATS:
        counts.setdefault(s, 0)
    if "fight_levelup_count" in cap:
        counts["fight"] = int(cap.pop("fight_levelup_count"))
    if "shoot_levelup_count" in cap:
        counts["shoot"] = int(cap.pop("shoot_levelup_count"))


def _migrate_soldier_items_string_to_list(wb: dict) -> None:
    """Soldier items as a freeform newline-separated string -> structured list."""
    for s in wb.get("soldiers") or []:
        if isinstance(s.get("items"), str):
            text = s["items"].strip()
            s["items"] = (
                [{"name": line, "notes": ""} for line in text.splitlines() if line.strip()]
                if text
                else []
            )


def _migrate_component_bags_to_item_slots(wb: dict) -> None:
    """component_bags_held (a separate assign/unassign count) is replaced by
    physically carrying "Spell Component Bag" in an item slot — see
    expansions.component_capacity(). Bags already assigned to the wizard or
    apprentice are written into their first empty slot(s) so a warband that
    used the old assign buttons doesn't silently lose that capacity; any that
    don't fit in a free slot are lost, same as any other item over-capacity."""
    for key in ("wizard", "apprentice"):
        figure = wb.get(key)
        if not isinstance(figure, dict):
            continue
        held = int(figure.pop("component_bags_held", 0) or 0)
        if held <= 0:
            continue
        slots = figure.setdefault("item_slots", [])
        for i, val in enumerate(slots):
            if held <= 0:
                break
            if not (val or "").strip():
                slots[i] = SPELL_COMPONENT_BAG_NAME
                held -= 1


def _migrate_fin_dalka_owned_flag_to_vault(wb: dict) -> None:
    """fin_dalka.owned (a manually-toggled flag, set by the now-removed
    acquire_fin_dalka_grimoire()) is replaced by treating The Grimoire of
    Fin Dalka as an ordinary vault item — see expansions.fin_dalka_owned().
    A warband that already owned it gets a vault entry added so it isn't
    silently lost; the stale flag itself is discarded either way."""
    wiz = wb.get("wizard")
    if not isinstance(wiz, dict):
        return
    fd = wiz.get("fin_dalka")
    if not isinstance(fd, dict):
        return
    if fd.pop("owned", False) and not expansions.fin_dalka_owned(wb):
        add_vault_item(wb, FIN_DALKA_ITEM_NAME, source="migrated")


def _migrate_apprentice_derived_stats(wb: dict) -> None:
    """Rebuilds the apprentice's stat line under the corrected derivation.

    Until schema 5, sync_apprentice() derived her stats from the wizard's
    *current* stats, so every grave mutation and permanent injury he had
    suffered flowed downhill into her line, and it re-applied only her own
    mutations afterward — dropping the effect of any permanent injury she had
    suffered herself. Both are stored values, so an existing file carries the
    wrong numbers until something rewrites them.

    The rebuild is the whole repair: sync_apprentice() derives from scratch, so
    the wizard's offsets come out and hers go back in. A permanent injury's
    stat_delta is always a plain "add", so replaying one lands on exactly the
    value it originally applied.
    """
    if wb.get("apprentice"):
        sync_apprentice(wb)



MIGRATIONS: list[tuple[int, Callable[[dict], None]]] = [
    (1, _migrate_wizard_health_2e),
    (1, _migrate_item_slots),
    (1, _migrate_vault_string_to_list),
    (1, _migrate_captain_stat_caps),
    (1, _migrate_captain_mode_flags),
    (1, _migrate_captain_levelup_counts),
    (1, _migrate_soldier_items_string_to_list),
    (2, _migrate_component_bags_to_item_slots),
    (3, _migrate_fin_dalka_owned_flag_to_vault),
    (4, _migrate_drop_spellcaster_soldiers_flag),
    (5, _migrate_apprentice_derived_stats),
]


def _run_migrations(wb: dict) -> None:
    version = _as_int(wb.get("schema_version"), 0)
    ran = [target for target, _ in MIGRATIONS if version < target]
    for target_version, migration in MIGRATIONS:
        if version < target_version:
            migration(wb)
    if ran:
        logger.info(
            "Migrated warband %s from schema %d to %d (ran: %s)",
            wb.get("id", "?"), version, SCHEMA_VERSION, ran,
        )
    wb["schema_version"] = SCHEMA_VERSION


def _resync_permanent_injury_text(entity: dict) -> None:
    """Keeps stored permanent-injury name/text current with
    PERMANENT_INJURY_BY_ID. add_permanent_injury() snapshots them at add-time
    (so editing this data later never rewrites history), which means a wording
    fix — e.g. removing a leaked implementation note — wouldn't otherwise reach
    a warband that already recorded that injury until this resync runs."""
    for inj in entity.get("permanent_injuries") or []:
        inj_id = inj.get("id")
        row = PERMANENT_INJURY_BY_ID.get(inj_id) if isinstance(inj_id, str) else None
        if row:
            inj["name"] = row["name"]
            inj["text"] = row["text"]
            inj["short"] = row["text"]


def _as_int(value: object, fallback: int) -> int:
    """int(value), or `fallback` if it isn't one. Warband files are exchanged
    between users and hand-edited, so a field that must be a number can arrive
    as a string, null, or anything else."""
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _as_list(value: object) -> list:
    """The value if it's a list, otherwise a fresh empty one. setdefault() is
    not enough for the roster's list fields: a key that is present but
    explicitly null survives it untouched, and every template that renders one
    calls |length or iterates it — so a hand-edited "mutations": null imports
    cleanly and then 500s warband_view forever.

    It types the list, not its elements: where a consumer calls .get() on each
    entry, filter to dicts as well (see "mutations", "permanent_injuries")."""
    return value if isinstance(value, list) else []


# field: (min, max, default). Bounds only keep a hand-edited file from
# breaking arithmetic or layout; they're not a rules check.
_CUSTOM_SOLDIER_INTS = {
    "cost": (0, 9999, 0),
    "move": (0, 20, 6),
    "fight": (-10, 20, 0),
    "shoot": (-10, 20, 0),
    "armour": (0, 30, 10),
    "will": (-10, 20, 0),
    "health": (1, 50, 10),
    "item_slots": (0, 5, 1),
}
_CUSTOM_SOLDIER_TEXT = {"name": 60, "gear": 200, "description": 2000}


def custom_soldiers_path() -> Path:
    return paths.user_data_dir() / "custom_soldiers.json"


def _clean_custom_soldier(raw: object) -> dict | None:
    """A custom type in catalog shape, or None without a usable name. Takes
    form data, the library file and a warband's embedded copy alike."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for k, limit in _CUSTOM_SOLDIER_TEXT.items():
        v = raw.get(k)
        out[k] = v.strip()[:limit] if isinstance(v, str) else ""
    if not out["name"]:
        return None
    for k, (lo, hi, default) in _CUSTOM_SOLDIER_INTS.items():
        out[k] = min(hi, max(lo, _as_int(raw.get(k), default)))
    out["category"] = "specialist" if raw.get("category") == "specialist" else "standard"
    out["source"] = CUSTOM_SOLDIER_SOURCE
    if raw.get("retired") is True:
        out["retired"] = True
    return out


def _clean_custom_soldier_map(raw: object) -> dict[str, dict]:
    # The prefix check keeps a file from overwriting a built-in SOLDIERS entry.
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        t = _clean_custom_soldier(v)
        if isinstance(k, str) and k.startswith(CUSTOM_SOLDIER_PREFIX) and t:
            out[k] = t
    return out


def _read_custom_soldiers() -> dict[str, dict]:
    path = custom_soldiers_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Custom soldiers file %s could not be read: %s", path, exc)
        return {}
    return _clean_custom_soldier_map(data.get("types") if isinstance(data, dict) else None)


def _write_custom_soldiers(types: dict[str, dict]) -> None:
    path = custom_soldiers_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"types": types}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _warband_custom_types(wb: dict) -> dict[str, dict]:
    """Resolve roster types against this data folder, falling back to this warband's copies."""
    keys = {s["type_key"] for s in _as_list(wb.get("soldiers"))
            if isinstance(s, dict) and isinstance(s.get("type_key"), str)
            and s["type_key"].startswith(CUSTOM_SOLDIER_PREFIX)}
    if not keys:
        return {}
    known = _clean_custom_soldier_map(wb.get("custom_soldier_types")) | _read_custom_soldiers()
    return {
        key: {k: v for k, v in known[key].items() if k != "retired"}
        for key in sorted(keys & known.keys())
    }


def custom_soldier_list() -> list[dict]:
    """Hireable custom types, for the hire tab's own panel."""
    rows = [{"key": k, **v} for k, v in _read_custom_soldiers().items() if not v.get("retired")]
    return sorted(rows, key=lambda r: r["name"].lower())


def create_custom_soldier(form: dict) -> tuple[bool, str, str | None]:
    t = _clean_custom_soldier(form)
    if not t:
        return False, "Give the custom soldier a name.", None
    types = _read_custom_soldiers()
    key = CUSTOM_SOLDIER_PREFIX + uuid.uuid4().hex[:8]
    types[key] = t
    _write_custom_soldiers(types)
    return True, f"Created custom soldier {t['name']}.", key


def update_custom_soldier(key: str, form: dict) -> tuple[bool, str]:
    types = _read_custom_soldiers()
    if key not in types or types[key].get("retired"):
        return False, "Unknown custom soldier."
    t = _clean_custom_soldier({k: v for k, v in form.items() if k != "retired"})
    if not t:
        return False, "Give the custom soldier a name."
    slots = t["item_slots"]
    if slots < types[key]["item_slots"]:
        for soldier in _saved_custom_soldiers(key):
            items = _coerce_item_slot_strings(soldier.get("item_slots") or soldier.get("items"))
            if any(items[slots:]):
                return False, "Unequip items in the affected slots before reducing this soldier's slots."
    types[key] = t
    _write_custom_soldiers(types)
    return True, f"Saved custom soldier {t['name']}."


def _saved_custom_soldiers(key: str) -> Iterable[dict]:
    # Raw JSON, like list_warbands(): an unreadable file counts as not using it.
    for path in warband_dir().glob("*.warbands"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        soldiers = data.get("soldiers") if isinstance(data, dict) else None
        yield from (s for s in _as_list(soldiers) if isinstance(s, dict) and s.get("type_key") == key)


def delete_custom_soldier(key: str) -> tuple[bool, str]:
    """Removed outright if no saved warband hires it; otherwise kept, retired,
    so those soldiers still resolve their Move/Armour/cost."""
    types = _read_custom_soldiers()
    if key not in types:
        return False, "Unknown custom soldier."
    name = types[key]["name"]
    if next(_saved_custom_soldiers(key), None) is not None:
        types[key]["retired"] = True
        msg = f"Removed {name} from hiring. Soldiers already hired keep their stats."
    else:
        del types[key]
        msg = f"Deleted custom soldier {name}."
    _write_custom_soldiers(types)
    return True, msg


_CUSTOM_SPELL_TEXT = {"name": 60, "type": 60, "description": 2000}


def custom_spells_path() -> Path:
    return paths.user_data_dir() / "custom_spells.json"


def _clean_custom_spell(raw: object) -> dict | None:
    """A custom spell in catalog shape, or None without a usable name. Takes
    form data, the library file and a warband's own copy alike."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for k, limit in _CUSTOM_SPELL_TEXT.items():
        v = raw.get(k)
        out[k] = v.strip()[:limit] if isinstance(v, str) else ""
    if not out["name"]:
        return None
    school = raw.get("school")
    out["school"] = school if isinstance(school, str) and school in SPELLS else next(iter(SPELLS))
    out["cn"] = min(30, max(1, _as_int(raw.get("cn"), 10)))
    out["source"] = CUSTOM_SPELL_SOURCE
    return out


def _read_custom_spells() -> dict[str, dict]:
    path = custom_spells_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Custom spells file %s could not be read: %s", path, exc)
        return {}
    raw = data.get("spells") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    cleaned = {k: _clean_custom_spell(v) for k, v in raw.items() if k.startswith(CUSTOM_SPELL_PREFIX)}
    return {k: v for k, v in cleaned.items() if v}


def _write_custom_spells(spells: dict[str, dict]) -> None:
    path = custom_spells_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"spells": spells}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def custom_spell_list() -> list[dict]:
    rows = [{**v, "id": k} for k, v in _read_custom_spells().items()]
    return sorted(rows, key=lambda r: r["name"].lower())


def resolve_spell(spell_key: str) -> dict | None:
    """find_spell(), plus this data folder's custom spells."""
    if not spell_key.startswith(CUSTOM_SPELL_PREFIX):
        return find_spell(spell_key)
    sp = _read_custom_spells().get(spell_key)
    return {**sp, "id": spell_key} if sp else None


def _refresh_custom_spells(known: list[dict]) -> None:
    """Bring known custom spells up to date with the library. One the library
    lacks (deleted, or imported from elsewhere) keeps the warband's own copy."""
    custom = [s for s in known if is_custom_spell(s)]
    if not custom:
        return
    library = _read_custom_spells()
    for s in custom:
        sp = library.get(s["id"]) or _clean_custom_spell({**s, "cn": s.get("base_cn")})
        if sp:
            s.update({k: sp[k] for k in ("name", "school", "type", "description")}, base_cn=sp["cn"])


def create_custom_spell(form: dict) -> tuple[bool, str, str | None]:
    sp = _clean_custom_spell(form)
    if not sp:
        return False, "Give the custom spell a name.", None
    spells = _read_custom_spells()
    key = CUSTOM_SPELL_PREFIX + uuid.uuid4().hex[:8]
    spells[key] = sp
    _write_custom_spells(spells)
    return True, f"Created custom spell {sp['name']}.", key


def update_custom_spell(wb: dict, key: str, form: dict) -> tuple[bool, str]:
    spells = _read_custom_spells()
    if key not in spells:
        return False, "Unknown custom spell."
    sp = _clean_custom_spell(form)
    if not sp:
        return False, "Give the custom spell a name."
    spells[key] = sp
    _write_custom_spells(spells)
    # Other warbands pick the change up on their next load.
    _refresh_custom_spells((wb.get("wizard") or {}).get("spells") or [])
    recompute_spell_cns(wb)
    return True, f"Saved custom spell {sp['name']}."


def delete_custom_spell(key: str) -> tuple[bool, str]:
    """Known copies stay: each wizard's entry carries the whole spell."""
    spells = _read_custom_spells()
    if key not in spells:
        return False, "Unknown custom spell."
    name = spells.pop(key)["name"]
    _write_custom_spells(spells)
    return True, f"Deleted custom spell {name}. Wizards who know it keep it."


def _coerce_numeric_homerules(hr: dict) -> None:
    """Force every homerule that defaults to a number back to a number, however
    deep it sits (captain_base_stats, wizard_stat_limits, wizard_level_cap, and
    the per-stat {limit, unlimited} cap grids, which nest two levels). Driven
    off default_homerules() rather than a hand-kept list, so a numeric homerule
    added later is covered automatically, at any depth.

    Without this a single bad value bricks a warband permanently: nothing
    validates an imported file's homerules, and expansions.max_soldiers() calls
    int() on one during warband_limits(), which warband_view calls unguarded —
    so the import succeeds and every later view of that warband is a 500, with
    the delete button living on the page that crashes."""
    def coerce_into(stored: dict, defaults: dict) -> None:
        for key, default in defaults.items():
            if isinstance(default, bool):  # bool is an int subclass — check first
                continue
            if isinstance(default, int):
                stored[key] = _as_int(stored.get(key), default)
            elif isinstance(default, dict):
                # A missing or wrong-typed sub-dict is replaced wholesale, not
                # skipped: soldier_stat_caps/captain_stat_caps nest a second
                # level ({fight: {limit, unlimited}}) that warband_view reads
                # with attribute access, so an absent stat key is a 500 on
                # every later view rather than a merely odd cap.
                if not isinstance(stored.get(key), dict):
                    stored[key] = deepcopy(default)
                else:
                    coerce_into(stored[key], default)

    coerce_into(hr, default_homerules())


def _safe_portrait_ref(rel: object) -> str | None:
    """A stored portrait reference, or None if it isn't one this app could have
    written. Portrait fields survive an export/import round trip untouched, so
    they're untrusted: an absolute path would escape the portraits folder
    entirely (see portrait_filesystem_path). Cleaned here as well as checked on
    read, so a bad reference is dropped once rather than re-checked forever."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts or path.suffix.lower() not in ALLOWED_IMAGE_EXT:
        return None
    return rel


def _normalize_vault_items(items: object) -> list[dict]:
    """Vault entries as {id, name, notes, source} dicts with string values,
    plus an optional catalog_key. A nameless entry is dropped rather than kept
    as None — the warband page calls .strip() on every vault name.

    This rebuilds each entry rather than patching it, so **any new vault field
    has to be copied through here** or it is silently lost on the next save.
    """
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if isinstance(it, dict):
            name = it.get("name")
        else:
            name = it
        if not isinstance(name, str) or not name.strip():
            continue
        src = it if isinstance(it, dict) else {}
        entry = {
            "id": str(src.get("id") or uuid.uuid4().hex[:8]),
            "name": name.strip(),
            "notes": str(src.get("notes") or ""),
            "source": str(src.get("source") or "vault"),
        }
        # Which Shop row this was bought as, so a "Grimoire: Bone Dart" still
        # prices as a grimoire. Only kept when it's a string — it's used as a
        # dict key in shop_prices().
        key = src.get("catalog_key")
        if isinstance(key, str) and key.strip():
            entry["catalog_key"] = key.strip()
        # A Red King artefact the wizard has unlocked (The Red King p.77).
        # Only written when true, so an ordinary item's entry is unchanged.
        if src.get("activated"):
            entry["activated"] = True
        out.append(entry)
    return out


def _normalize_warband(wb: dict) -> dict:
    """Backfill defaults and run migrations on a freshly-parsed warband dict —
    shared by load_warband() and import_warband_json() (B3) so an imported
    file is in current shape immediately rather than waiting for the next
    load to pick up the migration chain.

    Backfill defensively, per-key, everywhere below — not version-gated,
    since new optional fields get added over time and every load should
    still see sane defaults for them regardless of a file's schema_version.

    Also the one place a warband's *types* are enforced. Both callers take
    semi-untrusted input (.warbands files are the exchange format), and a
    wrong-typed field would otherwise flow straight into arithmetic and
    filesystem paths downstream.
    """
    if not isinstance(wb.get("wizard"), dict):
        wb["wizard"] = empty_wizard()
    # Resolve before normalizing roster stats and item slots.
    wb["custom_soldier_types"] = _warband_custom_types(wb)
    wiz = wb["wizard"]
    wb["gold"] = _as_int(wb.get("gold"), STARTING_GOLD)
    wiz["xp"] = _as_int(wiz.get("xp"), 0)
    wiz["level"] = _as_int(wiz.get("level"), 0)
    wiz["portrait"] = _safe_portrait_ref(wiz.get("portrait"))
    if not isinstance(wiz.get("school"), str):
        wiz["school"] = "Elementalist"
    if not isinstance(wiz.get("stats"), dict):
        wiz["stats"] = deepcopy(WIZARD_BASE)
    for stat, value in WIZARD_BASE.items():
        wiz["stats"][stat] = _as_int(wiz["stats"].get(stat, value), value)
    wiz["stats"].setdefault("health", 14)
    wiz.pop("health_current", None)
    # Strict `is True`, not bool(): the badge and the -2 Health hang off this,
    # and a stray "false" string from another tool is truthy under bool() —
    # it would show a homunculus the warband never had. Erring towards False
    # loses nothing a re-cast cannot restore.
    wiz["homunculus"] = wiz.get("homunculus") is True
    wiz.setdefault("has_dagger", True)
    wiz["mutations"] = [x for x in _as_list(wiz.get("mutations")) if isinstance(x, dict)]
    # Iterated by the template and used as a dict key in expansions.REPUTATIONS,
    # so both the list and its members are type-enforced here.
    wiz["reputations"] = [
        r for r in _as_list(wiz.get("reputations")) if isinstance(r, str) and r
    ]
    wiz["permanent_injuries"] = [x for x in _as_list(wiz.get("permanent_injuries")) if isinstance(x, dict)]
    wiz["level_history"] = _as_list(wiz.get("level_history"))
    _resync_permanent_injury_text(wiz)
    wiz.setdefault("portrait_source_name", None)
    if wiz.get("gender") != "female":
        wiz["gender"] = "male"
    fd = wiz.setdefault("fin_dalka", {"attempts": {}})
    if not isinstance(fd, dict):
        fd = wiz["fin_dalka"] = {"attempts": {}}
    if not isinstance(fd.get("attempts"), dict):
        fd["attempts"] = {}
    uf = wiz.setdefault("underworld_favors", {"markers": 0})
    if not isinstance(uf, dict):
        uf = wiz["underworld_favors"] = {"markers": 0}
    uf["markers"] = _as_int(uf.get("markers"), 0)
    # Monster Hunting (Issue 5): spell/potion components the wizard is
    # carrying — see expansions.component_capacity() for the holding limit
    # (driven by Spell Component Bag entries in item_slots, not a field here).
    wiz["components"] = [x for x in _as_list(wiz.get("components")) if isinstance(x, dict)]
    # Wizard state (Lich / Beastcrafter / pact). Backfilled per-key so a warband
    # saved before this existed loads as an ordinary wizard.
    state = wiz.setdefault("state", expansions.default_wizard_state())
    if not isinstance(state, dict):
        state = wiz["state"] = expansions.default_wizard_state()
    for key, value in expansions.default_wizard_state().items():
        state.setdefault(key, value)
    if state.get("kind") not in expansions.WIZARD_STATES:
        state["kind"] = expansions.STATE_NONE
    if state.get("feature") is not None and not isinstance(state.get("feature"), str):
        state["feature"] = None
    # Non-dict entries are dropped, not kept: recompute_spell_cns() calls .get()
    # on every one, so a bare spell-id string from a hand-edit or another tool
    # would otherwise brick the warband on load. Its numbers go straight into
    # arithmetic and its school into a dict lookup (frostgrave_data.
    # school_relation), so both are coerced here as well.
    wiz["spells"] = [sp for sp in _as_list(wiz.get("spells")) if isinstance(sp, dict)]
    for sp in wiz["spells"]:
        for key, fallback in (("base_cn", 10), ("cn", 10), ("cn_improve", 0), ("cn_penalty", 0)):
            if key in sp:
                sp[key] = _as_int(sp[key], fallback)
        for key in ("id", "name", "school", "type", "relation"):
            if key in sp and not isinstance(sp[key], str):
                sp[key] = ""
        if "flourishes" in sp:
            sp["flourishes"] = [f for f in _as_list(sp["flourishes"]) if isinstance(f, str)]
    _refresh_custom_spells(wiz["spells"])
    wb["vault_items"] = _normalize_vault_items(wb.get("vault_items"))
    wb.setdefault("giant_blooded_pending", False)
    wb.setdefault("thrall_pending", False)
    bm = wb.setdefault("black_market", {"rolls_used": 0})
    if not isinstance(bm, dict):
        bm = wb["black_market"] = {"rolls_used": 0}
    bm["rolls_used"] = _as_int(bm.get("rolls_used"), 0)
    # black_market_buy_item() indexes offer["id"], entry["id"] and
    # entry["name"] directly.
    bm["offers"] = [
        o for o in _as_list(bm.get("offers")) if isinstance(o, dict) and isinstance(o.get("id"), str)
    ]
    for offer in bm["offers"]:
        offer["entries"] = [
            e
            for e in _as_list(offer.get("entries"))
            if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("name"), str)
        ]
        for entry in offer["entries"]:
            # Reaches arithmetic in black_market_buy_item().
            entry["price"] = max(0, _as_int(entry.get("price"), 0))
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    if not isinstance(mh, dict):
        mh = wb["monster_hunting"] = {"kills": [], "prizes": [], "bags_bought": 0}
    mh["kills"] = [k for k in _as_list(mh.get("kills")) if isinstance(k, dict)]
    mh["prizes"] = [p for p in _as_list(mh.get("prizes")) if isinstance(p, dict)]
    mh["bags_bought"] = _as_int(mh.get("bags_bought"), 0)
    horse = wb.setdefault("horse", {"owned": False, "rider": None})
    if not isinstance(horse, dict):
        horse = wb["horse"] = {"owned": False, "rider": None}
    horse.setdefault("owned", False)
    if not isinstance(horse.get("rider"), dict):
        horse["rider"] = None
    else:
        # backup and delta are both read as {stat: int} and drive stat
        # arithmetic on dismount, so a junk value would corrupt the rider.
        for field in ("backup", "delta"):
            raw = horse["rider"].get(field)
            horse["rider"][field] = (
                {k: _as_int(v, 0) for k, v in raw.items() if isinstance(k, str)}
                if isinstance(raw, dict)
                else {}
            )
    horse["upgrades"] = [u for u in _as_list(horse.get("upgrades")) if isinstance(u, str)]
    _normalize_animal_mutation(horse)
    wb["supply_points"] = _as_int(wb.get("supply_points"), 0)
    transport = wb.setdefault("cargo_transport", {"owned": False, "upgrades": []})
    if not isinstance(transport, dict):
        transport = wb["cargo_transport"] = {"owned": False, "upgrades": []}
    transport.setdefault("owned", False)
    transport["upgrades"] = [
        k for k in _as_list(transport.get("upgrades")) if k in CARGO_TRANSPORT_UPGRADES
    ]
    if not isinstance(wb.get("base"), dict):
        wb["base"] = empty_base()
    else:
        # location is looked up in BASE_LOCATIONS and resources is iterated, so
        # an unhashable or non-iterable value raises out of _normalize_warband
        # itself — which load_warband() doesn't catch, unlike the import route.
        # notes reaches .strip() in pdf_export.build_warband_pdf().
        base = wb["base"]
        base["brewery_will"] = base.get("brewery_will") is True
        if not isinstance(base.get("location"), str) or base["location"] not in BASE_LOCATIONS:
            base["location"] = "none"
        base["resources"] = [
            r for r in _as_list(base.get("resources")) if isinstance(r, str) and r in BASE_RESOURCES
        ]
        base["notes"] = base["notes"] if isinstance(base.get("notes"), str) else ""
    if not isinstance(wb.get("apprentice"), dict):
        wb["apprentice"] = None
    if wb.get("apprentice"):
        ap = wb["apprentice"]
        ap["portrait"] = _safe_portrait_ref(ap.get("portrait"))
        ap.setdefault("has_dagger", True)
        ap["mutations"] = [x for x in _as_list(ap.get("mutations")) if isinstance(x, dict)]
        ap["permanent_injuries"] = [x for x in _as_list(ap.get("permanent_injuries")) if isinstance(x, dict)]
        _resync_permanent_injury_text(ap)
        ap.setdefault("portrait_source_name", None)
        ap.pop("health_current", None)
        if ap.get("gender") != "female":
            ap["gender"] = "male"
        ap["components"] = [x for x in _as_list(ap.get("components")) if isinstance(x, dict)]
        # Reaches arithmetic (the dismissal refund), so _as_int, not setdefault:
        # a file carrying an explicit null or a string here would otherwise
        # crash or refund nonsense. Absent means an apprentice hired before the
        # price scaled — see apprentice_cost_paid().
        ap["cost_paid"] = max(0, _as_int(ap.get("cost_paid"), APPRENTICE_COST))
    if not isinstance(wb.get("homerules"), dict):
        wb["homerules"] = default_homerules()
    hr = wb["homerules"]
    for k, v in default_homerules().items():
        hr.setdefault(k, v)
    _coerce_numeric_homerules(hr)
    # Not covered by _coerce_numeric_homerules (bools are skipped there), and a
    # key present but explicitly null would read as symmetry switched off.
    if not isinstance(hr.get("school_relations_symmetric"), bool):
        hr["school_relations_symmetric"] = True
    if not isinstance(hr.get("dire_hound_counts_as_hound"), bool):
        hr["dire_hound_counts_as_hound"] = True
    if not isinstance(hr.get("enabled_sources"), dict):
        hr["enabled_sources"] = {}
    es = hr["enabled_sources"]
    for book in SOURCE_BOOKS:
        es.setdefault(book, False)
    if not isinstance(wb.get("captain"), dict):
        wb["captain"] = None
    if wb.get("captain"):
        cap = wb["captain"]
        if not isinstance(cap.get("stats"), dict):
            cap["stats"] = deepcopy(CAPTAIN_BASE)
        cap.pop("bonus_choice", None)  # removed: fixed +3F/+2S hire bonus no longer exists
        cap["portrait"] = _safe_portrait_ref(cap.get("portrait"))
        cap["xp"] = _as_int(cap.get("xp"), 0)
        cap["level"] = _as_int(cap.get("level"), 0)
        cap.setdefault("bonus_extra_stat", None)
        cap.setdefault("xp", 0)
        cap["level_history"] = _as_list(cap.get("level_history"))
        cap.setdefault("has_dagger", True)
        cap.setdefault("notes", "")
        cap.setdefault("portrait", None)
        cap.setdefault("origin", "hired")
        cap["gender"] = "female" if cap.get("gender") == "female" else "male"
        cap["known_tricks"] = _as_list(cap.get("known_tricks"))
        cap["mutations"] = [x for x in _as_list(cap.get("mutations")) if isinstance(x, dict)]
        cap["permanent_injuries"] = [
            x for x in _as_list(cap.get("permanent_injuries")) if isinstance(x, dict)
        ]
        _resync_permanent_injury_text(cap)
        cap.setdefault("portrait_source_name", None)
        cap.setdefault("level", 0)
        n = int(hr.get("captain_item_slots", CAPTAIN_ITEM_SLOTS))
        if cap.get("origin") == "promoted":
            n = int(hr.get("promote_captain_item_slots", PROMOTE_CAPTAIN_ITEM_SLOTS))
        cap["item_slots"] = normalize_item_slots(cap.get("item_slots"), n)
    if not isinstance(wb.get("soldiers"), list):
        wb["soldiers"] = []
    wb["soldiers"] = [s for s in wb["soldiers"] if isinstance(s, dict)]
    for s in wb["soldiers"]:
        s["portrait"] = _safe_portrait_ref(s.get("portrait"))
        s["xp"] = _as_int(s.get("xp"), 0)
        s["level"] = _as_int(s.get("level"), 0)
        s.setdefault("id", uuid.uuid4().hex[:10])
        s["name"] = s["name"] if isinstance(s.get("name"), str) else ""
        # Both are dict-lookup keys downstream (get_soldier(), and
        # KNIGHTLY_ORDER_BY_ID in enrich_soldier/pdf_export), so a list or dict
        # here is an unhashable-type crash rather than a miss.
        s["type_key"] = s["type_key"] if isinstance(s.get("type_key"), str) else ""
        if not isinstance(s.get("knightly_order"), str):
            s["knightly_order"] = None
        if not isinstance(s.get("status"), str):
            s["status"] = "active"
        # Decides whether this soldier occupies a roster slot
        # (active_permanent_soldiers()), so a truthy non-bool from a
        # hand-edited file must not read as "off-roster by accident".
        s["underworld_muscle"] = s.get("underworld_muscle") is True
        # The Inn's stay-at-base soldier. Same reasoning as underworld_muscle:
        # a truthy non-bool from a hand-edited file must not read as True.
        s["at_inn"] = s.get("at_inn") is True
        s.setdefault("portrait_source_name", None)
        s["mutations"] = [x for x in _as_list(s.get("mutations")) if isinstance(x, dict)]
        s["demonic_attributes"] = [
            {k: str(x.get(k) or "") for k in ("tier", "name", "text")}
            for x in _as_list(s.get("demonic_attributes"))
            if isinstance(x, dict) and isinstance(x.get("name"), str) and x["name"].strip()
        ]
        s["modifications"] = [x for x in _as_list(s.get("modifications")) if isinstance(x, dict)]
        s["permanent_injuries"] = [x for x in _as_list(s.get("permanent_injuries")) if isinstance(x, dict)]
        _normalize_animal_mutation(s)
        if "companion" in s:
            if not isinstance(s["companion"], dict):
                s["companion"] = {}
            _normalize_animal_mutation(s["companion"])
        _resync_permanent_injury_text(s)
        s.pop("health_current", None)
        # Coerced, not merely backfilled: enrich_soldier() feeds these straight
        # into int() arithmetic. The catalog entry is the fallback, but a
        # type_key this build doesn't know (a renamed one, or a file written by
        # a build carrying more supplements) leaves it empty — so a second
        # fallback is needed, or the old setdefault(k, info.get(k)) writes None
        # back and every later view of that warband is a 500.
        info = get_soldier(s.get("type_key", ""), wb) or {}
        for k in ("fight", "shoot", "will", "health"):
            s[k] = _as_int(s.get(k), _as_int(info.get(k), 0))
        # Move and Armour are catalog-only — a hired soldier never stores them,
        # so enrich_soldier()'s {**catalog, **soldier} merge supplies them and a
        # later data fix to a soldier type still reaches existing warbands.
        # Only repair one that's already stored (and wrong-typed); never add it.
        for k in ("move", "armour"):
            if k in s:
                s[k] = _as_int(s[k], _as_int(info.get(k), 0))
        counts = s.setdefault("levelup_counts", {stat: 0 for stat in LEVELUP_STATS})
        if not isinstance(counts, dict):
            counts = s["levelup_counts"] = {stat: 0 for stat in LEVELUP_STATS}
        for stat in LEVELUP_STATS:
            counts[stat] = _as_int(counts.get(stat), 0)
        s["level_history"] = _as_list(s.get("level_history"))

    _run_migrations(wb)

    # item_slots normalization must run after migrations (which may populate
    # item_slots from legacy "items" for the first time) so an already-list
    # item_slots also gets re-padded/trimmed to the current slot count even
    # when no migration fired.
    wiz["item_slots"] = normalize_item_slots(wiz.get("item_slots"), expansions.wizard_item_slots(wb))
    if wb.get("apprentice"):
        ap = wb["apprentice"]
        ap["item_slots"] = normalize_item_slots(ap.get("item_slots"), expansions.apprentice_item_slots(wb))
        sync_apprentice(wb)

    # Soldiers: same rule as above, plus a one-time migration from the old,
    # never-rendered "items" field (a list of {"name": ...} dicts) — folded in
    # here rather than as a MIGRATIONS entry since the target slot count is
    # per-type-key (expansions.soldier_item_slots), not a fixed constant.
    for s in wb.get("soldiers") or []:
        current = _coerce_item_slot_strings(s.get("item_slots") or s.get("items"))
        n = expansions.soldier_item_slots(wb, s.get("type_key", ""), current)
        s["item_slots"] = normalize_item_slots(current, n)
        s.pop("items", None)

    return wb


def load_warband(warband_id: str) -> Warband | None:
    path = warband_path(warband_id)
    if not path.is_file():
        return None
    try:
        wb = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Warband file %s could not be read: %s", path, exc)
        return None
    wb = _normalize_warband(wb)
    # A hand-edited file can carry a non-string id. The view survives it, but
    # warband_path() then raises out of the next save_warband() and every
    # mutation 500s. The filename is the authority for a file found by it.
    if not isinstance(wb.get("id"), str) or not wb["id"].strip():
        wb["id"] = _sanitize_filename(warband_id)
    return wb


def save_warband(wb: Warband) -> None:
    if wb.get("apprentice"):
        sync_apprentice(wb)
    wb.setdefault("schema_version", SCHEMA_VERSION)
    wb["updated"] = _now()
    # Embedded so an exported warband still renders where the type is unknown.
    wb["custom_soldier_types"] = _warband_custom_types(wb)
    path = warband_path(wb["id"])
    data = json.dumps(wb, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if path.is_file():
        bak = path.with_suffix(".bak")
        try:
            shutil.copy2(path, bak)
        except OSError as exc:
            logger.warning("Could not write backup %s for warband %s: %s", bak, wb.get("id", "?"), exc)
    os.replace(tmp, path)


def delete_warband(warband_id: str) -> bool:
    path = warband_path(warband_id)
    ok = False
    if path.is_file():
        path.unlink()
        ok = True
    pdir = portrait_dir(warband_id)
    if pdir.is_dir():
        for f in pdir.iterdir():
            try:
                f.unlink()
            except OSError:
                pass
        try:
            pdir.rmdir()
        except OSError:
            pass
    return ok


def _copy_portrait_file(rel: str | None, old_id: str, new_id: str) -> str | None:
    """Copy a portrait file into the new warband folder; return new relative path."""
    if not rel:
        return None
    src = portrait_filesystem_path(rel)
    if not src:
        # try as old_id/filename
        name = Path(rel).name
        src = portraits_root_dir() / old_id / name
        if not src.is_file():
            return None
    dest_dir = portrait_dir(new_id)
    dest = dest_dir / src.name
    try:
        shutil.copy2(src, dest)
    except OSError:
        return None
    return f"{new_id}/{dest.name}"


def rename_warband(warband_id: str, new_name: str) -> tuple[bool, str]:
    """Change a warband's display name. The id and save file are unaffected."""
    wb = load_warband(warband_id)
    if not wb:
        return False, "Warband not found."
    new_name = new_name.strip()
    if not new_name:
        return False, "Name cannot be empty."
    old_name = wb.get("name", warband_id)
    wb["name"] = new_name
    wb["updated"] = _now()
    add_history(wb, f"Renamed from “{old_name}” to “{new_name}”.")
    save_warband(wb)
    return True, f"Renamed to “{new_name}”."


def duplicate_warband(source_id: str, new_name: str | None = None) -> tuple[Warband | None, str]:
    """Deep-copy a warband (data + portraits) under a new id and name."""
    src = load_warband(source_id)
    if not src:
        return None, "Warband not found."

    wb = deepcopy(src)
    old_id = src.get("id") or source_id
    base_name = (new_name or "").strip() or f"{src.get('name', 'Warband')} (copy)"
    new_id = new_warband_id(base_name)

    wb["id"] = new_id
    wb["name"] = base_name
    wb["created"] = _now()
    wb["updated"] = _now()

    # Portraits: wizard
    wiz = wb.setdefault("wizard", {})
    wiz["portrait"] = _copy_portrait_file(wiz.get("portrait"), old_id, new_id)

    # Apprentice
    if wb.get("apprentice"):
        ap = wb["apprentice"]
        ap["portrait"] = _copy_portrait_file(ap.get("portrait"), old_id, new_id)

    if wb.get("captain"):
        cap = wb["captain"]
        cap["portrait"] = _copy_portrait_file(cap.get("portrait"), old_id, new_id)

    # Soldiers: new ids + portraits
    new_sids: dict[str, str] = {}
    for s in wb.get("soldiers") or []:
        old_sid = s.get("id")
        s["id"] = uuid.uuid4().hex[:10]
        if old_sid:
            new_sids[old_sid] = s["id"]
        old_por = s.get("portrait")
        # portrait may be named soldier_<old_sid>.ext
        new_por = _copy_portrait_file(old_por, old_id, new_id)
        if new_por and old_sid:
            # rename file to match new soldier id if possible
            src_path = portrait_filesystem_path(new_por)
            if src_path and src_path.is_file():
                ext = src_path.suffix
                dest = portrait_dir(new_id) / f"soldier_{s['id']}{ext}"
                try:
                    if dest != src_path:
                        shutil.move(str(src_path), str(dest))
                        new_por = f"{new_id}/{dest.name}"
                except OSError:
                    pass
        s["portrait"] = new_por

    rider = (wb.get("horse") or {}).get("rider")
    if rider and rider.get("kind") == "soldier" and rider.get("soldier_id") in new_sids:
        rider["soldier_id"] = new_sids[rider["soldier_id"]]

    # Vault item ids unique
    for it in wb.get("vault_items") or []:
        it["id"] = uuid.uuid4().hex[:8]

    hist = wb.setdefault("history", [])
    hist.append(
        {
            "when": _now(),
            "text": f"Duplicated from “{src.get('name', old_id)}” as “{base_name}”.",
        }
    )

    save_warband(wb)
    return wb, f"Duplicated as “{base_name}”."


def export_warband_json(wb: Warband) -> str:
    return json.dumps({**wb, "custom_soldier_types": _warband_custom_types(wb)}, indent=2, ensure_ascii=False)


def import_warband_json(raw: str) -> Warband:
    data = json.loads(raw)
    if not isinstance(data, dict) or "wizard" not in data:
        raise ValueError("Invalid warband file")
    raw_id = data.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        old_id = _sanitize_filename(raw_id)
    else:
        old_id = new_warband_id(data.get("name", "imported"))
    if warband_path(old_id).is_file():
        data["id"] = new_warband_id(data.get("name", "imported"))
    else:
        data["id"] = old_id
    data.setdefault("soldiers", [])
    data.setdefault("history", [])
    data.setdefault("gold", STARTING_GOLD)
    data.setdefault("notes", "")
    data.setdefault("vault_items", [])
    data.setdefault("apprentice", None)
    data.setdefault("created", _now())
    wb = _normalize_warband(data)
    # A ref into another warband's folder (an export re-imported while the
    # original still exists gets a new id) would share that warband's files:
    # deleting it deletes these pictures. Copy them in instead.
    new_id = wb["id"]
    figures = [wb.get("wizard"), wb.get("apprentice"), wb.get("captain"), *wb.get("soldiers", [])]
    for fig in figures:
        if isinstance(fig, dict) and fig.get("portrait"):
            if Path(fig["portrait"]).parts[0] != _sanitize_filename(new_id):
                fig["portrait"] = _copy_portrait_file(fig["portrait"], old_id, new_id)
    return wb


def restore_portraits_by_name(wb: dict, files: "Iterable[FileStorage]") -> int:
    """Matches uploaded files (from the Import page's optional 'pictures'
    field) against each character's remembered portrait_source_name and
    reapplies any matches — portrait bytes are never included in an export,
    only this filename pointer, so re-selecting the same picture files on
    import brings them back without a per-character manual re-upload.
    Returns how many were restored."""
    by_name = {}
    for f in files:
        if f and f.filename:
            by_name.setdefault(f.filename.strip().lower(), f)
    if not by_name:
        return 0
    targets = [(wb.get("wizard"), "wizard")]
    if wb.get("apprentice"):
        targets.append((wb["apprentice"], "apprentice"))
    if wb.get("captain"):
        targets.append((wb["captain"], "captain"))
    for s in wb.get("soldiers") or []:
        targets.append((s, f"soldier_{s.get('id')}"))
    count = 0
    for entity, role in targets:
        if not entity:
            continue
        wanted = (entity.get("portrait_source_name") or "").strip().lower()
        if wanted and wanted in by_name:
            apply_portrait(entity, wb["id"], role, by_name[wanted])
            count += 1
    return count


def save_portrait(warband_id: str, role: str, file_storage: "FileStorage | None") -> str | None:
    """Save uploaded image. role = wizard | apprentice | soldier_<id>. Returns relative path."""
    if not file_storage or not file_storage.filename:
        return None
    ext = Path(file_storage.filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXT:
        raise InvalidUpload("Image must be jpg, png, gif, or webp.")
    safe_role = _sanitize_filename(role)
    dest = portrait_dir(warband_id) / f"{safe_role}{ext}"
    # Remove old portraits for same role
    for old in portrait_dir(warband_id).glob(f"{safe_role}.*"):
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    file_storage.save(dest)
    return f"{_sanitize_filename(warband_id)}/{dest.name}"


def apply_portrait(entity: dict, warband_id: str, role: str, file_storage: "FileStorage | None") -> None:
    """Saves an uploaded portrait onto a character dict and remembers the
    browser-supplied original filename (portrait_source_name) so a later
    Import can re-match and reapply it — see restore_portraits_by_name()."""
    if not (file_storage and file_storage.filename):
        return
    entity["portrait"] = save_portrait(warband_id, role, file_storage)
    entity["portrait_source_name"] = file_storage.filename


def _move_portrait_to_role(warband_id: str, rel: str | None, old_role: str, new_role: str) -> str | None:
    """Rename a figure's portrait file when the figure changes role, so the
    next holder of `old_role` can't overwrite or delete it via save_portrait()'s
    per-role glob. A ref that isn't this warband's `old_role` file is returned
    unchanged."""
    path = portrait_filesystem_path(rel)
    if not path or path.stem != _sanitize_filename(old_role):
        return rel
    folder = portrait_dir(warband_id)
    if path.parent != folder.resolve():
        return rel
    safe_role = _sanitize_filename(new_role)
    dest = folder / f"{safe_role}{path.suffix}"
    for old in folder.glob(f"{safe_role}.*"):
        try:
            old.unlink()
        except OSError:
            pass
    try:
        path.replace(dest)
    except OSError:
        return rel
    return f"{_sanitize_filename(warband_id)}/{dest.name}"


def remove_portrait(entity: dict, warband_id: str, role: str) -> None:
    """Deletes any saved portrait file for this role so the character
    reverts to showing default artwork again."""
    safe_role = _sanitize_filename(role)
    for old in portrait_dir(warband_id).glob(f"{safe_role}.*"):
        try:
            old.unlink()
        except OSError:
            pass
    entity["portrait"] = None
    entity.pop("portrait_source_name", None)


def portrait_filesystem_path(rel: str | None) -> Path | None:
    """Resolve a stored portrait reference to a real file inside the portraits
    folder, or None. Portrait fields come out of imported .warbands files, so
    `rel` is untrusted: an absolute path would silently escape containment,
    because pathlib's `/` discards the left operand when the right is absolute
    (portraits_root / "C:/x.png" is just "C:/x.png"). Flag checks alone can't
    catch every shape of that (symlinks, drive-relative "C:foo"), so the final
    path is resolved and checked for containment as well."""
    if not rel:
        return None
    parts = Path(rel)
    if parts.is_absolute() or ".." in parts.parts:
        return None
    root = portraits_root_dir().resolve()
    try:
        path = (root / parts).resolve()
    except OSError:
        return None
    if not path.is_relative_to(root):
        return None
    return path if path.is_file() else None


def resolve_portrait_path(
    rel: str | None,
    kind: str,
    type_key: str | None = None,
    gender: str | None = None,
    state: str | None = None,
) -> Path | None:
    """The picture to actually show: the uploaded one if there is one, else the
    default that ships with the app. Used by the PDF export; the web templates go
    through the portrait_src() Jinja global for the same decision."""
    path = portrait_filesystem_path(rel)
    if path:
        return path
    name = default_portrait_name(kind, type_key, gender, state)
    return (DEFAULT_PORTRAIT_DIR / name) if name else None


def _soldier_is_specialist(wb: dict, s: dict) -> bool:
    """A soldier's catalog category, or "specialist" if a Construct
    Modification (Projectile Weapon) forced it — see add_construct_modification."""
    if s.get("forced_specialist"):
        return True
    info = get_soldier(s.get("type_key", ""), wb) or {}
    return info.get("category") == "specialist"


def count_specialists(wb: dict) -> int:
    n = 0
    for s in wb.get("soldiers") or []:
        if s.get("status") == "dead":
            continue
        if _soldier_is_specialist(wb, s):
            n += 1
    return n


def active_soldiers(wb: dict) -> list[dict]:
    return [s for s in (wb.get("soldiers") or []) if s.get("status") != "dead"]


def fallen_members(wb: dict) -> list[tuple[str, dict]]:
    """(kind, figure) for everyone marked dead, kinds as in _status_target()."""
    figures = [(kind, wb.get(kind)) for kind in ("wizard", "apprentice", "captain")]
    figures += [("soldier", s) for s in wb.get("soldiers") or []]
    return [(kind, f) for kind, f in figures if f and f.get("status") == "dead"]


def active_permanent_soldiers(wb: dict) -> list[dict]:
    """Active soldiers excluding temporary members (Raise Zombie, Summon
    Demon) — those don't occupy a permanent roster slot."""
    return [
        s for s in active_soldiers(wb)
        if not SOLDIERS.get(s.get("type_key", ""), {}).get("temporary")
        # Underworld hired muscle is permanent but explicitly off-roster
        # (Spellcaster Issue 3) — see hire_underworld_muscle().
        and not s.get("underworld_muscle")
    ]


def soldier_count(wb: dict) -> int:
    """Permanent active soldiers plus the Captain (if any) — a Captain occupies
    a soldier slot just like any other roster member, on top of their own
    specialist slot (see specialist_count). Temporary members (Raise Zombie,
    Summon Demon) don't count towards this."""
    return len(active_permanent_soldiers(wb)) + (1 if wb.get("captain") else 0)


def specialist_count(wb: dict) -> int:
    """Specialist soldiers plus the Captain (if any) — a Captain always counts
    as a specialist, regardless of what type they were hired/promoted as,
    UNLESS Legendary Soldiers are enabled: the book then makes the Captain a
    Legendary Soldier instead (see expansions.legendary_soldiers_enabled()
    and legendary_soldier_count() below), so they stop occupying a
    specialist slot and occupy a Legendary one instead."""
    captain_is_specialist = bool(wb.get("captain")) and not expansions.legendary_soldiers_enabled(wb)
    return count_specialists(wb) + (1 if captain_is_specialist else 0)


def legendary_soldier_count(wb: dict) -> int:
    """Active Legendary Soldiers on the roster (Spellcaster Magazine, Issue 4),
    plus the Captain if Legendary Soldiers are enabled (the book: "Captains
    ... are now considered Legendary Soldiers") — see
    expansions.max_legendary_soldiers() for the wizard-level-gated cap."""
    count = sum(1 for s in active_soldiers(wb) if s.get("type_key") in LEGENDARY_SOLDIER_TYPE_KEYS)
    if wb.get("captain") and expansions.legendary_soldiers_enabled(wb):
        count += 1
    return count


def warband_limits(wb: dict) -> dict:
    soldiers = active_soldiers(wb)
    n_soldiers = soldier_count(wb)
    specs = specialist_count(wb)
    spent = 0
    # Approximate gold spent on current roster from costs (not perfect for refunds)
    if wb.get("apprentice"):
        spent += apprentice_cost_paid(wb)
    if wb.get("captain"):
        spent += int((wb.get("homerules") or {}).get("captain_hiring_cost", CAPTAIN_HIRING_COST))
    for s in soldiers:
        type_key = s.get("type_key", "")
        info = get_soldier(type_key, wb) or {}
        spent += expansions.soldier_cost(wb, info, type_key, include_discount=False)
        if s.get("giant_blooded"):
            spent += GIANT_BLOODED_COST
    wiz = wb.get("wizard") or {}
    xp = int(wiz.get("xp", 0))
    level = int(wiz.get("level", 0))
    per_level = expansions.xp_per_level(wb)
    cap = expansions.max_soldiers(wb)
    spec_cap = expansions.max_specialists(wb)
    legendary = legendary_soldier_count(wb)
    legendary_cap = expansions.max_legendary_soldiers(wb)
    return {
        "soldiers": n_soldiers,
        "max_soldiers": cap,
        "specialists": specs,
        "max_specialists": spec_cap,
        "soldiers_ok": n_soldiers <= cap,
        "specialists_ok": specs <= spec_cap,
        "legendary_soldiers": legendary,
        "max_legendary_soldiers": legendary_cap,
        "legendary_soldiers_ok": legendary <= legendary_cap,
        "has_apprentice": wb.get("apprentice") is not None,
        "apprentice_cost": APPRENTICE_COST,
        "starting_gold": STARTING_GOLD,
        "gold": int(wb.get("gold", 0)),
        "roster_cost_estimate": spent,
        "xp": xp,
        "level": level,
        "xp_per_level": per_level,
        "xp_to_next": xp_to_next_level(xp, level, per_level),
        "unused_xp": unused_xp(xp, level, per_level),
        "pending_levels": max(0, level_from_xp(xp, per_level, expansions.max_wizard_level(wb)) - level),
    }


def enrich_soldier(wb: dict, s: dict) -> dict:
    type_key = s.get("type_key", "")
    cat = get_soldier(type_key, wb) or {}
    out = {**cat, **s}
    out["type_name"] = cat.get("name", type_key or "?")
    out["category"] = "specialist" if s.get("forced_specialist") else cat.get("category", "standard")
    # Live cost, not what was paid at hire time — same rule as everywhere else
    # cost is computed (hireable list, warband_limits): homerule adjustments
    # (Edition 2 toggle, Beastcrafter surcharge) always apply to the current
    # settings, not a value frozen at hire time. Carrier Pigeons' discount is
    # the one exception (include_discount=False): it cuts the cost of hiring,
    # not a standing price break on the roster, so it must not retroactively
    # cheapen a soldier already paid for in full.
    out["cost"] = (
        expansions.soldier_cost(wb, cat, type_key, include_discount=False) if cat else s.get("cost", 0)
    )
    out["gear"] = expansions.free_dagger_gear(wb, type_key, out.get("gear", ""))
    out["knightly_order_info"] = KNIGHTLY_ORDER_BY_ID.get(s.get("knightly_order") or "")
    # Armour/Move bonuses from an equipped Shield/Armour item — same idiom as
    # captain_effective_stats(); computed fresh from item_slots every time so
    # it can't drift from whatever the soldier currently has equipped.
    bonus = equipment_bonuses(s.get("item_slots") or [])
    out["armour"] = int(out.get("armour", 0)) + bonus["armour"]
    if expansions.is_horse_rider(wb, "soldier", s.get("id")):
        out["armour"] = max(expansions.MOUNTED_ARMOUR_FLOOR, out["armour"])
    out["move"] = int(out.get("move", 0)) + bonus["move"]
    out["fight"] = int(out.get("fight", 0)) + bonus["fight"]
    out["shoot"] = int(out.get("shoot", 0)) + bonus["shoot"]
    out["will"] = int(out.get("will", 0)) + bonus["will"] + expansions.brewery_will_bonus(wb)
    out = expansions.with_animal_mutation(out, s.get("animal_mutation"))
    out = expansions.apply_hunger_penalty(out, s.get("status"))
    out["possessed_stats"] = expansions.possessed_stats(cat, out)
    return out


# Default names for a newly hired soldier left blank on the hire form.
# Male only for now — see todo.md for adding a female pool and a gender
# picker to the hire panel, matching the wizard/apprentice creation flow.
RANDOM_SOLDIER_NAMES_MALE = [
    "Osten Cade", "Gideon", "Silas Lark", "Hobb Rill", "Griswold", "Marnie Harrow",
    "Ode", "Cobb", "Dune", "Wendel Drake", "Faro Fenn", "Isham Sorrow", "Otto Rook",
    "Tobin Winters", "Linus", "Faro Locke", "Quint", "Emeric Sable", "Munro Keane",
    "Kess", "Tam Wick", "Pip Isley", "Bexley", "Quint Doyle", "Marnie Stone",
    "Pox Marsh", "Cole Wick", "Elton", "Nye Crane", "Vance Gore", "Bram", "Cole Rill",
    "Gideon Quist", "Oren Oakes", "Faro Hollis", "Rye Pryde", "Gable", "Cole",
    "Wyle Fenn", "Oren Fenn", "Munro Moss", "Jasper", "Ashwin", "Rowan North",
    "Marnie", "Kip", "Vex Rook", "Nye North", "Hobbes", "Hobb Isley", "Farris",
    "Hobb Wolfe", "Finch Lark", "Trell Sable", "Tam", "Gable Grey", "Ulm Locke",
    "Perrin North", "Quill Pike", "Otto", "Wendel", "Osten Frost", "Ulm Crane",
    "Quint Vance", "Wick Quill", "Gideon Kane", "Perrin Marrow", "Ives", "Rowan",
    "Ulm Cade", "Munro Fenn", "Ulm Harrow", "Perrin Sorrow", "Alder Sable",
    "Corin Sorrow", "Dag", "Munro Rook", "Vance Kane", "Loam Winters", "Pox",
    "Hale Stone", "Alder Doyle", "Jace Vance", "Ulfric Marsh", "Zed", "Barn",
    "Loam Kane", "Hobbes Hale", "Fitch Sable", "Finch", "Hobb Winters", "Jace",
    "Quill", "Ulm", "Munro Wolfe", "Bram Crane", "Tam Kane", "Dash Hollow", "Dash",
    "Bram Gore", "Kip Sable", "Hobb", "Trell Winters", "Pip Sable", "Norr Crane",
    "Gable Isley", "Zeb Marsh", "Oren Isley", "Jory", "Tam Rook", "Hale Sorrow",
    "Marnie Winters", "Cole Quist", "Rye", "Bram Doyle", "Elton Quill", "Gideon Grey",
    "Vex Wick", "Lowell North", "Rye Falk", "Otto Winters", "Alder", "Rand",
    "Jory Thorne", "Linus Cole", "Kip Falk", "Twig Hollow", "Wick Marsh", "Silas",
    "Dag Pryde", "Farris Gore", "Dag Winters", "Isham Doyle", "Ashwin Rook",
    "Stigg Oakes", "Finch Vane", "Yorik Doyle", "Elton Lark", "Isham Gore",
    "Marnie Sable", "Nye Moss", "Ashwin Doyle", "Otto Quist", "Yew", "Kess Marsh",
    "Hobb Hollow", "Kip Grey", "Rowan Doyle", "Jasper Pryde", "Nye Isley",
    "Tobin Sable", "Vex Thorne", "Isham Oakes", "Emeric", "Kip Frost", "Rand Pryde",
    "Yorik Vance", "Ashwin Isley", "Ulm Kane", "Loam", "Trell", "Zeb Rill",
    "Merric Frost", "Quint Lark", "Rooke Quill", "Jasper Wick", "Lowell Fane",
    "Otto Isley", "Loam Fenn", "Faro Grey", "Hale Fenn", "Hale Thorne", "Kess Moss",
    "Gideon North", "Farris Quist", "Marnie Cole", "Gideon Harrow", "Vance", "Yorik",
    "Quint Hale", "Linus Stone", "Dash Ash", "Corin", "Dash Pike", "Hobbes Hollow",
    "Emeric Marsh", "Munro Cade", "Wendel Marsh", "Faro Harrow", "Vex", "Hobb Rook",
    "Osten Rook", "Twig", "Ashwin Marsh", "Emeric Moss", "Pox Marrow", "Otto Crane",
    "Nye Vance", "Pox Cole", "Zeb Pryde",
]

# Animal companions/war hounds and demons get their own pools — a human name
# from RANDOM_SOLDIER_NAMES_MALE doesn't suit either. Hired in small numbers
# (at most a couple of animals; a demon is capped at one summoned + one
# permanent + one pact boon at a time), so neither needs 200 entries the way
# the soldier/wizard/captain pools do.
RANDOM_ANIMAL_NAMES = [
    "Fang", "Shadow", "Brutus", "Storm", "Ranger", "Scout", "Ash", "Rook", "Talon",
    "Briar", "Ember", "Frost", "Gnaw", "Howl", "Ivy", "Jasper", "Karst", "Lupa",
    "Moss", "Nettle", "Onyx", "Pike", "Quartz", "Rowan", "Sable", "Thorn", "Ursa",
    "Vex", "Willow", "Yowl", "Bramble", "Cinder", "Dusk", "Elk", "Ferox", "Grit",
    "Hollow", "Iron", "Juniper", "Kestrel", "Lichen", "Marrow", "Needle", "Oak",
    "Pebble", "Quill", "Ridge", "Snag", "Tundra", "Warg", "Bristle", "Claw", "Drift",
    "Echo", "Flint", "Growl", "Hazel", "Ink", "Birch", "Clover", "Dune", "Elder",
    "Fen", "Gorse", "Heath", "Larch", "Mica", "Nook", "Otter", "Pinecone", "Quench",
    "Reed", "Slate", "Thistle", "Umber", "Vole", "Wisp", "Yew", "Bracken", "Coal",
    "Old Claw", "Grey Kestrel", "Broken Echo", "Swift Ash", "Silent Grit", "Old Umber",
    "Fierce Storm", "Swift Gorse", "Grim Quartz", "Silent Otter", "Sly Briar",
    "Fierce Marrow", "Grim Claw", "Swift Cinder", "Swift Heath", "Bold Hazel",
    "Broken Pinecone", "Grim Thorn", "Wild Ferox", "Sly Reed", "Fierce Nook",
    "Bold Moss", "Wild Ranger", "Fierce Scout", "Old Thistle", "Broken Elk",
    "Bold Shadow", "Broken Marrow", "Grey Oak", "Bold Oak", "Wild Talon", "Wild Ridge",
    "Silent Dusk", "Fierce Clover", "Bold Lichen", "Old Scout", "Broken Juniper",
    "Bold Frost", "Swift Hollow", "Fierce Drift", "Swift Scout", "Bold Briar",
    "Silent Needle", "Sly Shadow", "Swift Vex", "Broken Scout", "Grim Warg",
    "Fierce Tundra", "Silent Drift", "Wild Iron", "Sly Umber", "Swift Vole",
    "Sly Snag", "Sly Brutus", "Grim Elk", "Grim Dune", "Broken Coal", "Broken Sable",
    "Fierce Ivy", "Grim Jasper", "Bold Mica", "Silent Gnaw", "Fierce Fen",
    "Silent Rook", "Fierce Ember", "Old Ranger", "Wild Needle", "Swift Frost",
    "Sly Slate", "Grim Larch",
]
RANDOM_DEMON_NAMES = [
    "Malphas", "Vexar", "Grimtooth", "Ashmaw", "Korvyx", "Baelor", "Nethys", "Skarn",
    "Vrogath", "Zaleth", "Drovax", "Icthar", "Malrus", "Nagrath", "Orvex", "Pallith",
    "Quorax", "Rethis", "Saurith", "Thrax", "Ulvath", "Voranth", "Wraxis", "Xerath",
    "Ygrath", "Zorvek", "Azrath", "Bhalzor", "Caldrith", "Dethros", "Eryndor",
    "Fenrix", "Grazkul", "Helgrim", "Ithrax", "Jorvath", "Kelgroth", "Luthark",
    "Morvane", "Nyxroth", "Obryx", "Pyrrath", "Quellith", "Rakthos", "Skorven",
    "Tharzul", "Uxrath", "Velkor", "Wrenthos", "Xanvor", "Abraxis", "Charnax",
    "Direth", "Ekron", "Fulgath", "Gorthis", "Hexmar", "Ishvane", "Jezrath", "Kraxul",
    "Lorthak", "Mordriss", "Noxarath", "Ophyrn", "Pravok", "Quixnar", "Rhazgul",
    "Slythar", "Tovrael", "Uzrik",
]


def _next_type_name(wb: dict, type_key: str) -> str:
    """Default name for a newly hired soldier left blank on the hire form.

    Constructs, the mindless undead, the Illusionary Soldier and the Starfire
    Elemental have no identity of their own to name — they go back to the old "Type N"
    numbering (_numbered_type_name() below). An animal or demon type draws
    from its own pool. The vampire soldier is Undead but keeps its own mind
    (unlike a raised zombie/skeleton), so it's excluded from
    UNDEAD_SOLDIER_TYPE_KEYS and draws a real name from the wizard pool
    instead. Everyone else (ordinary soldiers, Legendary Soldiers who aren't
    also an animal — e.g. Dire Hound — companions, thralls, revenants) draws
    from RANDOM_SOLDIER_NAMES_MALE, not repeating one already on the roster
    unless every name in the pool is taken."""
    if (
        type_key in ("illusionary_soldier", "starfire_elemental")
        or type_key in CONSTRUCT_SOLDIER_TYPE_KEYS
        or type_key in UNDEAD_SOLDIER_TYPE_KEYS
    ):
        return _numbered_type_name(wb, type_key)
    if type_key == "vampire":
        # No gender field on a soldier hire to read (unlike the wizard/
        # apprentice/captain forms). Male only for now, same as
        # RANDOM_SOLDIER_NAMES_MALE — until a gender picker exists here too,
        # every soldier hired blank is male by default.
        return random.choice(RANDOM_WIZARD_NAMES_MALE)
    if type_key in ANIMAL_SOLDIER_TYPE_KEYS:
        return random.choice(RANDOM_ANIMAL_NAMES)
    if type_key in DEMON_SOLDIER_TYPE_KEYS:
        return random.choice(RANDOM_DEMON_NAMES)
    taken = {s.get("name") for s in wb.get("soldiers") or []}
    free = [n for n in RANDOM_SOLDIER_NAMES_MALE if n not in taken]
    return random.choice(free or RANDOM_SOLDIER_NAMES_MALE)


def _numbered_type_name(wb: dict, type_key: str) -> str:
    """Pre-random-name-pool default: 'Skeleton 1', 'Skeleton 2', ... — kept
    for the types a personal name doesn't suit (see _next_type_name())."""
    info = get_soldier(type_key, wb) or {}
    type_name = info.get("name", type_key)
    existing = [s for s in wb.get("soldiers") or [] if s.get("type_key") == type_key]
    return f"{type_name} {len(existing) + 1}"


def _random_captain_name(gender: str) -> str:
    """Default name for a captain hired with the name field left blank."""
    pool = RANDOM_CAPTAIN_NAMES_FEMALE if gender == "female" else RANDOM_CAPTAIN_NAMES_MALE
    return random.choice(pool)


def _new_soldier_leveling_fields(info: dict) -> dict:
    """Levelable-stat snapshot + XP/level bookkeeping for a newly hired soldier.

    Fight/Shoot/Will/Health are copied onto the soldier dict itself so they can
    diverge from the catalog via Soldier Leveling; enrich_soldier()'s
    {**catalog, **soldier} merge lets these override the catalog once present.
    Move/Armour/cost/name/etc. are never stored per-soldier — always catalog.
    """
    return {
        "fight": info.get("fight"),
        "shoot": info.get("shoot"),
        "will": info.get("will"),
        "health": info.get("health"),
        "xp": 0,
        "level": 0,
        "levelup_counts": {s: 0 for s in LEVELUP_STATS},
        "level_history": [],
    }


def _build_soldier_record(
    wb: dict,
    type_key: str,
    info: dict,
    name: str = "",
    order: str = "",
    illusion_info: dict | None = None,
    illusion_source: str = "",
) -> tuple[dict, str, str]:
    """Build a soldier dict from a validated (type_key, info) pair.

    Shared by add_soldier() and the Random Recruit roller (Ragged Warbands) —
    both need every field enrich_soldier() and the templates expect, not a
    hand-picked subset. Callers are responsible for everything that happens
    *around* this: cost/cap checks, charging gold, appending to the roster,
    and the history entry. Returns (soldier, order_suffix, illusion_suffix)
    where the suffixes are just for the caller's own history/flash text.
    """
    leveling_fields = _new_soldier_leveling_fields(info)
    order_suffix = ""
    if order:
        order_info = KNIGHTLY_ORDER_BY_ID[order]
        stat = order_info["stat"]
        leveling_fields[stat] = leveling_fields[stat] + order_info["delta"]
        order_suffix = f", {order_info['name']}"

    soldier = {
        "id": uuid.uuid4().hex[:10],
        "type_key": type_key,
        "name": (name or _next_type_name(wb, type_key)).strip(),
        "status": "active",
        "item_slots": empty_slots(expansions.soldier_item_slots(wb, type_key)),
        "mutations": [],
        "modifications": [],
        "permanent_injuries": [],
        "notes": "",
        "portrait": None,
        "knightly_order": order or None,
        **leveling_fields,
    }
    illusion_suffix = ""
    if illusion_info:
        soldier["fight"] = illusion_info.get("fight")
        soldier["shoot"] = illusion_info.get("shoot")
        soldier["will"] = illusion_info.get("will")
        soldier["health"] = 1
        soldier["move"] = illusion_info.get("move")
        soldier["armour"] = illusion_info.get("armour")
        soldier["illusion_source"] = illusion_source
        illusion_suffix = f", as a {illusion_info['name']}"
    return soldier, order_suffix, illusion_suffix


def hire_cost_preview(wb: dict, info: dict, type_key: str) -> int:
    """What add_soldier() would actually charge for `type_key` right now,
    given any "next hire is ..." declaration pending (Giant-Blooded, Thrall —
    see set_giant_blooded_pending()/set_thrall_pending()). Factored out of
    add_soldier()'s own cost calculation so the hire catalog's displayed cost
    and afford/can-hire check (app.py) never drift from what a hire actually
    costs — before this existed, the catalog showed (and gated hiring on) the
    ordinary price even with Thrall pending, so an otherwise-unaffordable
    soldier looked and acted unhireable despite Thralldom making it free.

    Mirrors add_soldier()'s eligibility checks only far enough to know
    whether the surcharge/override applies — an actual ineligible-type hire
    attempt still gets its own rejection message from add_soldier() itself."""
    cost = expansions.soldier_cost(wb, info, type_key)
    if bool(wb.get("giant_blooded_pending")) and not _giant_blooded_homerule_gate(wb):
        if info.get("source") == CUSTOM_SOLDIER_SOURCE or type_key in giant_blooded_eligible_type_keys():
            cost += GIANT_BLOODED_COST
    if bool(wb.get("thrall_pending")) and not _thrall_gate(wb):
        cost = 0
    return cost


def add_soldier(
    wb: dict,
    type_key: str,
    name: str = "",
    order: str = "",
    illusion_source: str = "",
    off_roster: bool = False,
) -> tuple[bool, str]:
    """off_roster=True hires without a gold cost or a roster/specialist cap
    check — Spellcaster Issue 3's hired muscle, which is paid for in Underworld
    Markers and "does not count against the warband's usual size limit". Only
    hire_underworld_muscle() passes it; every ordinary hire still pays and
    still counts."""
    custom = type_key.startswith(CUSTOM_SOLDIER_PREFIX)
    info = _read_custom_soldiers().get(type_key) if custom else get_soldier(type_key)
    if not info:
        return False, "Unknown soldier type."
    # The "disable app mechanics" homerule escape hatch (default_homerules()):
    # skips every check below that gates which soldier *types* are eligible
    # (source book, wizard state, vault items, known spells) — for an app
    # oversight wrongly blocking a legal hire, or a house rule this app
    # doesn't model. Roster/specialist/legendary caps and gold cost, further
    # down, are never skipped.
    disable_mechanics = bool((wb.get("homerules") or {}).get("disable_app_mechanics_enabled"))
    if info.get("retired"):
        return False, f"{info['name']} is no longer in your custom soldiers."
    src = info.get("source", "Core Rules")
    if not disable_mechanics and src not in enabled_sources(wb) | {CUSTOM_SOLDIER_SOURCE}:
        return False, (
            f"{info['name']} is from {src}; enable that source under Additional Rules and Homerules first."
        )
    if not disable_mechanics and not soldier_from_book_enabled(wb, src, type_key):
        # Name the rule that actually blocked it. Since the blanket "allow its
        # soldiers" toggle was retired, the only two that can are the ones
        # introducing these troop classes.
        rule = (
            "Allow Legendary Soldiers"
            if type_key in LEGENDARY_SOLDIER_TYPE_KEYS
            else "Firearms Rules"
        )
        return False, (
            f"{info['name']} needs \"{rule}\" switched on under Additional Rules and Homerules."
        )
    illusion_source = (illusion_source or "").strip()
    illusion_info = None
    if type_key == "illusionary_soldier":
        choices = {c["id"] for c in illusion_source_choices()}
        if illusion_source not in choices:
            return False, "Pick which core soldier type the Illusionary Soldier copies."
        illusion_info = get_soldier(illusion_source)
    order = (order or "").strip()
    if order:
        hr = wb.get("homerules") or {}
        if type_key not in KNIGHTLY_ORDER_ELIGIBLE:
            return False, "Knightly Orders can only be chosen for a Knight or Templar."
        if "Spellcaster Magazine" not in enabled_sources(wb) or not hr.get("knightly_orders_enabled"):
            return False, "Knightly Orders need Spellcaster Magazine and its own toggle switched on under Additional Rules and Homerules."
        if order not in KNIGHTLY_ORDER_IDS:
            return False, "Unknown Knightly Order."
    if not disable_mechanics:
        # Mirrors the same relaxation the "Hired by special condition" panel's
        # display already applies under Ragged Warbands (app.py) — without it,
        # a vault-item-gated soldier the hire catalog shows as enabled (because
        # a Random Recruit roll could legitimately produce it regardless of
        # ownership) would still get rejected here on an actual hire click.
        blocked = expansions.soldier_state_block(
            wb, type_key, ignore_vault_item=not _ragged_warbands_gate(wb)
        )
        if blocked:
            return False, blocked
    req_spell = info.get("requires_spell")
    # Temporary members (Raise Zombie, Summon Demon) are bookkeeping for what's
    # already happened at the table — the player cast the spell for real, dice
    # and all, so the app doesn't re-gate the add on the wizard's known-spell
    # list the way it does for the permanent summons below.
    if req_spell and not info.get("temporary") and not disable_mechanics:
        if req_spell not in known_spell_names(wb):
            return False, f"{info['name']} can only be summoned with the {req_spell} spell."
        if req_spell == "Animal Companion" and has_animal_companion(wb):
            limit = animal_companion_limit(wb)
            if limit == 1:
                return False, (
                    "You may only have one Animal Companion at a time — hire an "
                    "apprentice to field a second (one per spellcaster)."
                )
            return False, f"You may only have {limit} Animal Companions at a time (one per spellcaster)."
    if info.get("temporary"):
        temp_count = sum(
            1 for s in active_soldiers(wb)
            if SOLDIERS.get(s.get("type_key", ""), {}).get("temporary")
        )
        if temp_count >= TEMPORARY_MEMBER_LIMIT:
            return False, f"You may only have {TEMPORARY_MEMBER_LIMIT} temporary members (raised zombies/summoned demons combined) on the table at once."
    if not info.get("temporary") and not off_roster:
        cap = expansions.max_soldiers(wb)
        if expansions.kennel_bonus_available(wb, type_key):
            cap += 1
        if soldier_count(wb) >= cap:
            return False, f"Soldier limit reached ({cap})."
        spec_cap = expansions.max_specialists(wb)
        if info["category"] == "specialist" and specialist_count(wb) >= spec_cap:
            return False, f"Specialist limit reached ({spec_cap})."
        if type_key in LEGENDARY_SOLDIER_TYPE_KEYS:
            if any(s.get("type_key") == type_key for s in active_soldiers(wb)):
                return False, f"Only one {info['name']} may be on the roster at a time."
            leg_cap = expansions.max_legendary_soldiers(wb)
            if legendary_soldier_count(wb) >= leg_cap:
                return False, (
                    f"Legendary Soldier limit reached ({leg_cap} at wizard level "
                    f"{expansions.wizard_level(wb)}) — level up to hire more."
                )
    # A "next hire is ..." declaration (Giant-Blooded, Thrall) that's still
    # set but whose homerule/gate no longer passes (the group switched it off
    # after arming it, or — for Thrall — the wizard is no longer a Vampire
    # who knows Thralldom) is discarded here rather than left pending: any
    # hire made while the gate is down clears it, so it can't silently
    # reactivate on a later, unrelated hire once the gate passes again.
    if wb.get("giant_blooded_pending") and _giant_blooded_homerule_gate(wb):
        wb["giant_blooded_pending"] = False
    if wb.get("thrall_pending") and _thrall_gate(wb):
        wb["thrall_pending"] = False
    giant_blooded_now = bool(wb.get("giant_blooded_pending")) and not _giant_blooded_homerule_gate(wb)
    if giant_blooded_now and not custom and type_key not in giant_blooded_eligible_type_keys():
        return False, (
            f"{info['name']} can't be Giant-Blooded (only ordinary human soldiers are "
            "eligible) — turn off the \"next hire is Giant-Blooded\" toggle first, or "
            "hire an eligible type."
        )
    thrall_now = bool(wb.get("thrall_pending")) and not _thrall_gate(wb)
    cost = 0 if off_roster else hire_cost_preview(wb, info, type_key)
    if wb.get("gold", 0) < cost:
        return False, f"Not enough gold (need {cost} gc, have {wb.get('gold', 0)} gc)."

    if custom:
        wb.setdefault("custom_soldier_types", {})[type_key] = info
    soldier, order_suffix, illusion_suffix = _build_soldier_record(
        wb, type_key, info, name, order, illusion_info, illusion_source
    )
    giant_blooded_suffix = ""
    if giant_blooded_now:
        backup = {}
        parts = []
        for stat, delta in GIANT_BLOODED_STAT_DELTA.items():
            before = int(soldier.get(stat, info.get(stat, 0)))
            after = before + delta
            backup[stat] = before
            soldier[stat] = after
            parts.append(f"{stat.capitalize()} {before} -> {after}")
        soldier["giant_blooded"] = True
        soldier["giant_blooded_backup"] = backup
        wb["giant_blooded_pending"] = False
        giant_blooded_suffix = f", Giant-Blooded ({', '.join(parts)})"
    thrall_suffix = ""
    if thrall_now:
        before = int(soldier.get("will", info.get("will", 0)))
        after = before - 1
        soldier["will"] = after
        soldier["thrall"] = True
        soldier["thrall_backup"] = {"will": before}
        wb["thrall_pending"] = False
        thrall_suffix = f", Thrall (Will {before} -> {after})"
    wb["gold"] = int(wb.get("gold", 0)) - cost
    wb.setdefault("soldiers", []).append(soldier)
    hire_text = (
        f"Hired {soldier['name']} ({info['name']}{order_suffix}{illusion_suffix}"
        f"{giant_blooded_suffix}{thrall_suffix}) for {cost} gc."
    )
    wb.setdefault("history", []).append({"when": _now(), "text": hire_text})
    return True, f"Hired {soldier['name']} ({info['name']}) for {cost} gc. Treasury: {wb['gold']} gc."


def remove_soldier(wb: dict, soldier_id: str, refund: bool = False) -> tuple[bool, str]:
    soldiers = wb.get("soldiers") or []
    for i, s in enumerate(soldiers):
        if s.get("id") == soldier_id:
            type_key = s.get("type_key", "")
            info = get_soldier(type_key, wb) or {}
            # No Carrier Pigeons discount here (see enrich_soldier): a refund
            # should reflect what this soldier is actually worth, not be cut
            # by a discount that only applies to new hires.
            cost = expansions.soldier_cost(wb, info, type_key, include_discount=False)
            if s.get("giant_blooded"):
                cost += GIANT_BLOODED_COST
            if s.get("thrall"):
                cost = 0  # hired free — nothing to refund
            name = s.get("name", "Soldier")
            if refund and cost:
                wb["gold"] = int(wb.get("gold", 0)) + cost
                text = f"Dismissed {name} and refunded {cost} gc."
            else:
                text = f"Removed {name} from the roster."
            horse = wb.get("horse") or {}
            rider = horse.get("rider")
            if rider and rider.get("kind") == "soldier" and rider.get("soldier_id") == soldier_id:
                horse["rider"] = None
            soldiers.pop(i)
            wb["soldiers"] = soldiers
            wb.setdefault("history", []).append({"when": _now(), "text": text})
            return True, text
    return False, "Soldier not found."


def dismiss_all_temporary_members(wb: dict) -> tuple[bool, str]:
    """Remove every Raise Zombie / Summon Demon member at once — the "the game
    ended, clear the table" button, rather than removing them one at a time."""
    soldiers = wb.get("soldiers") or []
    temp = [s for s in soldiers if SOLDIERS.get(s.get("type_key", ""), {}).get("temporary")]
    if not temp:
        return False, "No temporary members to dismiss."
    wb["soldiers"] = [s for s in soldiers if not SOLDIERS.get(s.get("type_key", ""), {}).get("temporary")]
    names = ", ".join(s.get("name", "?") for s in temp)
    text = f"Dismissed {len(temp)} temporary member(s): {names}."
    wb.setdefault("history", []).append({"when": _now(), "text": text})
    return True, text


STATUS_CHOICES = ("active", "injured", "dead", "hungry", "very_hungry")


def _status_target(wb: dict, kind: str, soldier_id: str | None = None):
    """Resolves 'wizard' | 'apprentice' | 'captain' | 'soldier' (+ soldier_id)
    to (entity, label) for set_member_status(), or (None, error_message) if
    the target doesn't exist. Mirrors _mutation_target()'s kind dispatch."""
    if kind == "wizard":
        wiz = wb.setdefault("wizard", {})
        return wiz, (wiz.get("name") or "Your wizard")
    if kind == "apprentice":
        ap = wb.get("apprentice")
        if not ap:
            return None, "No apprentice hired."
        return ap, (ap.get("name") or "Your apprentice")
    if kind == "captain":
        cap = wb.get("captain")
        if not cap:
            return None, "No captain hired."
        return cap, (cap.get("name") or "Your captain")
    if kind == "soldier":
        for s in wb.get("soldiers") or []:
            if s.get("id") == soldier_id:
                return s, s.get("name", "Soldier")
        return None, "Soldier not found."
    raise ValueError(f"Unknown status target kind: {kind!r}")


def set_member_status(wb: dict, kind: str, status: str, soldier_id: str | None = None) -> tuple[bool, str]:
    if status not in STATUS_CHOICES:
        return False, "Invalid status."
    entity, label = _status_target(wb, kind, soldier_id)
    if entity is None:
        return False, label  # label holds the not-found message in this branch
    entity["status"] = status
    text = f"{label} marked {status.replace('_', ' ')}."
    add_history(wb, text)
    return True, text


def set_soldier_status(wb: dict, soldier_id: str, status: str) -> tuple[bool, str]:
    return set_member_status(wb, "soldier", status, soldier_id)


def raise_revenant(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """Reanimate a soldier with the Revenant spell (Thaw of the Lich Lord).

    The soldier keeps their own stats — which is why this is an action on an
    existing roster entry rather than a soldier type you hire. Only Will
    changes, dropping to +0. There is no limit on how many revenants a
    warband may field, and a revenant that dies again can be raised once more.

    Doesn't require the soldier to be flagged "dead" first — that status is
    purely optional bookkeeping, and most players just remove a dead soldier
    from the roster instead of flagging it, so gating on it would make the
    spell nearly impossible to use in practice.
    """
    if expansions.REVENANT_SPELL not in known_spell_names(wb):
        return False, "Your wizard doesn't know the Revenant spell."
    for s in wb.get("soldiers") or []:
        if s.get("id") != soldier_id:
            continue
        if s.get("revenant"):
            return False, "Already a revenant."
        cap = expansions.max_soldiers(wb)
        if soldier_count(wb) >= cap:
            return False, f"Soldier limit reached ({cap}); the revenant has nowhere to stand."
        cat = get_soldier(s.get("type_key", ""), wb) or {}
        # Remembered so remove_revenant() can restore it exactly, rather than
        # falling back to the type's catalog Will (which would silently lose
        # any Soldier Leveling bonus this soldier had before being raised).
        s["_pre_revenant_will"] = s.get("will", cat.get("will", 0))
        s["status"] = "active"
        s["revenant"] = True
        s["will"] = expansions.REVENANT_WILL
        text = f"{s.get('name', 'Soldier')} was raised as a revenant (Will +0)."
        add_history(wb, text)
        return True, text
    return False, "Soldier not found."


def remove_revenant(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """Undoes raise_revenant(): clears the revenant tag and restores whatever
    Will value the soldier had immediately beforehand. Leaves the soldier's
    status and everything else untouched."""
    for s in wb.get("soldiers") or []:
        if s.get("id") != soldier_id:
            continue
        if not s.get("revenant"):
            return False, "Not a revenant."
        cat = get_soldier(s.get("type_key", ""), wb) or {}
        s["will"] = s.pop("_pre_revenant_will", cat.get("will", 0))
        s["revenant"] = False
        text = f"{s.get('name', 'Soldier')} is no longer a revenant."
        add_history(wb, text)
        return True, text
    return False, "Soldier not found."


def _mutation_gate(wb: dict) -> str | None:
    if "Grave Mutations" not in enabled_sources(wb):
        return "Grave Mutations is switched off; enable it under Additional Rules and Homerules first."
    return None


def _pick_mutation(number: int | None) -> tuple[dict | None, str | None]:
    """number=None rolls a random 1-1000 result; otherwise resolves that
    specific table entry. Returns (row, None) or (None, error_message)."""
    table = grave_mutations_by_number()
    if number is None:
        number = random.randint(1, 1000)
    row = table.get(number)
    if not row:
        return None, f"Invalid mutation number ({number}). Must be 1-1000."
    return row, None


def _apply_mutation_stat_delta(get_stat, set_stat, delta: dict | None) -> tuple[str, dict]:
    """Applies a mutation's stat_delta in place; returns a human-readable
    summary suffix like " (Armour +2, Health 14 -> 7)" (or "" if there's no
    delta) alongside a {stat: pre-mutation value} backup. The backup is
    recorded on the mutation itself (see _record_mutation) so a later
    remove_*_mutation can restore the exact prior value directly, instead of
    trying to invert a "multiply"/"round" op (e.g. "Health halved"), which
    isn't reliably reversible from the after-value alone. Values are floored
    at 0; homerule stat caps don't apply here — a mutation is a direct table
    event, not a spent level-up."""
    if not delta:
        return "", {}
    parts = []
    backup = {}
    for stat, op in delta.items():
        before = int(get_stat(stat))
        backup[stat] = before
        if "add" in op:
            after = before + op["add"]
        elif "multiply" in op:
            raw = before * op["multiply"]
            if op.get("round") == "up":
                after = math.ceil(raw)
            elif op.get("round") == "down":
                after = math.floor(raw)
            else:
                after = round(raw)
        elif "min" in op:
            # "raised to N if lower" (e.g. Projectile Weapon's Shoot) — never
            # lowers an already-higher stat, unlike "set".
            after = max(before, op["min"])
        else:
            after = op["set"]
        after = max(0, int(after))
        set_stat(stat, after)
        if "add" in op:
            sign = "+" if op["add"] >= 0 else ""
            parts.append(f"{stat.capitalize()} {sign}{op['add']}")
        else:
            parts.append(f"{stat.capitalize()} {before} -> {after}")
    return " (" + ", ".join(parts) + ")", backup


def _record_mutation(target: dict, row: dict, stat_suffix: str, who: str, stat_backup: dict | None = None) -> str:
    target.setdefault("mutations", []).append({
        "number": row["number"],
        "name": row["name"],
        "text": row["text"],
        "short": row["short"],
        "when": _now(),
        "stat_backup": stat_backup or {},
    })
    return f"{who} gained a grave mutation: {row['number']}. {row['name']}{stat_suffix}."


def _remove_mutation(mutations: list, index: int, set_stat) -> tuple[bool, dict | None]:
    """Pops mutations[index] and restores any stats it backed up via
    set_stat(stat, value). Returns (True, removed_dict) on success."""
    if not (0 <= index < len(mutations)):
        return False, None
    m = mutations.pop(index)
    for stat, value in (m.get("stat_backup") or {}).items():
        set_stat(stat, value)
    return True, m


def _mutation_target(wb: dict, kind: str, soldier_id: str | None = None):
    """Resolves 'wizard' | 'apprentice' | 'captain' | 'soldier' (+ soldier_id)
    to (entity, get_stat, set_stat, label) for the mutation add/remove
    helpers below (B2), or (None, None, None, error_message) if the target
    doesn't exist. Soldiers keep their stats flat on the entity dict itself
    (falling back to the catalog for anything a mutation hasn't touched yet),
    while wizard/apprentice/captain nest theirs under a "stats" dict seeded
    from that role's base stat block — a real structural difference, so this
    returns accessor closures rather than a single dict path for all four."""
    if kind == "wizard":
        wiz = wb.setdefault("wizard", {})
        stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))
        return wiz, (lambda k: int(stats.get(k, 0))), (lambda k, v: stats.__setitem__(k, v)), (wiz.get("name") or "your wizard")
    if kind == "apprentice":
        ap = wb.get("apprentice")
        if not ap:
            return None, None, None, "No apprentice hired."
        stats = ap.setdefault("stats", deepcopy(APPRENTICE_BASE))
        return ap, (lambda k: int(stats.get(k, 0))), (lambda k, v: stats.__setitem__(k, v)), (ap.get("name") or "your apprentice")
    if kind == "captain":
        cap = wb.get("captain")
        if not cap:
            return None, None, None, "No captain hired."
        stats = cap.setdefault("stats", deepcopy(CAPTAIN_BASE))
        return cap, (lambda k: int(stats.get(k, 0))), (lambda k, v: stats.__setitem__(k, v)), (cap.get("name") or "your captain")
    if kind == "soldier":
        for s in wb.get("soldiers") or []:
            if s.get("id") == soldier_id:
                cat = get_soldier(s.get("type_key", ""), wb) or {}
                # Unlike wizard/apprentice/captain's stats dicts (always seeded
                # from a base stat block of real ints), a soldier's own stat
                # fields are never normalized on load/import — _as_int() here
                # matches the other three branches' implicit int-ness so a
                # malformed imported value (string/None) can't reach arithmetic
                # in a caller like mount_horse() and raise instead of failing
                # cleanly.
                return (
                    s,
                    (lambda k: _as_int(s.get(k, cat.get(k, 0)), 0)),
                    (lambda k, v: s.__setitem__(k, v)),
                    s.get("name", "Soldier"),
                )
        return None, None, None, "Soldier not found."
    raise ValueError(f"Unknown mutation target kind: {kind!r}")


def add_mutation(
    wb: dict, kind: str, number: int | None = None, soldier_id: str | None = None
) -> tuple[bool, str]:
    err = _mutation_gate(wb)
    if err:
        return False, err
    entity, get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label  # label holds the not-found message in this branch
    row, err = _pick_mutation(number)
    if err:
        return False, err
    stat_suffix, backup = _apply_mutation_stat_delta(get_stat, set_stat, row["stat_delta"])
    # Sentence-initial here ("Your wizard gained..."), unlike remove_mutation's
    # "Removed your wizard's..." — capitalize only the fallback label ("your
    # wizard" -> "Your wizard"); a real character name is already cased right.
    text = _record_mutation(entity, row, stat_suffix, label[:1].upper() + label[1:], backup)
    if kind == "apprentice" and backup:
        # sync_apprentice() re-derives ap["stats"] from the wizard on every save,
        # which would otherwise wipe this mutation's effect (G1). Record it as a
        # {stat: delta} offset from the pre-mutation value so sync_apprentice can
        # re-apply it after deriving the base stats, instead of trying to replay
        # a possibly-non-idempotent multiply/round op.
        entity["mutations"][-1]["stat_offsets"] = {
            stat: get_stat(stat) - before for stat, before in backup.items()
        }
    add_history(wb, text)
    return True, text


def remove_mutation(
    wb: dict, kind: str, index: int, soldier_id: str | None = None
) -> tuple[bool, str]:
    entity, _get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    ok, m = _remove_mutation(entity.get("mutations") or [], index, set_stat)
    if not ok:
        return False, "Mutation not found."
    text = f"Removed {label}'s mutation: {m.get('name', '?')}."
    add_history(wb, text)
    return True, text


def add_demonic_attribute(
    wb: dict, soldier_id: str, tier: str, name: str | None = None
) -> tuple[bool, str]:
    """Give a demon a Minor or Major Demonic Attribute (Forgotten Pacts): the
    named one, or a random pick from the tier when `name` is empty. Each may
    appear only once per demon, so a random roll skips ones it already has
    (a reroll on a duplicate, in effect)."""
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    if soldier is None:
        return False, "Soldier not found."
    if soldier.get("type_key") not in expansions.DEMON_SOLDIER_TYPE_KEYS:
        return False, f"{soldier.get('name', 'This figure')} isn't a demon."
    table = game_content.load_demonic_attributes().get(tier)
    if table is None:
        return False, "Pick Minor or Major."
    held = soldier.setdefault("demonic_attributes", [])
    have = {a.get("name") for a in held}
    if name:
        row = next((r for r in table if r["name"] == name), None)
        if row is None:
            return False, f"{name} isn't a {tier} demonic attribute."
        if name in have:
            return False, f"{soldier.get('name', 'This demon')} already has {name}."
    else:
        left = [r for r in table if r["name"] not in have]
        if not left:
            return False, f"{soldier.get('name', 'This demon')} already has every {tier} attribute."
        row = random.choice(left)
    held.append({"tier": tier, "name": row["name"], "text": row["text"]})
    text = f"{soldier.get('name', 'Demon')} gained the {tier} demonic attribute {row['name']}."
    add_history(wb, text)
    return True, text


def remove_demonic_attribute(wb: dict, soldier_id: str, index: int) -> tuple[bool, str]:
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    held = (soldier or {}).get("demonic_attributes") or []
    if not (0 <= index < len(held)):
        return False, "Demonic attribute not found."
    gone = held.pop(index)
    text = f"Removed {soldier.get('name', 'the demon')}'s demonic attribute: {gone.get('name', '?')}."
    add_history(wb, text)
    return True, text


def add_soldier_mutation(wb: dict, soldier_id: str, number: int | None = None) -> tuple[bool, str]:
    return add_mutation(wb, "soldier", number, soldier_id)


def remove_soldier_mutation(wb: dict, soldier_id: str, index: int) -> tuple[bool, str]:
    return remove_mutation(wb, "soldier", index, soldier_id)


def add_wizard_mutation(wb: dict, number: int | None = None) -> tuple[bool, str]:
    return add_mutation(wb, "wizard", number)


def remove_wizard_mutation(wb: dict, index: int) -> tuple[bool, str]:
    return remove_mutation(wb, "wizard", index)


def add_apprentice_mutation(wb: dict, number: int | None = None) -> tuple[bool, str]:
    return add_mutation(wb, "apprentice", number)


def remove_apprentice_mutation(wb: dict, index: int) -> tuple[bool, str]:
    return remove_mutation(wb, "apprentice", index)


def add_captain_mutation(wb: dict, number: int | None = None) -> tuple[bool, str]:
    return add_mutation(wb, "captain", number)


def remove_captain_mutation(wb: dict, index: int) -> tuple[bool, str]:
    return remove_mutation(wb, "captain", index)


# Floors for the mandatory -1 modification penalty. Fight/Shoot/Will are
# deliberately absent: Frostgrave prints those negative and the catalog already
# carries some (thug, war hound, construct hound all have negative Will), and
# every standard construct has Will 0 — flooring at 0 would have made "take the
# penalty on Will" a free pass out of a mandatory cost. Move/Armour/Health floor
# at 1, where 0 or less is meaningless; with one modification per construct
# that's a safety rail, not a value a real stat line reaches.
MODIFICATION_PENALTY_FLOORS = {"move": 1, "armour": 1, "health": 1}


def _construct_modification_gate(wb: dict, soldier: dict | None) -> str | None:
    if "Fireheart" not in enabled_sources(wb):
        return "Fireheart is switched off; enable it under Additional Rules and Homerules first."
    if soldier is None:
        return "Soldier not found."
    if soldier.get("type_key") not in STANDARD_CONSTRUCT_TYPE_KEYS:
        return "Only standard small/medium/large constructs can take a Construct Modification."
    return None


def add_construct_modification(
    wb: dict, soldier_id: str, name: str, stat: str | None = None
) -> tuple[bool, str]:
    """Applies one Fireheart Construct Modification to a standard small/medium/
    large construct. The rulebook caps a construct at exactly one modification,
    so a second attempt is rejected rather than silently replacing the first.

    A handful of entries (Armour Plating, Construct Oil, ...) have a clean,
    unconditional numeric effect — that stat_delta (construct_modification_meta.json)
    is applied automatically here, the same way a grave mutation's is. The rest
    are situational (e.g. "+1 Fight vs. constructs") and stay text-only, same as
    every other soldier trait in this app.

    Every modification but the handful marked "No modification penalty" also
    costs a permanent -1 to one stat of the player's choice. Both the auto
    effect and the penalty are backed up into one {stat: prior value} dict on
    the record itself (same idiom as grave mutations' stat_delta backup), so
    remove_construct_modification can restore the soldier exactly."""
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    err = _construct_modification_gate(wb, soldier)
    if err:
        return False, err
    if soldier.get("modifications"):
        return False, f"{soldier.get('name', 'This construct')} already has a modification; a construct may only take one."
    row = next((m for m in construct_modifications() if m["name"] == name), None)
    if row is None:
        return False, f"Unknown modification ({name!r})."
    if soldier.get("type_key") in row["disallow_types"]:
        return False, f"{row['name']} cannot be taken by this size of construct."

    cat = get_soldier(soldier.get("type_key", "")) or {}
    get_stat = lambda k: int(soldier.get(k, cat.get(k, 0)))  # noqa: E731
    set_stat = lambda k, v: soldier.__setitem__(k, v)  # noqa: E731

    # _apply_mutation_stat_delta's own suffix is dropped — for the handful of
    # entries with an auto stat_delta, the rulebook text (row["text"]) already
    # says the same thing ("+1 Armour."), so echoing it again would be redundant.
    _effect_suffix, backup = _apply_mutation_stat_delta(get_stat, set_stat, row["stat_delta"])

    penalty_suffix = ""
    if not row["no_penalty"]:
        if stat not in ("move", "fight", "armour", "will", "health"):
            # Undo the auto effect applied above before bailing out — this
            # function must be all-or-nothing from the caller's perspective.
            for s, v in backup.items():
                set_stat(s, v)
            return False, "Pick a stat to take the modification's -1 penalty."
        before = get_stat(stat)
        after = before - 1
        floor = MODIFICATION_PENALTY_FLOORS.get(stat)
        if floor is not None:
            after = max(floor, after)
        backup.setdefault(stat, before)
        set_stat(stat, after)
        penalty_suffix = f" ({stat.capitalize()} -1: {before} -> {after})"

    # Projectile Weapon: "small/medium constructs become specialist soldiers".
    # Large is already a specialist in the catalog, so only note/flag it when
    # this modification actually changes that construct's status — the flag
    # is read by count_specialists()/enrich_soldier() (see _soldier_is_specialist),
    # not enforced against the specialist cap here; a warband can end up over
    # cap and it's left to the player to resolve (see warband_limits/PDF banner).
    specialist_suffix = ""
    if row["forces_specialist"] and cat.get("category") != "specialist":
        soldier["forced_specialist"] = True
        specialist_suffix = " Now counts as a specialist soldier."

    short = f"{row['text']}{penalty_suffix}{specialist_suffix}"
    soldier.setdefault("modifications", []).append({
        "name": row["name"],
        "text": row["text"],
        "short": short,
        "when": _now(),
        "stat_backup": backup,
    })
    text = f"{soldier.get('name', 'Construct')} gained a Construct Modification: {row['name']}{penalty_suffix}{specialist_suffix}"
    add_history(wb, text)
    return True, text


def remove_construct_modification(wb: dict, soldier_id: str, index: int) -> tuple[bool, str]:
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    if soldier is None:
        return False, "Soldier not found."
    mods = soldier.get("modifications") or []
    if not (0 <= index < len(mods)):
        return False, "Modification not found."
    m = mods.pop(index)
    for stat, value in (m.get("stat_backup") or {}).items():
        soldier[stat] = value
    soldier.pop("forced_specialist", None)
    text = f"Removed {soldier.get('name', 'Construct')}'s Construct Modification: {m.get('name', '?')}."
    add_history(wb, text)
    return True, text


def _giant_blooded_homerule_gate(wb: dict) -> str | None:
    hr = wb.get("homerules") or {}
    if "Blood Legacy" not in enabled_sources(wb) or not hr.get("giant_blooded_enabled"):
        return (
            "Giant-Blooded needs Blood Legacy and its own homerule switched on "
            "under Additional Rules and Homerules first."
        )
    return None


def set_giant_blooded_pending(wb: dict, pending: bool) -> tuple[bool, str]:
    """Blood Legacy's Giant-Blooded modification (Chapter Three) is "declared
    at hire" per the book, not applied to an existing soldier after the fact.
    This toggle marks that the *next* eligible soldier hired should be
    Giant-Blooded; add_soldier() consumes and clears it automatically. Only
    one Giant-Blooded soldier per warband, so the toggle refuses to arm while
    one is already on the roster."""
    err = _giant_blooded_homerule_gate(wb)
    if err:
        return False, err
    if pending:
        existing = next((s for s in wb.get("soldiers") or [] if s.get("giant_blooded")), None)
        if existing:
            return False, f"{existing.get('name', 'A soldier')} is already Giant-Blooded; only one per warband."
        wb["giant_blooded_pending"] = True
        return True, "The next eligible soldier hired will be Giant-Blooded."
    wb["giant_blooded_pending"] = False
    return True, "Cancelled — the next hire will be an ordinary soldier."


def remove_soldier_giant_blooded(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """Reverses a soldier's Giant-Blooded stat changes exactly, via the backup
    dict recorded when it was applied at hire — same idiom as
    add_construct_modification's stat_backup. The 50gc fee isn't refunded
    (declared/paid once, same as the apprentice-hiring fee unless a refund is
    explicitly asked for)."""
    err = _giant_blooded_homerule_gate(wb)
    if err:
        return False, err
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    if soldier is None:
        return False, "Soldier not found."
    if not soldier.get("giant_blooded"):
        return False, "That soldier isn't Giant-Blooded."
    backup = soldier.pop("giant_blooded_backup", {}) or {}
    for stat, value in backup.items():
        soldier[stat] = value
    soldier["giant_blooded"] = False
    text = f"{soldier.get('name', 'Soldier')} is no longer Giant-Blooded."
    add_history(wb, text)
    return True, text


def _thrall_gate(wb: dict) -> str | None:
    if not expansions.is_vampire(wb):
        return "Thralldom needs a Vampire wizard."
    if "Thralldom" not in known_spell_names(wb):
        return "Your Vampire doesn't know the Thralldom spell."
    return None


def set_thrall_pending(wb: dict, pending: bool) -> tuple[bool, str]:
    """Blood Legacy's Thralldom (an Out of Game (A) spell, cast between
    scenarios): rather than simulate the Casting Roll, this assumes it was
    already made successfully at the table and offers the book's effect as a
    toggle on the *next* hire, the same "declared at hire" idiom as
    set_giant_blooded_pending — add_soldier() consumes and clears it. Unlike
    Giant-Blooded, any soldier type is eligible and there's no per-warband
    limit (Thralldom may be cast again)."""
    err = _thrall_gate(wb)
    if err:
        return False, err
    wb["thrall_pending"] = bool(pending)
    if pending:
        return True, "The next soldier hired will be free and enslaved (-1 Will)."
    return True, "Cancelled — the next hire will be an ordinary paid soldier."


def remove_soldier_thrall(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """Undo a misclick, same idiom as remove_soldier_giant_blooded — reverses
    the -1 Will penalty via the recorded backup. The book offers no in-fiction
    way to free a thrall; this is purely a correction tool."""
    err = _thrall_gate(wb)
    if err:
        return False, err
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    if soldier is None:
        return False, "Soldier not found."
    if not soldier.get("thrall"):
        return False, "That soldier isn't a Thrall."
    backup = soldier.pop("thrall_backup", {}) or {}
    for stat, value in backup.items():
        soldier[stat] = value
    soldier["thrall"] = False
    text = f"{soldier.get('name', 'Soldier')} is no longer a Thrall."
    add_history(wb, text)
    return True, text


# --- Alchemical Workshop (Spellcaster Magazine, Issue 7 p.13) --------------
#
# "Once after each game, if the wizard has 2 potions, he may attempt to mix
# them. Both potions are consumed in this process. The wizard should roll 2
# dice. If both dice roll odd numbers, the mixture is useless. If both numbers
# are even, then the wizard should take the lower of the two numbers and
# compare it to the Greater Potion Table. If the results of both die rolls are
# the same, but less than '20', then the two potions have an explosive
# reaction. The Alchemical workshop is destroyed, and the wizard starts the
# next game at -2 Health. If one die rolls even and the other odd, the potions
# refuse to mix and there is no result. Both potions are recovered."
#
# The clauses overlap and the book doesn't order them: 4 and 4 is both "both
# even" and "the same". Read in print order the explosion could never fire
# (every double is either two odds or two evens), which can't be the intent —
# so doubles are tested first, with the book's own "but less than 20" carve-out
# making a double 20 the jackpot rather than a disaster. The -2 Health is
# recorded in the history rather than applied: it lasts for one game, and the
# app tracks no games.
ALCHEMICAL_WORKSHOP_KEY = "alchemical_workshop"
ALCHEMICAL_WORKSHOP_BOOK = "Spellcaster Magazine"


def _alchemical_workshop_gate(wb: dict) -> str | None:
    if ALCHEMICAL_WORKSHOP_BOOK not in enabled_sources(wb):
        return f"The Alchemical Workshop comes from {ALCHEMICAL_WORKSHOP_BOOK}; switch that book on first."
    if ALCHEMICAL_WORKSHOP_KEY not in ((wb.get("base") or {}).get("resources") or []):
        return "Your base has no Alchemical Workshop."
    return None


# First words that mark a vault entry as a potion when the name isn't one the
# app knows. data/potions.json only carries the Core Rules potions, so a
# supplement one found at the table ("Potion of Persistence", Perilous Dark)
# would otherwise be unmixable. This is a *display* filter, not a rules gate —
# a false positive only offers a bad choice the player won't make, whereas a
# false negative hides a potion they legitimately hold.
POTION_NAME_PREFIXES = ("potion", "elixir", "philtre", "cordial", "draught", "bottle")


def is_vault_potion(item: dict) -> bool:
    """Whether a vault entry looks like a potion, for the mixing dropdowns."""
    known = {n.lower() for n in game_content.load_potion_choices()}
    key = item.get("catalog_key")
    if isinstance(key, str) and key.lower() in known:
        return True
    name = (item.get("name") or "").strip()
    # The loot picker tags composed names with their book ("Potion of Healing
    # (Core Rules)"), so compare the bare name too.
    bare = name.split(" (")[0].strip().lower()
    if bare in known or name.lower() in known:
        return True
    return bare.split(" ")[0] in POTION_NAME_PREFIXES if bare else False


def vault_potions(wb: dict) -> list[dict]:
    return [it for it in (wb.get("vault_items") or []) if is_vault_potion(it)]


def _greater_potion_for_die(die: int) -> str | None:
    for row in game_content.load_common_items():
        if row.get("tier") == "greater" and row["die_low"] <= die <= row["die_high"]:
            return row["name"]
    return None


def mix_potions(
    wb: dict,
    item_a: str,
    item_b: str,
    die_a: int | None = None,
    die_b: int | None = None,
) -> tuple[bool, str]:
    """Mix two vault potions in the Alchemical Workshop. Dice are optional —
    pass what you rolled at the table, or leave them out and the app rolls."""
    err = _alchemical_workshop_gate(wb)
    if err:
        return False, err
    if not item_a or not item_b or item_a == item_b:
        return False, "Pick two different potions from the vault."
    items = wb.get("vault_items") or []
    picked = []
    for item_id in (item_a, item_b):
        found = next((i for i in items if i.get("id") == item_id), None)
        if found is None:
            return False, "Potion not found in the vault."
        picked.append(found)
    for label, value in (("first", die_a), ("second", die_b)):
        if value is not None and not (1 <= int(value) <= 20):
            return False, f"The {label} die must be between 1 and 20."
    a = int(die_a) if die_a is not None else random.randint(1, 20)
    b = int(die_b) if die_b is not None else random.randint(1, 20)
    names = f"{picked[0]['name']} + {picked[1]['name']}"
    rolled = f"rolled {a} and {b}"

    if a == b and a < 20:
        for item in picked:
            items.remove(item)
        resources = wb.setdefault("base", empty_base()).setdefault("resources", [])
        if ALCHEMICAL_WORKSHOP_KEY in resources:
            resources.remove(ALCHEMICAL_WORKSHOP_KEY)
        text = (
            f"Alchemical Workshop: {names} reacted explosively ({rolled}). The workshop is "
            "destroyed, and the wizard starts the next game at -2 Health."
        )
    elif a % 2 == 0 and b % 2 == 0:
        for item in picked:
            items.remove(item)
        result = _greater_potion_for_die(min(a, b))
        if result is None:
            return False, "No Greater Potion for that roll."
        add_vault_item(wb, result, source="alchemical_workshop")
        wb["vault_items"][-1]["catalog_key"] = result
        text = f"Alchemical Workshop: {names} produced {result} ({rolled}, lower die {min(a, b)})."
    elif a % 2 == 1 and b % 2 == 1:
        for item in picked:
            items.remove(item)
        text = f"Alchemical Workshop: {names} made a useless mixture ({rolled}). Both potions lost."
    else:
        text = f"Alchemical Workshop: {names} refused to mix ({rolled}). Both potions recovered."
    add_history(wb, text)
    return True, text


# --- Out of Game item creation (Core Rules p.81) ---------------------------
#
# Write Scroll (Sigilist, CN 12, Out of Game A) and Brew Potion (Witch, CN 12,
# Out of Game B) are the two Out of Game spells that produce a vault item, so
# they are the two the app can bookkeep. Everything else Out of Game stays
# table play. The roll is offered, never required — a player who rolled at the
# table passes their own die, or skips this entirely and adds the item by hand.
WRITE_SCROLL_SPELL = "Write Scroll"
BREW_POTION_SPELL = "Brew Potion"
# "The wizard should then roll to cast Brew Potion with a -4 to the Casting
# Roll" — Greater Potions only, and a wizard only (not the apprentice).
BREW_GREATER_PENALTY = 4
APPRENTICE_CAST_PENALTY = 2


def _caster_dict(wb: dict, caster: str) -> dict | None:
    return wb.get("wizard") if caster == "wizard" else wb.get("apprentice")


def _known_spell(figure: dict, name: str) -> dict | None:
    for sp in figure.get("spells") or []:
        if (sp.get("name") or "").strip().lower() == name.lower():
            return sp
    return None


def _caster_spell(wb: dict, caster: str, name: str) -> dict | None:
    """The spell as `caster` casts it. The apprentice has no spell list of her
    own: she casts what the wizard knows at -2 to the roll (p.27), which is
    +2 on the Casting Number."""
    figure = _caster_dict(wb, caster)
    if not figure:
        return None
    if caster == "apprentice":
        sp = _known_spell(wb.get("wizard") or {}, name)
        return {**sp, "cn": int(sp.get("cn", 12)) + APPRENTICE_CAST_PENALTY} if sp else None
    return _known_spell(figure, name)


def out_of_game_cast_info(wb: dict, spell_name: str) -> dict:
    """What the UI needs to offer one Out of Game casting: who can cast it, its
    CN, and the base bonus that applies — shown whether or not the app rolls,
    since most players roll their own dice."""
    bonus, sources = expansions.base_casting_bonus(wb, spell_name)
    casters = []
    for kind in ("wizard", "apprentice"):
        figure = _caster_dict(wb, kind)
        if not figure:
            continue
        sp = _caster_spell(wb, kind, spell_name)
        if sp:
            casters.append({"kind": kind, "name": figure.get("name") or kind, "cn": int(sp.get("cn", 12))})
    return {"spell": spell_name, "bonus": bonus, "bonus_from": sources, "casters": casters}


def _resolve_out_of_game_roll(
    wb: dict, caster: str, spell_name: str, die: int | None, penalty: int = 0, outcome: str = ""
) -> tuple[bool, str, bool]:
    """(ok, message, succeeded). ok is False only for a bad request.

    `outcome` of "success" records a casting the player already made at the
    table, with no die and no arithmetic. There is no matching "fail": a failed
    out-of-game casting creates nothing, so there is nothing to record — except
    where the attempt costs money either way, and those callers charge it
    themselves before asking.
    """
    figure = _caster_dict(wb, caster)
    if not figure:
        return False, "No such caster in this warband.", False
    sp = _caster_spell(wb, caster, spell_name)
    if sp is None:
        return False, f"{figure.get('name') or caster} doesn't know {spell_name}.", False
    if outcome in ("success", "critical"):
        return True, "reported as successful", True
    if die is not None and not (1 <= int(die) <= 20):
        return False, "The casting roll must be between 1 and 20.", False
    bonus, sources = expansions.base_casting_bonus(wb, spell_name)
    roll = int(die) if die is not None else random.randint(1, 20)
    cn = int(sp.get("cn", 12))
    total = roll + bonus - penalty
    detail = f"rolled {roll}"
    if bonus:
        detail += f" +{bonus} ({', '.join(sources)})"
    if penalty:
        detail += f" −{penalty}"
    detail += f" = {total} vs CN {cn}"
    return True, detail, total >= cn


def cast_write_scroll(
    wb: dict, caster: str, spell: str, die: int | None = None, outcome: str = ""
) -> tuple[bool, str]:
    """Write Scroll (Core Rules p.135): creates one scroll of a spell the
    caster knows, or one they own the grimoire for.

    The dropdown offers exactly those two lists, but `spell` is not re-checked
    here: vault names are free text, so a grimoire the app failed to recognise
    would turn into a refusal the player cannot argue with. They remain the
    authority on what is in their vault."""
    spell = (spell or "").strip()
    if not spell:
        return False, "Pick the spell to write."
    # Rolled here rather than inside the resolver so a natural 20 is visible.
    if not outcome and die is None:
        die = random.randint(1, 20)
    ok, detail, success = _resolve_out_of_game_roll(wb, caster, WRITE_SCROLL_SPELL, die, outcome=outcome)
    if not ok:
        return False, detail

    def _add(kind: str) -> None:
        add_vault_item(wb, f"{kind}: {spell}", source="write_scroll")
        wb["vault_items"][-1]["catalog_key"] = kind

    # A critical success writes a Critical Scroll *instead* (Spellcaster
    # Magazine, Casting Roll Criticals); a natural 20 on a rolled cast gives
    # one *in addition* to the ordinary scroll.
    if outcome == "critical":
        _add("Critical Scroll")
        text = f"Critical success: wrote a Critical Scroll: {spell}."
    elif not success and die != 20:
        text = f"Write Scroll failed ({detail})."
    else:
        _add("Scroll")
        text = f"Wrote a Scroll: {spell} ({detail})."
        if die == 20 and not outcome:
            _add("Critical Scroll")
            text += f" Natural 20: also wrote a Critical Scroll: {spell}."
    add_history(wb, text)
    return True, text


def cast_brew_potion(
    wb: dict, caster: str, potion: str, die: int | None = None, outcome: str = ""
) -> tuple[bool, str]:
    """Brew Potion (Core Rules p.114). A Lesser Potion of the caster's choice
    is simply created on a successful casting. A Greater Potion is a wizard
    only, costs its ingredient price whether or not the roll succeeds, and is
    rolled at -4."""
    potion = (potion or "").strip()
    row = game_content.common_item_index().get(potion)
    if row is None or row.get("category") != "Potion":
        return False, "Pick a potion from the Lesser or Greater Potion Table."
    greater = row.get("tier") == "greater"
    penalty = BREW_GREATER_PENALTY if greater else 0
    if greater and caster != "wizard":
        return False, "Only a wizard may brew a Greater Potion."
    ingredients = int(row.get("ingredients") or 0) if greater else 0
    if ingredients and int(wb.get("gold", 0)) < ingredients:
        return False, f"Need {ingredients} gc of ingredients for {potion}."
    if not outcome and die is None:
        die = random.randint(1, 20)
    ok, detail, success = _resolve_out_of_game_roll(
        wb, caster, BREW_POTION_SPELL, die, penalty, outcome=outcome
    )
    if not ok:
        return False, detail
    # A critical success (Spellcaster Magazine, Casting Roll Criticals) or a
    # natural 20 brews two; the ingredients are still paid once.
    critical = outcome == "critical" or (not outcome and die == 20)
    if critical:
        success = True
    if ingredients:
        # "If unsuccessful, the potion is not created and the money spent on
        # ingredients is lost" — paid up front either way.
        wb["gold"] = int(wb.get("gold", 0)) - ingredients
    if not success:
        text = f"Brew Potion failed ({detail})."
        if ingredients:
            text += f" {ingredients} gc of ingredients lost."
    else:
        for _ in range(2 if critical else 1):
            add_vault_item(wb, potion, source="brew_potion")
            wb["vault_items"][-1]["catalog_key"] = potion
        text = f"Brewed {potion} ({detail})."
        if critical:
            text = f"Critical success: brewed two {potion}" + (
                f" ({detail})." if not outcome else "."
            )
        if ingredients:
            text += f" Ingredients cost {ingredients} gc."
    add_history(wb, text)
    return True, text


# --- Homunculus (Thaw of the Lich Lord p.39) ------------------------------
#
# Gated by the Thaw of the Lich Lord book toggle alone, applied at all three
# entry points below. Possession is not gated: switching the book off never
# un-makes an existing homunculus, it only stops another being cast.
#
# The app has no post-game survival check (the wizard survival table was
# deliberately left out in favour of a "gold lost" field), so nothing can fire
# the death path automatically. It is a button the player presses when their
# table's roll says the wizard died.


def _homunculus_book_ok(wb: dict) -> str | None:
    if "Thaw of the Lich Lord" not in enabled_sources(wb):
        return (
            "Homunculus is from Thaw of the Lich Lord; enable that source under "
            "Additional Rules and Homerules first."
        )
    return None


def cast_homunculus(wb: dict, die: int | None = None, outcome: str = "") -> tuple[bool, str]:
    """Homunculus (Thaw of the Lich Lord p.39). Wizard only. The 50gc of
    materials is spent whether or not the roll succeeds."""
    blocked = _homunculus_book_ok(wb)
    if blocked:
        return False, blocked
    if expansions.has_homunculus(wb):
        return False, "The wizard already has a homunculus. Destroy it first."
    cost = expansions.HOMUNCULUS_MATERIALS_COST
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc of materials to attempt Homunculus."
    ok, detail, success = _resolve_out_of_game_roll(
        wb, "wizard", expansions.HOMUNCULUS_SPELL, die, outcome=outcome
    )
    if not ok:
        return False, detail
    wb["gold"] = int(wb.get("gold", 0)) - cost
    if success:
        wb.setdefault("wizard", {})["homunculus"] = True
        text = (
            f"Created a homunculus ({detail}). {cost} gc of materials spent. "
            f"The wizard now begins each game at −{expansions.HOMUNCULUS_HEALTH_PENALTY} Health."
        )
    else:
        text = f"Homunculus failed ({detail}). {cost} gc of materials lost."
    add_history(wb, text)
    return True, text


def destroy_homunculus(wb: dict) -> tuple[bool, str]:
    """"he may destroy the homunculus between games if he wishes" — the split
    Health goes with it, since it was never stored."""
    if not expansions.has_homunculus(wb):
        return False, "The wizard has no homunculus."
    wb.setdefault("wizard", {})["homunculus"] = False
    text = "Destroyed the homunculus. The wizard's Health is no longer reduced."
    add_history(wb, text)
    return True, text


def homunculus_claim_soul(wb: dict, branch: str = "death") -> tuple[bool, str]:
    """The wizard's soul passes into the homunculus, which is used up.

    Two branches, both player-triggered: `death` is the post-game survival
    check killing him, `suicide` is a wizard who took a permanent injury during
    the game choosing to die after it so as to return to a pre-injury state
    (-1 further level and -1 Will on top).

    "No experience from that game" is not applied — the app records total XP,
    not a per-game figure, so there is nothing to withhold. The message says so
    rather than letting the omission pass silently.

    Levels are taken off with the XP that bought them, so the loss does not
    immediately come back as two pending level-ups. Stat and spell picks made
    at those levels are left alone: the book does not say which to give back,
    and Reverse last level-up is there for a group that wants to.
    """
    blocked = _homunculus_book_ok(wb)
    if blocked:
        return False, blocked
    if not expansions.has_homunculus(wb):
        return False, "The wizard has no homunculus to claim his soul."
    if branch not in ("death", "suicide"):
        return False, "Unknown homunculus outcome."
    penalty = (
        expansions.HOMUNCULUS_SUICIDE_PENALTY
        if branch == "suicide"
        else expansions.HOMUNCULUS_DEATH_PENALTY
    )

    wiz = wb.setdefault("wizard", {})
    wiz["homunculus"] = False
    per_level = expansions.xp_per_level(wb)
    lost = min(int(wiz.get("level", 0)), penalty["levels"])
    wiz["level"] = int(wiz.get("level", 0)) - lost
    wiz["xp"] = max(0, int(wiz.get("xp", 0)) - lost * per_level)
    stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))
    stats["health"] = max(1, int(stats.get("health", 14)) - penalty["health"])
    if penalty["will"]:
        stats["will"] = int(stats.get("will", 0)) - penalty["will"]
    sync_apprentice(wb)

    what = (
        "committed suicide to activate the homunculus"
        if branch == "suicide"
        else "was killed; the homunculus claimed his soul"
    )
    bits = []
    if lost:
        bits.append(f"−{lost} level{'' if lost == 1 else 's'}")
    bits.append(f"permanent −{penalty['health']} Health")
    if penalty["will"]:
        bits.append(f"−{penalty['will']} Will")
    text = f"The wizard {what}: {', '.join(bits)}. He survives to play the next game."
    if lost < penalty["levels"]:
        text += (
            f" (The book takes {penalty['levels']} levels; only {lost} could be, "
            "as that is all he had.)"
        )
    if branch == "suicide":
        text += " He returns to a state predating the injury — clear that permanent injury by hand."
    text += (
        " No experience from that game; the app does not track per-game XP, "
        "so leave it out when you add it."
    )
    add_history(wb, text)
    return True, text


# --- Shop (Core Rules p.104, "Buying and Selling") ------------------------
#
# The book's default: grimoires, scrolls, potions, magic weapons/armour and
# magic items may be bought and sold freely at their tables' listed prices.
# Black Market Contacts is the *optional replacement* for this, not an
# addition — "consider using this optional rule to limit and randomise the
# treasure that is available for purchase" — so the Shop card shows one or the
# other, switched by black_market_enabled.
#
# The rest of the supplement treasure is priced in
# data/supplement_item_prices.json; these two are listed here instead because
# each is one entry plus a sub-table dropdown, which a plain price row has no
# way to carry. They shadow their price-file rows in shop_catalog(), so their
# figures must match it.
SHOP_VARIANT_ITEMS = {
    # The Perilous Dark p.78 Treasure Table prints a purchase price and no sale
    # column, so the sale comes from the Core Rules p.199 rule, as for every
    # other item out of that book: 40% of purchase. It shadows
    # this item's row in data/supplement_item_prices.json, so the two must match.
    "Bane Weapon": {
        "source": "The Perilous Dark",
        "purchase": 500,
        "sale": 200,
        "sale_estimated": True,
        "variants": expansions.BANE_WEAPON_VARIANT_NAMES,
    },
    # Fireheart p.70. The app-only "(All)" convenience entry is deliberately
    # not stocked — it is not a sub-table result, so it isn't for sale; it
    # stays available through the vault's item picker.
    "Book of the Construct": {
        "source": "Fireheart",
        "purchase": 300,
        "sale": 150,
        "variants": expansions.CONSTRUCT_BOOK_VARIANT_NAMES,
    },
}


# A supplement catalog row is identified by book *and* name, because names
# collide across books at different prices ("Book of the Construct" is 250gc in
# The Frostgrave Folio and 300gc in Fireheart). The two are joined into the one
# string a form field and a vault entry's catalog_key can carry.
SUPPLEMENT_KEY_SEP = "::"


def supplement_catalog_key(source: str, name: str) -> str:
    return f"{source}{SUPPLEMENT_KEY_SEP}{name}"


def shop_prices(name: str) -> dict | None:
    """The catalog row for `name`, or None if the app doesn't price it.

    Takes a Core Rules name or a "Source::Name" supplement key; a bare
    supplement name is deliberately not accepted here, since it cannot be
    priced without knowing which book it came out of."""
    if SUPPLEMENT_KEY_SEP in name:
        source, _, item = name.partition(SUPPLEMENT_KEY_SEP)
        return game_content.supplement_item_index().get((source, item))
    return game_content.common_item_index().get(name)


def supplement_price_for_name(wb: dict, name: str) -> dict | None:
    """The price row for a *found* supplement item, matched by name across the
    warband's enabled books only.

    An item bought here records its catalog key and never comes through this
    path. Something looted or typed by hand has only a name, so the enabled
    books narrow it — and where that still leaves two books pricing the same
    name, this returns None rather than picking one. A wrong price that looks
    right is worse than no suggestion; the sale field stays editable."""
    rows = [
        row
        for (source, item), row in game_content.supplement_item_index().items()
        if item == name and source in enabled_sources(wb)
    ]
    return rows[0] if len(rows) == 1 else None


def shop_catalog(wb: dict) -> list[dict]:
    """What the Shop stocks, grouped for the template.

    Grimoires and scrolls carry a spell dropdown; the two variant items carry
    their own. Entries the book prints a dash for (Elixir of Life, Bottle of
    Null, Potion of Invulnerability) stay listed but with `purchase` None, so
    they show as sell-only rather than vanishing — a wizard can still brew or
    find them, and needs somewhere to sell them."""
    spells = shop_spell_choices(wb)
    groups: dict[str, list[dict]] = {}
    for item in game_content.load_common_items():
        row = {
            **item,
            "key": item["name"],
            "choices": spells if item.get("variant") == "spell" else None,
        }
        groups.setdefault(item["category"], []).append(row)
    sources = enabled_sources(wb)
    for name, info in SHOP_VARIANT_ITEMS.items():
        if info["source"] not in sources:
            continue
        groups.setdefault("Magic Item", []).append(
            {
                "name": name,
                "key": name,
                "category": "Magic Item",
                "source": info["source"],
                "purchase": info["purchase"],
                "sale": info["sale"],
                "sale_estimated": info.get("sale_estimated", False),
                "choices": [{"value": v, "label": v} for v in info["variants"]],
            }
        )
    # Supplement treasure, gated by its source book like every other
    # acquisition. The two SHOP_VARIANT_ITEMS above are the same items with a
    # sub-table dropdown attached, so they win over the plain row.
    variants = {(info["source"], name) for name, info in SHOP_VARIANT_ITEMS.items()}
    for item in game_content.load_supplement_item_prices():
        if item["source"] not in sources or (item["source"], item["name"]) in variants:
            continue
        groups.setdefault("Magic Item", []).append(
            {
                **item,
                "key": supplement_catalog_key(item["source"], item["name"]),
                "category": "Magic Item",
                "choices": None,
            }
        )
    # Potions read Lesser then Greater rather than in table order, and each
    # tier is labelled, so which half of the shelf you are looking at is
    # visible without counting rows.
    if "Potion" in groups:
        tiers = {"lesser": "Lesser Potions", "greater": "Greater Potions"}
        groups["Potion"] = [
            {**row, "subgroup": tiers.get(row.get("tier"), "Potions")}
            for tier in ("lesser", "greater")
            for row in groups["Potion"]
            if row.get("tier") == tier
        ]
    # Magic items get a collapsible shelf per source book, in book order.
    if "Magic Item" in groups:
        groups["Magic Item"] = sorted(
            ({**row, "subgroup": row.get("source", "Core Rules")} for row in groups["Magic Item"]),
            key=lambda r: (source_book_order(r["subgroup"]), r["name"].lower()),
        )
    order = ["Grimoire", "Scroll", "Potion", "Magic Weapon or Armour", "Magic Item"]
    return [
        {
            "category": c,
            "rows": groups[c],
            # Preserves the order built above; the template renders one
            # collapsible block per subgroup when there is more than a bare one.
            "subgroups": list(dict.fromkeys(r["subgroup"] for r in groups[c] if r.get("subgroup"))),
        }
        for c in order
        if c in groups
    ]


def shop_spell_choices(wb: dict) -> list[dict]:
    """Grimoire/scroll dropdown entries, labelled "School: Spell" and ordered by
    school then spell.

    The school is part of the label *and* of the stored value because two
    schools can print a spell of the same name — the collision that already
    bites data/spell_descriptions.json (see CLAUDE.md). Scoped to the warband's
    enabled books, like every other spell list on the page — and narrowed
    further to Core Rules alone while the Shop's own `shop_core_spells_only`
    toggle is on, which it is by default.
    """
    sources = enabled_sources(wb)
    if (wb.get("homerules") or {}).get("shop_core_spells_only", True):
        sources = {"Core Rules"}
    rows = [sp for sp in all_spells_flat() if sp.get("source", "Core Rules") in sources]
    # SPELLS is keyed in the app's canonical school order — the ten core
    # schools, then the supplement ones — which is what every other school
    # listing uses. Sorting the names alphabetically instead would file
    # Astromancer above Elementalist.
    school_order = {school: i for i, school in enumerate(SPELLS)}
    rows.sort(key=lambda sp: (school_order.get(sp["school"], len(school_order)), sp["name"].lower()))
    labels = [f"{sp['school']}: {sp['name']}" for sp in rows]
    return [{"value": label, "label": label} for label in labels]


def shop_buy(wb: dict, name: str, choice: str = "") -> tuple[bool, str]:
    """Buy one catalog item into the vault, paying its purchase price."""
    if (wb.get("homerules") or {}).get("black_market_enabled"):
        return False, "Black Market Contacts replaces the shop — buy from your own rolls below."
    variant = SHOP_VARIANT_ITEMS.get(name)
    row = shop_prices(name)
    if variant is None and row is None:
        return False, "The shop doesn't stock that."
    # A supplement row is only on the shelf while its book is on, and `name` is
    # a "Source::Name" key straight off the form — so the gate is checked here
    # too, not only where the catalog is built.
    if row is not None and row.get("source") and row["source"] not in enabled_sources(wb):
        return False, f"{row['name']} is from {row['source']}; enable that source first."
    # `name` may be a "Source::Name" key; the label is the item's own name.
    label = (row or {}).get("name") or name
    price = (variant or row).get("purchase")
    if price is None:
        return False, f"{label} can never be bought — only found or brewed."
    if int(wb.get("gold", 0)) < int(price):
        return False, f"Need {price} gc for {label}."
    # Grimoire/Scroll take a spell, the variant items take a sub-table result;
    # everything else ignores `choice`. The stored name is what a player reads
    # in the vault, so it carries the choice rather than hiding it in notes.
    choice = (choice or "").strip()
    if variant is not None:
        if choice not in variant["variants"]:
            return False, f"Pick which {name} you're buying."
        stored = choice
    elif row.get("variant") == "spell":
        if not choice:
            return False, f"Pick the spell for the {label.lower()}."
        if choice not in {c["value"] for c in shop_spell_choices(wb)}:
            return False, "That spell isn't available from your enabled books."
        # The dropdown value is "School: Spell"; stored the other way round so
        # the vault reads as the thing rather than as the shelf it came off
        # ("Grimoire: Animal Companion (Witch)"). The school is kept because
        # two schools can print a spell of the same name.
        school, _, spell = choice.partition(": ")
        stored = f"{label}: {spell} ({school})"
    else:
        stored = label
    wb["gold"] = int(wb.get("gold", 0)) - int(price)
    add_vault_item(wb, stored, source="shop")
    # The exact catalog row that was paid for, so selling it back prices
    # precisely even when the stored name carries a spell or variant.
    (wb["vault_items"][-1])["catalog_key"] = name
    text = f"Bought {stored} for {price} gc."
    add_history(wb, text)
    return True, text


def shop_sale_price(wb: dict, item: dict) -> int | None:
    """The suggested sale price for a vault entry, or None if unknown.

    Prefers the catalog key recorded when the item was bought here, since the
    stored name may carry a spell or variant ("Grimoire: Bone Dart") and, for
    supplement treasure, tells the two books that print the same name apart.
    Falls back to an exact name match, which is all a found or hand-typed item
    has: Core Rules first, then the enabled supplements.
    """
    key = item.get("catalog_key")
    row = shop_prices(key) if isinstance(key, str) and key else None
    if row is None and isinstance(key, str):
        variant = SHOP_VARIANT_ITEMS.get(key)
        if variant:
            return variant["sale"]
    if row is None:
        # Core Rules first: the 2nd edition reprices the handful of items it
        # took from the earlier books (Construct Oil is 300gc in The Frostgrave
        # Folio and 100gc as a Core lesser potion), and the newer printing wins.
        # The extractor drops those rows outright, so this only matters if one
        # ever comes back.
        name = item.get("name", "")
        row = game_content.common_item_index().get(name) or supplement_price_for_name(wb, name)
    if row is None:
        return _grimoire_fallback_sale(item.get("name", ""))
    return row.get("sale")


def _grimoire_fallback_sale(name: str) -> int | None:
    """Core Rules p.104's flat grimoire sale price, for any vault entry that
    reads as a grimoire and that nothing else prices.

    The catalog only knows the bare name "Grimoire", so everything a player
    actually writes down — "Grimoire: Bone Dart", "Grimoire (unidentified)",
    "Grimoire of the Homunculus" — came back unpriced while a plain "Grimoire"
    fetched 200. A grimoire is a grimoire; the figure stays editable either way.

    The Grimoire of Fin Dalka is the one exclusion: its price falls as its
    spells are deciphered, and it has its own Sell button carrying that figure.
    Suggesting a flat 200 here would put two different numbers on one item.
    """
    text = (name or "").lower()
    if "grimoire" not in text or expansions.is_fin_dalka_name(name):
        return None
    return (game_content.common_item_index().get("Grimoire") or {}).get("sale")


def shop_sell(wb: dict, item_id: str, price: str | int | None = None) -> tuple[bool, str]:
    """Sell a vault item, banking `price` (the suggested one if omitted).

    The price stays editable and any vault entry can be sold: names are free
    text, so the app proposes a figure and the player is the authority on it.
    A grimoire for a spell the wizard doesn't know is warned about in the UI,
    per Core Rules p.104, and sold anyway if they confirm.
    """
    items = wb.get("vault_items") or []
    item = next((i for i in items if i.get("id") == item_id), None)
    if item is None:
        return False, "Item not found."
    if price in (None, ""):
        amount = shop_sale_price(wb, item)
        if amount is None:
            return False, "No price known for that item — enter one to sell it."
    else:
        amount = _as_int(price, -1)
        if amount < 0:
            return False, "Enter a whole, non-negative sale price."
    items.remove(item)
    adjust_gold(wb, int(amount), f"sold {item.get('name', 'an item')}")
    text = f"Sold {item.get('name', 'an item')} for {amount} gc."
    add_history(wb, text)
    return True, text


def drain_vault_item(wb: dict, item_id: str) -> tuple[bool, str]:
    """Draining Magical Items (Advanced Spellcraft p.11): destroy a vault item
    to empower one Out of Game spell. The roll itself happens at the table;
    this removes the item and records the bonus."""
    if not expansions.spellcraft_rule_on(wb, "draining_magical_items"):
        return False, (
            "Draining Magical Items is switched off; enable it under Additional Rules and Homerules."
        )
    items = wb.get("vault_items") or []
    item = next((i for i in items if i.get("id") == item_id), None)
    if item is None:
        return False, "Item not found."
    bonus = expansions.drain_bonus(wb, item, shop_sale_price(wb, item))
    if not bonus:
        return False, f"{item.get('name')} can't be drained for a bonus."
    items.remove(item)
    text = f"Drained {item.get('name')} for +{bonus} to an Out of Game Casting Roll."
    add_history(wb, text)
    return True, text


BLACK_MARKET_ROLLS_PER_SCENARIO = 4
# A concrete named item with its own price ("Amulet of Resistance — 300gc") —
# most supplement Treasure Tables roll straight into these rather than the
# abstract "Magic Item" categories Core Rules uses. The separator character is
# whatever non-word glyph sits between name and price (an em dash in the
# source PDFs, sometimes mangled in extraction) — matched loosely rather than
# pinned to one literal character.
_NAMED_ITEM_RE = re.compile(r"^(?P<name>.+?)\s*\W\s*(?P<cost>\d+)gc$")
_ROLL_ON_RE = re.compile(r"roll on the (?P<table>.+?) Table", re.I)
_POTION_RE = re.compile(r"^(?:(?P<n1>\d+)\s+)?Potions?(?:\s*\((?P<n2>\d+)\))?$", re.I)
_SCROLL_RE = re.compile(r"^(?:(?P<n1>\d+)\s+)?Scrolls?(?:\s*\((?P<n2>\d+)\))?$", re.I)
_GRIMOIRE_RE = re.compile(r"^Grimoire$", re.I)
_MAGIC_WEAPON_RE = re.compile(r"(?:^|\s)Magic Weapon/Armour$", re.I)
_MAGIC_ITEM_RE = re.compile(r"(?:^|\s)Magic Item$", re.I)


def _black_market_gate(wb: dict) -> str | None:
    hr = wb.get("homerules") or {}
    if not hr.get("black_market_enabled"):
        return (
            "Black Market Contacts needs its own homerule switched on under "
            "Additional Rules and Homerules first."
        )
    return None


def black_market_tables(wb: dict) -> list[tuple[str, str]]:
    """(book, table title) pairs the Treasure Table roll may be resolved
    against: Core Rules always, plus each enabled source book's own
    table(s) — the book's "may swap one roll for a supplement's own table"
    clause, offered per-roll rather than tracked as a strict 3-plus-1 split."""
    sources = enabled_sources(wb)
    tables = load_loot_tables()
    out: list[tuple[str, str]] = []
    for book, entries in tables.items():
        if book not in sources:
            continue
        for entry in entries:
            out.append((book, entry["title"]))
    return out


def _loot_row_range(row_name: str) -> tuple[int, int]:
    """Row names are either a single number ("11") or a d20 sub-range
    ("18-20") — the separator is sometimes a mangled non-ASCII dash in the
    extracted JSON, so this reads off the digit groups instead of the glyph
    between them."""
    nums = re.findall(r"\d+", row_name)
    if len(nums) >= 2:
        return int(nums[0]), int(nums[1])
    if nums:
        return int(nums[0]), int(nums[0])
    return 0, 0


def _lookup_loot_row(book: str, table_title: str, d20: int) -> dict | None:
    table = next((e for e in load_loot_tables().get(book, []) if e["title"] == table_title), None)
    if table is None:
        return None
    for row in table["rows"]:
        lo, hi = _loot_row_range(row["name"])
        if lo <= d20 <= hi:
            return row
    return None


def _resolve_black_market_items(wb: dict, book: str, row_text: str, _depth: int = 0) -> list[str]:
    """Turns one Treasure Table row into the concrete item name(s) it's
    offering — "resolves the sub-tables to see exactly what's on offer",
    per the Black Market Contacts rule (roll {book}'s sub-table die is
    handled here, not left to the player). Concrete named items ("Amulet of
    Resistance — 300gc") pass through as-is; abstract categories (Potions,
    Scrolls, Grimoire, Magic Item/Weapon-Armour) get a concrete pick from the
    same pools other random-item rolls in this app draw from. Flat gc with no
    item component resolves to nothing here — see black_market_roll() for the
    gold side. `_depth` guards against an unexpected table->table->table
    cycle in the data; real chains in data/loot_tables.json are one level
    deep (e.g. Forgotten Pacts' Magic Ammunition Table)."""
    if _depth > 2:
        return []
    text = row_text.strip()
    low = text.lower()
    if "not for sale" in low:
        return []
    m = _NAMED_ITEM_RE.match(text)
    if m:
        return [m.group("name").strip()]
    m = _ROLL_ON_RE.search(text)
    if m:
        sub_title = f"{m.group('table').strip()} Table"
        row = _lookup_loot_row(book, sub_title, random.randint(1, 20))
        if row is None:
            return []
        if low.startswith("grimoire"):
            return [f"Grimoire of {row['text'].strip()}"]
        return _resolve_black_market_items(wb, book, row["text"], _depth + 1)
    sources = enabled_sources(wb)
    items: list[str] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        mp = _POTION_RE.match(part)
        if mp:
            n = int(mp.group("n1") or mp.group("n2") or 1)
            choices = load_potion_choices()
            items.extend(random.choice(choices) if choices else "Potion" for _ in range(n))
            continue
        mp = _SCROLL_RE.match(part)
        if mp:
            n = int(mp.group("n1") or mp.group("n2") or 1)
            names = sorted({s["name"] for s in all_spells_flat() if s["source"] in sources})
            items.extend((f"Scroll of {random.choice(names)}" if names else "Scroll") for _ in range(n))
            continue
        if _GRIMOIRE_RE.match(part):
            names = sorted({s["name"] for s in all_spells_flat() if s["source"] in sources})
            items.append(f"Grimoire of {random.choice(names)}" if names else "Grimoire")
            continue
        if _MAGIC_WEAPON_RE.search(part) or _MAGIC_ITEM_RE.search(part):
            pool = magic_items_for_sources(sources)
            items.append(random.choice(pool)["name"] if pool else "Magic item")
            continue
    return items


def black_market_roll(wb: dict, table_title: str, d20: int | None = None) -> tuple[bool, str]:
    """Records one Black Market roll: looks up the row for `d20` on the named
    table and resolves it to concrete item(s), if any — a flat gc amount is
    discarded per the Black Market Contacts rule, not banked. Leave `d20`
    as None to have the app roll it for you (this is an out-of-game table,
    not a contested table-play roll, so there's nothing to referee); pass a
    physical die result instead if you'd rather report what you actually
    rolled. `table_title` must be one of black_market_tables(wb) — titles are
    unique across books in data/loot_tables.json, and restricting to that
    list also keeps a disabled supplement's table off-limits."""
    err = _black_market_gate(wb)
    if err:
        return False, err
    if d20 is None:
        d20 = random.randint(1, 20)
    else:
        try:
            d20 = int(d20)
        except (TypeError, ValueError):
            return False, "Enter the d20 you rolled (1-20), or leave it blank to auto-roll."
        if not 1 <= d20 <= 20:
            return False, "d20 result must be between 1 and 20."
    bm = wb.setdefault("black_market", {"rolls_used": 0})
    used = int(bm.get("rolls_used", 0))
    if used >= BLACK_MARKET_ROLLS_PER_SCENARIO:
        return False, (
            f"All {BLACK_MARKET_ROLLS_PER_SCENARIO} Black Market rolls for this scenario are "
            "used — start a new scenario to reset."
        )
    allowed_books = {book for book, title in black_market_tables(wb) if title == table_title}
    if not allowed_books:
        return False, "Unknown or disabled table."
    book = next(iter(allowed_books))
    table = next(
        (e for e in load_loot_tables().get(book, []) if e["title"] == table_title),
        None,
    )
    if table is None:
        return False, "Unknown table."
    row = next((r for r in table["rows"] if r["name"] == str(d20)), None)
    if row is None:
        return False, f"No row {d20} on {table_title}."
    # Black Market Contacts: gc rolled here is discarded, not banked — the
    # rule is "roll on the table below instead" of the normal Treasure roll,
    # and a flat-gc result on this table means nothing was actually found.
    item_names = _resolve_black_market_items(wb, book, row["text"])
    offer = {
        "id": uuid.uuid4().hex[:8],
        "table": table_title,
        "d20": d20,
        "roll_text": row["text"],
        # Not "items" — Jinja resolves dict.items to the builtin method on a
        # plain dict, same trap group_magic_items() avoids with its "rows" key.
        "entries": [
            {
                "id": uuid.uuid4().hex[:8],
                "name": name,
                "bought": False,
                # Priced at roll time so the offer keeps the figure it was
                # made at, rather than re-deriving it from a catalog that
                # may have gained the item's price in the meantime. The book
                # rolled on settles which of two same-named items this is.
                "price": (
                    game_content.supplement_item_index().get((book, name))
                    or shop_prices(name)
                    or {}
                ).get("purchase")
                or 0,
            }
            for name in item_names
        ],
    }
    bm.setdefault("offers", []).append(offer)
    bm["rolls_used"] = used + 1
    text = (
        f"Black Market roll {bm['rolls_used']}/{BLACK_MARKET_ROLLS_PER_SCENARIO} "
        f"(d20={d20} on {table_title}): {row['text']}."
    )
    if item_names:
        text += f" On offer: {', '.join(item_names)}."
    else:
        text += " No item."
    add_history(wb, text)
    return True, text


def black_market_buy_item(wb: dict, offer_id: str, item_id: str) -> tuple[bool, str]:
    """Moves one item from a recorded Black Market roll into the vault —
    "a player may only buy from their own results", so this only ever reads
    from offers this warband already rolled, never a free-text add."""
    err = _black_market_gate(wb)
    if err:
        return False, err
    bm = wb.get("black_market") or {}
    offer = next((o for o in bm.get("offers", []) if o["id"] == offer_id), None)
    if offer is None:
        return False, "Unknown Black Market offer."
    item = next((it for it in offer.get("entries", []) if it["id"] == item_id), None)
    if item is None:
        return False, "Unknown Black Market item."
    if item.get("bought"):
        return False, f"{item['name']} was already bought."
    # Core Rules p.104: black-market goods are bought at their listed purchase
    # price, same as the open shop — the optional rule limits *what* is on
    # offer, not what it costs. Items the app has no price for (most
    # supplement treasure, until todo.md's price extraction lands) are free
    # rather than unbuyable, so an unpriced roll is still usable.
    price = max(0, _as_int(item.get("price"), 0))
    if price and int(wb.get("gold", 0)) < price:
        return False, f"Need {price} gc for {item['name']}."
    item["bought"] = True
    if price:
        wb["gold"] = int(wb.get("gold", 0)) - price
    add_vault_item(wb, item["name"], source="black_market")
    text = (
        f"Bought {item['name']} from the Black Market for {price} gc."
        if price
        else f"Took {item['name']} from the Black Market (no price on record)."
    )
    add_history(wb, text)
    return True, text


def black_market_reset(wb: dict) -> tuple[bool, str]:
    """Starts a new scenario's Black Market rolls — the 4-roll cap is per
    game, not per warband lifetime. Clears unbought offers along with it:
    "a player may only buy from their own results" (this scenario's), so a
    roll left unbought when the counter resets isn't for sale any more."""
    err = _black_market_gate(wb)
    if err:
        return False, err
    bm = wb.setdefault("black_market", {"rolls_used": 0})
    bm["rolls_used"] = 0
    bm["offers"] = []
    return True, "Black Market rolls reset for a new scenario."


def _ragged_warbands_gate(wb: dict) -> str | None:
    hr = wb.get("homerules") or {}
    if "The Red King" not in enabled_sources(wb) or not hr.get("ragged_warbands_enabled"):
        return (
            "Ragged Warbands needs The Red King and its own homerule switched on "
            "under Additional Rules and Homerules first."
        )
    return None


def _roll_recruit_type_key(wb: dict) -> str | None:
    """One full Random Recruit roll: Table I picks Table II or III, then a
    second d20 roll on that table picks the recruit. Re-rolls (up to a
    generous bound) any result the book itself says to re-roll: a source
    book that isn't switched on ("Re-roll any result from a supplement you
    don't own/use"), a wizard-state ban (e.g. a Lich can't field a Rangifer),
    or the Captain slot (Table III, roll 3 — see RANDOM_RECRUIT_TABLE_III).
    Returns None if 200 rolls in a row all had to be re-rolled, which would
    only happen with an unreasonably small set of enabled source books."""
    sources = enabled_sources(wb)
    for _ in range(200):
        table_name = range_table_lookup(RANDOM_RECRUIT_TABLE_I, random.randint(1, 20))
        table = RANDOM_RECRUIT_TABLE_II if table_name == "II" else RANDOM_RECRUIT_TABLE_III
        type_key = range_table_lookup(table, random.randint(1, 20))
        if type_key is None:
            continue  # Captain slot
        info = SOLDIERS.get(type_key)
        if not info:
            continue
        src = info.get("source", "Core Rules")
        if src not in sources or not soldier_from_book_enabled(wb, src, type_key):
            continue
        # A Random Recruit Table roll can legitimately produce a vault-item-
        # gated soldier regardless of whether the matching item is actually
        # owned (the book's own text — see roll_random_recruits()'s
        # docstring) — every other soldier_state_block() reason still applies.
        if expansions.soldier_state_block(wb, type_key, ignore_vault_item=True):
            continue
        return type_key
    return None


def _apply_random_recruit_status(wb: dict, soldier: dict) -> str:
    """Random Recruit Status Table (d20, optional follow-up roll): returns a
    short ", ..." suffix describing the result, or "" for no result — either
    because the roll landed on an empty range or, per the book's own "if the
    result cannot be logically applied, treat the roll as 'no result'"
    clause, an item result on a recruit with no (free) item slot."""
    n = random.randint(1, 20)
    kind = range_table_lookup(RANDOM_RECRUIT_STATUS_TABLE, n)
    if kind == "injury":
        row = permanent_injury_by_roll(random.randint(1, 20))
        if not row:
            return ""
        ok, _msg = add_permanent_injury(wb, "soldier", row["id"], soldier["id"])
        return f", {row['name']}" if ok else ""
    stat_deltas = {
        "fight_minus_1": ("fight", -1),
        "health_minus_2": ("health", -2),
        "will_plus_1": ("will", 1),
        "health_plus_1": ("health", 1),
    }
    if kind in stat_deltas:
        stat, delta = stat_deltas[kind]
        cat = get_soldier(soldier.get("type_key", "")) or {}
        before = int(soldier.get(stat, cat.get(stat, 0)))
        after = before + delta
        soldier[stat] = after
        soldier.setdefault("random_recruit_status", []).append(
            {"stat": stat, "delta": delta, "before": before}
        )
        return f", {stat.capitalize()} {before} -> {after}"
    if kind in ("potion", "weapon_fight_plus_1", "magic_item"):
        slots = soldier.get("item_slots") or []
        empty_idx = next((i for i, v in enumerate(slots) if not v), None)
        if empty_idx is None:
            return ""  # no free item slot -- "cannot be logically applied"
        if kind == "potion":
            choices = load_potion_choices()
            item_name = random.choice(choices) if choices else "Potion"
        elif kind == "weapon_fight_plus_1":
            item_name = "Magic weapon (+1 Fight)"
        else:
            items = magic_items_for_sources(enabled_sources(wb))
            item_name = random.choice(items)["name"] if items else "Magic item"
        slots[empty_idx] = item_name
        return f", carries {item_name}"
    return ""


def roll_random_recruits(wb: dict, with_status: bool = True) -> tuple[bool, str]:
    """The Red King's Random Recruit roller (Ragged Warbands & Random
    Recruits, Chapter Two): fills the roster up to the book's "ten members"
    (wizard + apprentice, if any + soldiers, a Captain already counting as
    one via soldier_count) with Random Recruit Table rolls, bypassing the
    usual gold cost, soldier cap, and specialist cap — the book explicitly
    authorises all three ("can legally produce more specialists than
    normally allowed, or a creature that would otherwise need a specific
    magic item"). with_status also rolls the optional Random Recruit Status
    Table for each new recruit (a per-roll player choice in the book, so it's
    a parameter here rather than always-on).

    The surrounding campaign restrictions (no spending gold, no hiring/
    dismissing outside this roll, no Vault storage, a soldier lost on a 1-8
    survival roll) are reference text only — see the "Ragged Warbands &
    Random Recruits" section under The Red King in data/expansion_rules.json
    — this app doesn't lock the warband down while the homerule is on."""
    err = _ragged_warbands_gate(wb)
    if err:
        return False, err
    have = 1 + (1 if wb.get("apprentice") else 0) + soldier_count(wb)
    needed = 10 - have
    if needed <= 0:
        return False, "Roster is already at or above 10 members."
    hired = []
    for _ in range(needed):
        type_key = _roll_recruit_type_key(wb)
        if type_key is None:
            break
        info = get_soldier(type_key)
        soldier, _order_suffix, _illusion_suffix = _build_soldier_record(wb, type_key, info)
        wb.setdefault("soldiers", []).append(soldier)
        status_suffix = _apply_random_recruit_status(wb, soldier) if with_status else ""
        hired.append(f"{soldier['name']} ({info['name']}){status_suffix}")
    if not hired:
        return False, (
            "Couldn't find any eligible recruits — check that enough source books are "
            "switched on under Additional Rules and Homerules."
        )
    add_history(wb, f"Rolled {len(hired)} Random Recruit(s): {'; '.join(hired)}.")
    return True, f"Rolled {len(hired)} Random Recruit(s): {'; '.join(hired)}."


def _resolve_and_add_ragged_soldier(
    wb: dict, type_key: str, name: str = ""
) -> tuple[dict | None, str]:
    """Shared by hire_ragged_warbands_soldier() and add_dice_recruit(): the
    add half of a Ragged Warbands recruit once `type_key` is known — same
    relaxations roll_random_recruits() applies for any Random Recruit Table
    result (free, ignores the vault-item gate), but not its roster-cap
    bypass or bounded reroll loop, since both of those callers are handling
    one specific, already-decided result rather than filling the roster.
    Callers must run _ragged_warbands_gate() first.

    Returns (soldier, info_name) on success, or (None, error_message)."""
    info = get_soldier(type_key)
    if not info:
        return None, "Unknown soldier type."
    src = info.get("source", "Core Rules")
    if src not in enabled_sources(wb) or not soldier_from_book_enabled(wb, src, type_key):
        return None, f"{info['name']} is from {src}; switch that source book on to add it."
    blocked = expansions.soldier_state_block(wb, type_key, ignore_vault_item=True)
    if blocked:
        return None, blocked
    soldier, _order_suffix, _illusion_suffix = _build_soldier_record(wb, type_key, info, name)
    wb.setdefault("soldiers", []).append(soldier)
    return soldier, info["name"]


def hire_ragged_warbands_soldier(wb: dict, type_key: str, name: str = "") -> tuple[bool, str]:
    """The Red King's "add a recruit for free" control: puts a specific
    soldier type straight on the roster at no cost, for a Random Recruit
    Table result already worked out at the table by hand (or any soldier the
    player wants to add outright under the book's "completely random
    warbands" mode) without going through gold, the roster cap, or the
    specialist cap. See _resolve_and_add_ragged_soldier()."""
    err = _ragged_warbands_gate(wb)
    if err:
        return False, err
    soldier, msg_or_name = _resolve_and_add_ragged_soldier(wb, type_key, name)
    if soldier is None:
        return False, msg_or_name
    text = f"Added {soldier['name']} ({msg_or_name}) for free (Ragged Warbands)."
    add_history(wb, text)
    return True, text


def add_dice_recruit(
    wb: dict, table_i_roll: int, table_roll: int, name: str = ""
) -> tuple[bool, str]:
    """Resolves a Random Recruit Table result rolled with real dice at the
    table (a Table I roll picks Table II or III, then a second roll on that
    table names the recruit — see RANDOM_RECRUIT_TABLE_I/II/III) and adds the
    matching soldier for free, so a player who already has physical dice
    results doesn't have to re-roll them in-app via roll_random_recruits().

    Never auto-rerolls a result the book itself says to reroll (the Captain's
    slot, a soldier from a source book that's switched off, or a wizard-
    state/vault-item block) — that's the player's own dice and their call to
    make, so it's reported back as an error instead of silently discarded."""
    err = _ragged_warbands_gate(wb)
    if err:
        return False, err
    if not (1 <= table_i_roll <= 20) or not (1 <= table_roll <= 20):
        return False, "Both rolls must be between 1 and 20."
    table_name = range_table_lookup(RANDOM_RECRUIT_TABLE_I, table_i_roll)
    table = RANDOM_RECRUIT_TABLE_II if table_name == "II" else RANDOM_RECRUIT_TABLE_III
    type_key = range_table_lookup(table, table_roll)
    prefix = f"Table I roll {table_i_roll} → Table {table_name} roll {table_roll}"
    if type_key is None:
        return False, f"{prefix} is the Captain's slot — re-roll it at the table."
    soldier, msg_or_name = _resolve_and_add_ragged_soldier(wb, type_key, name)
    if soldier is None:
        info = get_soldier(type_key)
        label = info["name"] if info else type_key
        return False, (
            f"{prefix} would be {label}, but that's blocked: {msg_or_name} "
            "Re-roll per the book's own rule."
        )
    text = f"Added {soldier['name']} ({msg_or_name}) via {prefix} (Ragged Warbands, free)."
    add_history(wb, text)
    return True, text


def add_permanent_injury(
    wb: dict, kind: str, injury_id: str, soldier_id: str | None = None
) -> tuple[bool, str]:
    """Records a Core Rules Permanent Injury (Chapter Three, page 77) on the
    wizard/apprentice/captain/soldier — the outcome of a "Permanent Injury"
    result on the Spellcaster Survival Table, applied here by the player after
    making that roll at the table (this app doesn't roll it for you).

    Reuses _mutation_target's (entity, get_stat, set_stat, label) resolution —
    the same four roles can suffer one. A clean, unconditional stat penalty
    (Lost Toes, Crushed Arm, ...) is applied automatically via stat_delta, the
    same idiom as Grave Mutations/Construct Modifications; Niggling Injury/
    Smashed Jaw/Lost Eye stay text-only, since their effects are per-game
    upkeep or situational, not a permanent stat-line change. Each injury may
    be suffered up to its max_stacks times (2, per the rulebook) before the
    book says "any further result must be re-rolled"."""
    entity, get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    row = PERMANENT_INJURY_BY_ID.get(injury_id)
    if row is None:
        return False, f"Unknown permanent injury ({injury_id!r})."
    existing = [r for r in entity.get("permanent_injuries") or [] if r.get("id") == injury_id]
    prior_fitted = next((r for r in existing if r.get("prosthetic")), None)
    if (
        "Fireheart" in enabled_sources(wb)
        and kind in PROSTHETIC_ELIGIBLE_KINDS
        and row.get("prosthetic_eligible")
        and prior_fitted is not None
    ):
        destroyed = _destroy_prosthetic_upgrades(entity, prior_fitted)
        text = (
            f"{label[:1].upper() + label[1:]} already has an Animated Prosthetic fitted for {row['name']} — "
            "per Fireheart, suffering it again becomes Badly Wounded instead of a second copy of the injury "
            "(no additional stat penalty applied; record the Badly Wounded result as normal)."
        )
        if destroyed:
            text += f" Its Prosthetic Upgrade(s) ({', '.join(destroyed)}) are destroyed."
        add_history(wb, text)
        return True, text
    max_stacks = row.get("max_stacks", 1)
    if len(existing) >= max_stacks:
        return False, (
            f"{label} has already suffered {row['name']} {max_stacks} time(s) — "
            "the rulebook says any further result must be re-rolled."
        )
    stat_suffix, backup = _apply_mutation_stat_delta(get_stat, set_stat, row.get("stat_delta"))
    entity.setdefault("permanent_injuries", []).append({
        "id": row["id"],
        "name": row["name"],
        "text": row["text"],
        "short": row["text"],
        "when": _now(),
        "stat_backup": backup,
    })
    text = f"{label[:1].upper() + label[1:]} suffered a permanent injury: {row['name']}{stat_suffix}."
    add_history(wb, text)
    return True, text


def remove_permanent_injury(
    wb: dict, kind: str, index: int, soldier_id: str | None = None
) -> tuple[bool, str]:
    """Removes one recorded permanent injury (e.g. healed by Miraculous
    Cure), restoring any stat it had backed up."""
    entity, _get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    injuries = entity.get("permanent_injuries") or []
    if not (0 <= index < len(injuries)):
        return False, "Permanent injury not found."
    inj = injuries.pop(index)
    for stat, value in (inj.get("stat_backup") or {}).items():
        set_stat(stat, value)
    text = f"Removed {label}'s permanent injury: {inj.get('name', '?')}."
    add_history(wb, text)
    return True, text


PROSTHETIC_ELIGIBLE_KINDS = {"wizard", "apprentice", "captain"}


def set_permanent_injury_prosthetic(
    wb: dict, kind: str, index: int, fitted: bool, soldier_id: str | None = None
) -> tuple[bool, str]:
    """Fireheart's Animated Prosthetics: a spellcaster/apprentice/captain (not
    an ordinary soldier) with Lost Toes, Smashed Leg, Crushed Arm or Lost
    Fingers may cast Animate Construct to graft a replacement limb, removing
    the stat penalty while the injury itself stays on record (10gc upkeep
    after every game to keep it fitted, or a fresh casting — this app doesn't
    track per-game upkeep for anything, same as Niggling Injury above, so
    that cost is left to the player). Reverses the toggle by re-applying the
    exact delta it removed, not by snapshotting an absolute stat value — so it
    composes correctly regardless of how many other injuries/mutations are
    stacked on the same stat."""
    if "Fireheart" not in enabled_sources(wb):
        return False, "Fireheart is switched off; enable it under Additional Rules and Homerules first."
    if kind not in PROSTHETIC_ELIGIBLE_KINDS:
        return False, "Only a wizard, apprentice or captain can be fitted with an Animated Prosthetic."
    entity, get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    injuries = entity.get("permanent_injuries") or []
    if not (0 <= index < len(injuries)):
        return False, "Permanent injury not found."
    inj = injuries[index]
    row = PERMANENT_INJURY_BY_ID.get(inj.get("id"))
    if not row or not row.get("prosthetic_eligible"):
        return False, f"{row['name'] if row else 'This injury'} has no stat penalty an Animated Prosthetic can replace."
    already = bool(inj.get("prosthetic"))
    if fitted == already:
        return False, "Already in that state."
    delta = row.get("stat_delta") or {}
    parts = []
    if fitted:
        # Undo the original penalty: add back the same magnitude it removed.
        for stat, op in delta.items():
            amount = -int(op.get("add", 0))
            set_stat(stat, get_stat(stat) + amount)
            parts.append(f"{stat.capitalize()} +{amount}" if amount >= 0 else f"{stat.capitalize()} {amount}")
        inj["prosthetic"] = True
        verb = "fitted with an Animated Prosthetic for"
    else:
        # Re-apply the original penalty (prosthetic removed/failed upkeep).
        for stat, op in delta.items():
            amount = int(op.get("add", 0))
            set_stat(stat, get_stat(stat) + amount)
            parts.append(f"{stat.capitalize()} {amount}" if amount < 0 else f"{stat.capitalize()} +{amount}")
        inj["prosthetic"] = False
        verb = "no longer has a prosthetic for"
    suffix = " (" + ", ".join(parts) + ")" if parts else ""
    text = f"{label[:1].upper() + label[1:]} is {verb} {row['name']}{suffix}."
    add_history(wb, text)
    return True, text


def _destroy_prosthetic_upgrades(entity: dict, inj: dict) -> list[str]:
    """Clears every Prosthetic Upgrade fitted to one prosthetic-fitted injury
    record, freeing any item slot it occupied. Returns the destroyed names,
    for the caller's history-log text."""
    upgrades = inj.get("upgrades") or []
    if not upgrades:
        return []
    slots = entity.get("item_slots") or []
    names = []
    for up in upgrades:
        names.append(up.get("name", "?"))
        slot_index = up.get("slot_index")
        if slot_index is not None and 0 <= slot_index < len(slots):
            slots[slot_index] = ""
    inj["upgrades"] = []
    return names


def add_prosthetic_upgrade(
    wb: dict, kind: str, mutation_index: int, upgrade_id: str, soldier_id: str | None = None
) -> tuple[bool, str]:
    """Fireheart's Prosthetic Upgrade table: buys one add-on for an already
    Animated-Prosthetic-fitted injury. Most take one of the entity's item
    slots (max one of each upgrade across wizard/apprentice/captain — Toe Ring
    and Potion Reservoir are the book's two named exceptions that don't)."""
    if "Fireheart" not in enabled_sources(wb):
        return False, "Fireheart is switched off; enable it under Additional Rules and Homerules first."
    if kind not in PROSTHETIC_ELIGIBLE_KINDS:
        return False, "Only a wizard, apprentice or captain can be fitted with a Prosthetic Upgrade."
    entity, _get_stat, _set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    injuries = entity.get("permanent_injuries") or []
    if not (0 <= mutation_index < len(injuries)):
        return False, "Permanent injury not found."
    inj = injuries[mutation_index]
    if not inj.get("prosthetic"):
        return False, "That injury needs an Animated Prosthetic fitted first."
    upgrade = PROSTHETIC_UPGRADE_BY_ID.get(upgrade_id)
    if upgrade is None:
        return False, "Unknown Prosthetic Upgrade."
    requires = upgrade["requires"]
    if requires != "any" and inj.get("id") not in requires:
        needed = " or ".join(PERMANENT_INJURY_BY_ID[i]["name"] for i in requires if i in PERMANENT_INJURY_BY_ID)
        return False, f"{upgrade['name']} needs {needed}, not {inj.get('name', 'this injury')}."
    if any(u.get("id") == upgrade_id for other in injuries for u in other.get("upgrades") or []):
        return False, f"{label} already has a {upgrade['name']}."
    slot_index = None
    if upgrade.get("takes_slot", True):
        slots = entity.get("item_slots") or []
        slot_index = next((i for i, v in enumerate(slots) if not v), None)
        if slot_index is None:
            return False, f"{label} has no free item slot for {upgrade['name']}."
        slots[slot_index] = f"{upgrade['name']} (Prosthetic Upgrade)"
    inj.setdefault("upgrades", []).append({
        "id": upgrade["id"],
        "name": upgrade["name"],
        "cost": upgrade["cost"],
        "slot_index": slot_index,
    })
    text = (
        f"{label[:1].upper() + label[1:]} fitted a {upgrade['name']} Prosthetic Upgrade "
        f"({upgrade['cost']}gc) to their {inj.get('name', 'prosthetic')}."
    )
    add_history(wb, text)
    return True, text


def remove_prosthetic_upgrade(
    wb: dict, kind: str, mutation_index: int, upgrade_index: int, soldier_id: str | None = None
) -> tuple[bool, str]:
    entity, _get_stat, _set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    injuries = entity.get("permanent_injuries") or []
    if not (0 <= mutation_index < len(injuries)):
        return False, "Permanent injury not found."
    inj = injuries[mutation_index]
    upgrades = inj.get("upgrades") or []
    if not (0 <= upgrade_index < len(upgrades)):
        return False, "Prosthetic Upgrade not found."
    up = upgrades.pop(upgrade_index)
    slot_index = up.get("slot_index")
    if slot_index is not None:
        slots = entity.get("item_slots") or []
        if 0 <= slot_index < len(slots):
            slots[slot_index] = ""
    text = f"Removed {label}'s {up.get('name', '?')} Prosthetic Upgrade."
    add_history(wb, text)
    return True, text


def add_wizard_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_id: str) -> tuple[bool, str]:
    return add_prosthetic_upgrade(wb, "wizard", mutation_index, upgrade_id)


def remove_wizard_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_index: int) -> tuple[bool, str]:
    return remove_prosthetic_upgrade(wb, "wizard", mutation_index, upgrade_index)


def add_apprentice_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_id: str) -> tuple[bool, str]:
    return add_prosthetic_upgrade(wb, "apprentice", mutation_index, upgrade_id)


def remove_apprentice_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_index: int) -> tuple[bool, str]:
    return remove_prosthetic_upgrade(wb, "apprentice", mutation_index, upgrade_index)


def add_captain_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_id: str) -> tuple[bool, str]:
    return add_prosthetic_upgrade(wb, "captain", mutation_index, upgrade_id)


def remove_captain_prosthetic_upgrade(wb: dict, mutation_index: int, upgrade_index: int) -> tuple[bool, str]:
    return remove_prosthetic_upgrade(wb, "captain", mutation_index, upgrade_index)


def add_soldier_permanent_injury(wb: dict, soldier_id: str, injury_id: str) -> tuple[bool, str]:
    hr = wb.setdefault("homerules", default_homerules())
    if not hr.get("soldier_permanent_injuries_enabled"):
        return False, (
            "Ordinary soldiers can't take permanent injuries by default — the Permanent "
            "Injury Table is written for the wizard/apprentice/captain's Survival Roll. "
            "Enable this under Homerules (Soldier Leveling) if your group plays it "
            "differently."
        )
    return add_permanent_injury(wb, "soldier", injury_id, soldier_id)


def remove_soldier_permanent_injury(wb: dict, soldier_id: str, index: int) -> tuple[bool, str]:
    return remove_permanent_injury(wb, "soldier", index, soldier_id)


def add_wizard_permanent_injury(wb: dict, injury_id: str) -> tuple[bool, str]:
    return add_permanent_injury(wb, "wizard", injury_id)


def remove_wizard_permanent_injury(wb: dict, index: int) -> tuple[bool, str]:
    return remove_permanent_injury(wb, "wizard", index)


def add_apprentice_permanent_injury(wb: dict, injury_id: str) -> tuple[bool, str]:
    return add_permanent_injury(wb, "apprentice", injury_id)


def remove_apprentice_permanent_injury(wb: dict, index: int) -> tuple[bool, str]:
    return remove_permanent_injury(wb, "apprentice", index)


def add_captain_permanent_injury(wb: dict, injury_id: str) -> tuple[bool, str]:
    return add_permanent_injury(wb, "captain", injury_id)


def remove_captain_permanent_injury(wb: dict, index: int) -> tuple[bool, str]:
    return remove_permanent_injury(wb, "captain", index)


def hire_apprentice(wb: dict, name: str = "", gender: str = "male") -> tuple[bool, str]:
    if wb.get("apprentice"):
        return False, "Warband already has an apprentice."
    wschool = (wb.get("wizard") or {}).get("school")
    if wschool == "Fire Giant":
        return False, "A Fire Giant Wizard has no apprentice (Blood Legacy)."
    if wschool == "Vampire":
        return False, "A Vampire Wizard has no apprentice (Blood Legacy)."
    if wschool == "Rangifer":
        return False, (
            "A Rangifer Shaman has no apprentice (Spellcaster Magazine) — rangifer "
            "children are invited to a gathering instead."
        )
    cost = expansions.apprentice_cost(wb)
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for an apprentice."
    wb["gold"] = int(wb["gold"]) - cost
    wizard_name = (wb.get("wizard") or {}).get("name", "Wizard")
    wb["apprentice"] = empty_apprentice(name or f"{wizard_name}'s Apprentice", gender)
    # What was actually paid, so the dismissal refund returns that and not the
    # current formula price — otherwise hiring at level 0 for 100gc, levelling
    # to 40 and dismissing would hand back 500gc, repeatably.
    wb["apprentice"]["cost_paid"] = cost
    sync_apprentice(wb)
    text = f"Hired apprentice for {cost} gc."
    wb.setdefault("history", []).append({"when": _now(), "text": text})
    return True, text


def apprentice_cost_paid(wb: dict) -> int:
    """What the current apprentice actually cost, for the dismissal refund.

    Apprentices hired before the price scaled (Core Rules p.103) carry no
    `cost_paid`, and every one of those was bought at the old flat price, so
    APPRENTICE_COST is the right fallback rather than the current formula.
    """
    ap = wb.get("apprentice") or {}
    return max(0, int(ap.get("cost_paid") or APPRENTICE_COST))


def dismiss_apprentice(wb: dict, refund: bool = False) -> tuple[bool, str]:
    if not wb.get("apprentice"):
        return False, "No apprentice to dismiss."
    if refund:
        paid = apprentice_cost_paid(wb)
        wb["gold"] = int(wb.get("gold", 0)) + paid
        text = f"Dismissed apprentice and refunded {paid} gc."
    else:
        text = "Dismissed apprentice (no refund)."
    _dismount_if_riding(wb, "apprentice")
    wb["apprentice"] = None
    wb.setdefault("history", []).append({"when": _now(), "text": text})
    return True, text


def set_wizard_reputation(wb: dict, key: str, held: bool) -> tuple[bool, str]:
    """Grant or withdraw a campaign reputation.

    Gated on the source book only when *granting* — a reputation already
    earned survives the book being switched off, which is almost always a
    misclick rather than a decision to give it back. Removing one never needs
    the book on, or a reputation earned under a since-disabled book could
    never be cleared.
    """
    info = expansions.REPUTATIONS.get(key)
    if info is None:
        return False, "Unknown reputation."
    wiz = wb.setdefault("wizard", {})
    held_now = expansions.wizard_reputations(wb)
    if held:
        if info["source"] not in enabled_sources(wb):
            return False, f"{info['name']} comes from {info['source']}; switch that book on first."
        if key in held_now:
            return False, f"{info['name']} is already recorded."
        wiz["reputations"] = [*held_now, key]
        text = f"Gained the reputation {info['name']}. {info['effects']}"
    else:
        if key not in held_now:
            return False, f"{info['name']} isn't recorded."
        wiz["reputations"] = [r for r in held_now if r != key]
        text = f"Lost the reputation {info['name']}."
    add_history(wb, text)
    return True, text


def apprentice_takes_over(wb: dict, keep_reputations: bool = False) -> tuple[bool, str]:
    """Core rules (p.103, "New Wizards"): what happens when the wizard dies.

    The book: if the wizard was level 5 or below, discard the whole warband
    and start over — nothing to do here but refuse, since there's no lesser
    state to fall back to. If level 6+, the apprentice may become the new
    wizard: move them to the wizard slot keeping their current stats, at the
    old wizard's level minus 6 (so a level 6 wizard's apprentice becomes
    level 0; a level 15 wizard's apprentice becomes level 9). The former
    wizard's own gear is lost; the new wizard (the former apprentice) keeps
    their own gear, mutations, and permanent injuries. The new wizard is
    "treated exactly like any other wizard" — no spells, no special state
    (Lich/Beastcrafter/Pact/Vampire all die with the old wizard), and may
    hire an apprentice of their own afterward.
    """
    ap = wb.get("apprentice")
    if not ap:
        return False, "No apprentice to take over — the book says to discard this warband and create a new one."
    wiz = wb.get("wizard") or {}
    old_level = int(wiz.get("level", 0))
    if old_level < 6:
        return False, (
            f"The wizard was only level {old_level} (level 5 or below) — the book says to discard this "
            "warband entirely and create a new one; the apprentice cannot take over."
        )
    new_level = old_level - 6
    per_level = expansions.xp_per_level(wb)
    # Before ap["stats"] is copied, so the new wizard doesn't keep the horse's
    # modifier; a mounted old wizard leaves no one in the saddle.
    _dismount_if_riding(wb, "apprentice")
    _dismount_if_riding(wb, "wizard")
    old_wizard_name = wiz.get("name") or "The wizard"
    new_wizard = {
        "name": ap.get("name") or f"{old_wizard_name}'s former apprentice",
        "school": wiz.get("school", "Elementalist"),
        "level": new_level,
        "xp": new_level * per_level,
        "stats": deepcopy(ap.get("stats") or APPRENTICE_BASE),
        "item_slots": normalize_item_slots(ap.get("item_slots") or [], expansions.wizard_item_slots(wb)),
        "has_dagger": ap.get("has_dagger", True),
        "spells": [],
        "mutations": deepcopy(ap.get("mutations") or []),
        "permanent_injuries": deepcopy(ap.get("permanent_injuries") or []),
        "notes": ap.get("notes", ""),
        "portrait": _move_portrait_to_role(wb.get("id") or "", ap.get("portrait"), "apprentice", "wizard"),
        "portrait_source_name": ap.get("portrait_source_name"),
        # Components are the apprentice's own gear. Capacity can't shrink: the
        # bags come along in item_slots, and the wizard draws on bags_bought
        # first (expansions.component_bag_credit()).
        "components": deepcopy(ap.get("components") or []),
        "level_history": [],
        "state": expansions.default_wizard_state(),
        # Whether a campaign reputation passes to the apprentice is a group
        # call the books don't settle — is it the warband's standing or the
        # dead wizard's? The promotion button asks, and defaults to losing it,
        # consistent with everything else wizard-specific dying with them.
        "reputations": deepcopy(expansions.wizard_reputations(wb)) if keep_reputations else [],
        "gender": ap.get("gender", "male"),
    }
    wb["wizard"] = new_wizard
    wb["apprentice"] = None
    text = (
        f"{old_wizard_name} died. {new_wizard['name']} takes over as the new wizard at level {new_level} "
        "(no spells known yet — the old wizard's spellbook and gear are lost)."
    )
    if new_wizard["reputations"]:
        kept = ", ".join(expansions.REPUTATIONS[r]["name"] for r in new_wizard["reputations"])
        text += f" Kept: {kept}."
    add_history(wb, text)
    return True, text


def _parse_stat_caps(form: "ImmutableMultiDict", prefix: str, current: dict) -> dict:
    """Parse the 4-stat {limit, unlimited} grid submitted as
    {prefix}_cap_{stat}_limit / {prefix}_cap_{stat}_unlimited."""
    caps = {}
    for stat in LEVELUP_STATS:
        cur = current.get(stat) or {"limit": 0, "unlimited": False}
        limit = int(form.get(f"{prefix}_cap_{stat}_limit") or cur.get("limit", 0))
        unlimited = form.get(f"{prefix}_cap_{stat}_unlimited") == "on"
        caps[stat] = {"limit": max(0, limit), "unlimited": unlimited}
    return caps


def _validate_tricks(tricks: list[str] | None, required: int) -> tuple[bool, str]:
    """Shared validation for the starting-trick picker used by hire_captain and
    promote_soldier_to_captain: no duplicates, all ids known, exact count."""
    tricks = tricks or []
    if len(set(tricks)) != len(tricks) or any(t not in CAPTAIN_TRICK_IDS for t in tricks):
        return False, "Invalid trick selection."
    if len(tricks) != required:
        return False, f"Pick exactly {required} tricks (got {len(tricks)})."
    return True, ""


def update_homerules(wb: dict, form: "ImmutableMultiDict") -> tuple[bool, str]:
    """Parse and apply the per-warband homerule settings form."""
    hr = wb.setdefault("homerules", default_homerules())
    # Read ahead of the dict literal below: Ragged Warbands' own campaign
    # rules require soldiers to be able to take permanent injuries (the
    # Random Recruit Status Table's "injury" result, and the wizard/
    # apprentice/captain-only Survival Roll extending to soldiers too), so
    # switching Ragged Warbands on forces that homerule on too — unlike the
    # reverted earlier attempt at this, it's the settings form's own
    # `disabled` attribute on that checkbox (see warband_view.html) doing
    # the forcing, not a value this function fights the player over: while
    # Ragged Warbands stays on the checkbox can't be unchecked at all, and
    # turning Ragged Warbands back off in the same save naturally lets
    # permanent injuries default back off too (a disabled control is never
    # part of the submitted form), rather than a checked box the player
    # never actually chose silently outliving the rule that forced it.
    ragged_warbands_enabled = form.get("ragged_warbands_enabled") == "on"
    try:
        new_hr = {
            "max_soldiers": max(1, int(form.get("max_soldiers") or hr.get("max_soldiers", MAX_SOLDIERS))),
            "max_specialists": max(
                0, int(form.get("max_specialists") or hr.get("max_specialists", MAX_SPECIALISTS))
            ),
            "captain_mode": (
                form.get("captain_mode")
                if form.get("captain_mode") in CAPTAIN_MODE_OPTIONS
                else hr["captain_mode"]
            ),
            "captain_hiring_cost": int(form.get("captain_hiring_cost") or hr["captain_hiring_cost"]),
            "captain_item_slots": int(form.get("captain_item_slots") or hr["captain_item_slots"]),
            "captain_base_stats": {
                "move": int(form.get("captain_base_move") or hr["captain_base_stats"]["move"]),
                "fight": int(form.get("captain_base_fight") or hr["captain_base_stats"]["fight"]),
                "shoot": int(form.get("captain_base_shoot") or hr["captain_base_stats"]["shoot"]),
                "armour": int(form.get("captain_base_armour") or hr["captain_base_stats"]["armour"]),
                "will": int(form.get("captain_base_will") or hr["captain_base_stats"]["will"]),
                "health": int(form.get("captain_base_health") or hr["captain_base_stats"]["health"]),
            },
            "captain_bonus_choice_enabled": form.get("captain_bonus_choice_enabled") == "on",
            "captain_stat_caps": _parse_stat_caps(form, "captain", hr["captain_stat_caps"]),
            "captain_stat_absolute_limits": {
                stat: int(
                    form.get(f"captain_absolute_limit_{stat}")
                    or hr.get("captain_stat_absolute_limits", CAPTAIN_STAT_ABSOLUTE_LIMITS)[stat]
                )
                for stat in ("move", "fight", "shoot", "will", "health")
            },
            "captain_max_level": int(form.get("captain_max_level") or hr["captain_max_level"]),
            "captain_mind_control": (
                form.get("captain_mind_control")
                if form.get("captain_mind_control") in CAPTAIN_MIND_CONTROL_OPTIONS
                else hr["captain_mind_control"]
            ),
            "captain_starting_tricks": int(
                form.get("captain_starting_tricks") or hr["captain_starting_tricks"]
            ),
            "soldier_leveling_enabled": form.get("soldier_leveling_enabled") == "on",
            "soldier_leveling_animal_companions": form.get("soldier_leveling_animal_companions") == "on",
            "soldier_leveling_constructs": form.get("soldier_leveling_constructs") == "on",
            # Forced on whenever Ragged Warbands is — see the comment above
            # this function for why, and how this avoids the earlier
            # reverted attempt's "checkbox silently reverts on every save"
            # problem.
            "soldier_permanent_injuries_enabled": (
                form.get("soldier_permanent_injuries_enabled") == "on" or ragged_warbands_enabled
            ),
            "soldier_normal_gear_enabled": form.get("soldier_normal_gear_enabled") == "on",
            "creature_item_slot_enabled": form.get("creature_item_slot_enabled") == "on",
            "free_dagger_enabled": form.get("free_dagger_enabled") == "on",
            "disable_app_mechanics_enabled": form.get("disable_app_mechanics_enabled") == "on",
            "soldier_max_levels": int(form.get("soldier_max_levels") or hr["soldier_max_levels"]),
            "soldier_stat_caps": _parse_stat_caps(form, "soldier", hr["soldier_stat_caps"]),
            "promote_captain_cost": int(
                form.get("promote_captain_cost") or hr["promote_captain_cost"]
            ),
            "promote_captain_bonus": {
                stat: int(form.get(f"promote_bonus_{stat}") or hr["promote_captain_bonus"][stat])
                for stat in LEVELUP_STATS
            },
            "promote_captain_bonus_choice_enabled": (
                form.get("promote_captain_bonus_choice_enabled") == "on"
            ),
            "promote_captain_item_slots": int(
                form.get("promote_captain_item_slots") or hr["promote_captain_item_slots"]
            ),
            "promote_captain_tricks": int(
                form.get("promote_captain_tricks")
                or hr.get("promote_captain_tricks", PROMOTE_CAPTAIN_TRICKS)
            ),
            "promote_captain_specialist_only": form.get("promote_captain_specialist_only") == "on",
            "enabled_sources": {
                book: form.get(f"source_enabled_{slug}") == "on"
                for slug, book in SOURCE_BOOK_BY_SLUG.items()
            },
            "giant_blooded_enabled": form.get("giant_blooded_enabled") == "on",
            **{f"as_{rid}": form.get(f"as_{rid}") == "on" for rid in SPELLCRAFT_RULE_IDS},
            "ragged_warbands_enabled": ragged_warbands_enabled,
            "monster_hunting_enabled": form.get("monster_hunting_enabled") == "on",
            "monster_hunting_edition1_loot_gold": (
                form.get("monster_hunting_edition1_loot_gold") == "on"
            ),
            "wildwoods_supplies_enabled": form.get("wildwoods_supplies_enabled") == "on",
            "edition2_soldier_costs": form.get("edition2_soldier_costs") == "on",
            "school_relations_symmetric": form.get("school_relations_symmetric") == "on",
            # Not a field on the homerules form any more — its checkbox moved to
            # the top of the Shop card, which is what it actually switches. Read
            # the stored value back rather than the absent field, or every save
            # of this panel would quietly turn the Black Market off.
            "black_market_enabled": bool(hr.get("black_market_enabled")),
            # Same reason, same card. Defaults on for a warband saved before
            # this setting existed.
            "shop_core_spells_only": bool(hr.get("shop_core_spells_only", True)),
            "spellcaster_magazine_legendary_soldiers": (
                form.get("spellcaster_magazine_legendary_soldiers") == "on"
            ),
            "dire_hound_counts_as_hound": form.get("dire_hound_counts_as_hound") == "on",
            "firearms_rules_enabled": form.get("firearms_rules_enabled") == "on",
            "knightly_orders_enabled": form.get("knightly_orders_enabled") == "on",
            "javelin_enabled": form.get("javelin_enabled") == "on",
            "throwing_knife_enabled": form.get("throwing_knife_enabled") == "on",
            "bladed_staff_enabled": form.get("bladed_staff_enabled") == "on",
            "bladed_staff_two_slots": form.get("bladed_staff_slots") != "1",
            "hlw_specialist_allowance": form.get("hlw_specialist_allowance") == "on",
            "hlw_item_slots": form.get("hlw_item_slots") == "on",
            "hlw_max_health": form.get("hlw_max_health") == "on",
            "hlw_casting_min": form.get("hlw_casting_min") == "on",
            "hlw_alt_xp": form.get("hlw_alt_xp") == "on",
            "wizard_level_cap": {
                "limit": max(
                    0,
                    int(
                        form.get("wizard_level_cap_limit")
                        or hr.get("wizard_level_cap", {}).get("limit", MAX_WIZARD_LEVEL)
                    ),
                ),
                "unlimited": form.get("wizard_level_cap_unlimited") == "on",
            },
            "wizard_stat_limits": {
                stat: max(
                    1,
                    int(
                        form.get(f"wizard_max_{stat}")
                        or hr.get("wizard_stat_limits", WIZARD_STAT_LIMITS_DEFAULT)[stat]
                    ),
                )
                for stat in ("fight", "shoot", "will", "health")
            },
            "wizard_min_casting_number": max(
                1,
                int(
                    form.get("wizard_min_casting_number")
                    or hr.get("wizard_min_casting_number", WIZARD_MIN_CASTING_NUMBER_DEFAULT)
                ),
            ),
        }
    except (TypeError, ValueError):
        return False, "Invalid homerule value."
    if new_hr["captain_item_slots"] < 1:
        return False, "Captain item slots must be at least 1."
    if new_hr["promote_captain_item_slots"] < 1:
        return False, "Promoted captain item slots must be at least 1."
    if new_hr["soldier_max_levels"] < 0:
        return False, "Soldier max levels cannot be negative."
    if new_hr["captain_max_level"] < 0:
        return False, "Captain max level cannot be negative."
    if new_hr["captain_starting_tricks"] < 0:
        return False, "Captain starting tricks cannot be negative."
    if new_hr["captain_starting_tricks"] > len(CAPTAIN_TRICKS):
        return False, f"Captain starting tricks cannot exceed {len(CAPTAIN_TRICKS)} (the number of known tricks)."
    if new_hr["promote_captain_tricks"] < 0:
        return False, "Tricks on promotion cannot be negative."
    if new_hr["promote_captain_tricks"] > len(CAPTAIN_TRICKS):
        return False, f"Tricks on promotion cannot exceed {len(CAPTAIN_TRICKS)} (the number of known tricks)."
    # Merge onto defaults + existing values so any homerule key not (yet) handled
    # by the literal above — e.g. one added after this warband was created —
    # survives the save instead of being silently dropped.
    symmetry_changed = school_symmetry(wb) != new_hr["school_relations_symmetric"]
    wb["homerules"] = {**default_homerules(), **hr, **new_hr}
    # World-level rule: every wizard in it uses the same relation table, so a
    # flip recalculates the known spells' Casting Numbers rather than leaving
    # the old ones standing (the apprentice derives hers from the wizard's).
    if symmetry_changed:
        recompute_spell_cns(wb)
    if wb.get("captain"):
        cap = wb["captain"]
        n = (
            new_hr["promote_captain_item_slots"]
            if cap.get("origin") == "promoted"
            else new_hr["captain_item_slots"]
        )
        cap["item_slots"] = normalize_item_slots(cap.get("item_slots"), n)
    add_history(wb, "Updated homerule settings.")
    return True, "Homerules saved."


def hire_captain(
    wb: dict,
    name: str = "",
    extra_stat: str | None = None,
    tricks: list[str] | None = None,
    gender: str = "male",
) -> tuple[bool, str]:
    hr = wb.setdefault("homerules", default_homerules())
    if hr.get("captain_mode") not in ("hire", "both"):
        return False, "Hiring a captain is not enabled for this warband (see Homerules)."
    if "The Frostgrave Folio" not in enabled_sources(wb):
        return False, "The Captain is from The Frostgrave Folio; enable that source under Additional Rules and Homerules first."
    if wb.get("captain"):
        return False, "Warband already has a captain."
    n_tricks = int(hr.get("captain_starting_tricks", CAPTAIN_STARTING_TRICKS))
    ok, msg = _validate_tricks(tricks, n_tricks)
    if not ok:
        return False, msg
    # A Captain always occupies a soldier slot, same as any specialist soldier
    # would — check before adding one (wb has no captain yet at this point,
    # so these counts are the pre-hire baseline). Which *other* cap applies
    # depends on Legendary Soldiers: off, a Captain is an ordinary specialist;
    # on, the book makes the Captain a Legendary Soldier instead (see
    # expansions.legendary_soldiers_enabled()), governed by that limit.
    soldier_cap = expansions.max_soldiers(wb)
    if soldier_count(wb) >= soldier_cap:
        return False, f"Soldier limit reached ({soldier_cap})."
    if expansions.legendary_soldiers_enabled(wb):
        leg_cap = expansions.max_legendary_soldiers(wb)
        if legendary_soldier_count(wb) >= leg_cap:
            return False, (
                f"A Captain is a Legendary Soldier (Spellcaster Magazine, Issue 4) — limit reached "
                f"({leg_cap} at wizard level {expansions.wizard_level(wb)}) — level up to hire more."
            )
    else:
        spec_cap = expansions.max_specialists(wb)
        if specialist_count(wb) >= spec_cap:
            return False, f"Specialist limit reached ({spec_cap})."
    cost = int(hr.get("captain_hiring_cost", CAPTAIN_HIRING_COST))
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for a captain."
    wb["gold"] = int(wb["gold"]) - cost
    cap = empty_captain(name or _random_captain_name(gender), hr, gender=gender)
    cap["known_tricks"] = list(tricks or [])
    if hr.get("captain_bonus_choice_enabled") and extra_stat in CAPTAIN_BONUS_STATS:
        limits = hr.get("captain_stat_absolute_limits") or CAPTAIN_STAT_ABSOLUTE_LIMITS
        current = int(cap["stats"].get(extra_stat, 0))
        limit = limits.get(extra_stat)
        if limit is None or current < limit:
            cap["stats"][extra_stat] = _apply_stat_absolute_limit(current, bonus_choice_amount(extra_stat), limit)
            cap["bonus_extra_stat"] = extra_stat
    wb["captain"] = cap
    text = f"Hired captain for {cost} gc (starting equipment free)."
    add_history(wb, text)
    return True, text


def dismiss_captain(wb: dict, refund: bool = False) -> tuple[bool, str]:
    cap = wb.get("captain")
    if not cap:
        return False, "No captain to dismiss."
    hr = wb.setdefault("homerules", default_homerules())
    if cap.get("origin") == "promoted":
        cost = int(hr.get("promote_captain_cost", PROMOTE_CAPTAIN_COST))
    else:
        cost = int(hr.get("captain_hiring_cost", CAPTAIN_HIRING_COST))
    if refund:
        wb["gold"] = int(wb.get("gold", 0)) + cost
        text = f"Dismissed captain and refunded {cost} gc."
    else:
        text = "Dismissed captain (no refund)."
    _dismount_if_riding(wb, "captain")
    wb["captain"] = None
    add_history(wb, text)
    return True, text


def _apply_xp_delta(
    entity: dict,
    amount: int,
    reverse_one_level,
    overall_max: int | None,
    label: str,
    per_level: int = XP_PER_LEVEL,
    xp_level_cap: int = MAX_WIZARD_LEVEL,
) -> tuple[bool, str]:
    """Shared XP add/remove logic for Wizard, Captain, and Soldier. A negative amount
    removes XP (clamped so the total never drops below 0). If that leaves the recorded
    level higher than what the new XP total actually earns, auto-reverses the most
    recent level-up(s) — via `reverse_one_level` (each call also logs its own history
    entry) — until the level catches back up.

    `per_level` is the XP a level costs; only the wizard ever varies it (a Lich
    levels at 150 instead of 100). Captains and soldiers keep the default.
    `xp_level_cap` is the level ceiling XP alone can earn — separate from
    `overall_max`, which additionally clamps for Captain/Soldier's own max-level
    homerule. Only the wizard ever raises this (Blood Legacy's High-Level
    Wizards rules reference levels past the normal ceiling)."""
    if amount == 0:
        return False, "Enter a non-zero XP amount."
    old_xp = int(entity.get("xp", 0))
    new_xp = max(0, old_xp + amount)
    entity["xp"] = new_xp
    actual = new_xp - old_xp
    sign = "+" if actual >= 0 else ""
    msg = f"{label} {sign}{actual} XP (total {new_xp})."

    earned = level_from_xp(new_xp, per_level, xp_level_cap)
    if overall_max is not None:
        earned = min(earned, overall_max)
    lost = 0
    while int(entity.get("level", 0)) > earned:
        ok, _ = reverse_one_level()
        if not ok:
            break
        lost += 1
    if lost:
        msg += f" Lost {lost} level-up{'s' if lost != 1 else ''} (now level {entity.get('level', 0)})."
    return True, msg


def _pending_level_check(
    entity: dict,
    overall_max: int | None,
    label: str,
    per_level: int = XP_PER_LEVEL,
    xp_level_cap: int = MAX_WIZARD_LEVEL,
) -> tuple[bool, str]:
    """Shared earned-XP / max-level guard for any level-up spend (stat or trick).

    `xp_level_cap` mirrors the same parameter on `_apply_xp_delta` — the level
    ceiling XP alone can earn — and must be passed through by any caller that
    doesn't also rely on `overall_max` to mask it (see G7)."""
    xp = int(entity.get("xp", 0))
    level = int(entity.get("level", 0))
    earned = level_from_xp(xp, per_level, xp_level_cap)
    if level >= earned:
        return False, f"No pending level-ups (level {level}, XP {xp}). Earn more XP first."
    if overall_max is not None and level >= overall_max:
        return False, f"{label} has reached the max level ({overall_max})."
    return True, ""


def _apply_stat_absolute_limit(current: int, bonus: int, limit: int | None) -> int:
    """Add `bonus` to `current`, clamped so the result never exceeds `limit`. If
    `current` is already at or over the limit, the bonus contributes nothing —
    an existing higher value (e.g. from a promoted soldier's own prior leveling,
    or the class base stats) is never reduced, only further increases blocked."""
    if limit is None:
        return current + bonus
    if current >= limit:
        return current
    return min(current + bonus, limit)


def _spend_stat_level_up(
    entity: dict,
    choice: str,
    stat_caps: dict,
    overall_max: int | None,
    get_stat,
    set_stat,
    label: str,
) -> tuple[bool, str]:
    """Shared flat-XP level-up spend logic for Captain and Soldier (identical mechanics;
    the Wizard keeps its own bespoke apply_level_up because of spell choices).

    Passes `overall_max` through as `_pending_level_check`'s `xp_level_cap` too —
    Captain/Soldier have no separate XP-earned ceiling the way the Wizard does
    (Blood Legacy's High-Level Wizards), so their own max-level homerule IS the
    ceiling XP alone can earn. Without this, a `captain_max_level`/
    `soldier_max_levels` raised above the MAX_WIZARD_LEVEL default was silently
    capped there anyway, since that default was `_pending_level_check`'s
    unraised `xp_level_cap`."""
    xp_cap = overall_max if overall_max is not None else MAX_WIZARD_LEVEL
    ok, msg = _pending_level_check(entity, overall_max, label, xp_level_cap=xp_cap)
    if not ok:
        return False, msg
    level = int(entity.get("level", 0))
    if choice not in LEVELUP_STATS:
        return False, "Invalid level-up choice."
    cap = stat_caps.get(choice) or {"limit": 0, "unlimited": False}
    counts = entity.setdefault("levelup_counts", {s: 0 for s in LEVELUP_STATS})
    counts.setdefault(choice, 0)
    if not cap.get("unlimited") and counts[choice] >= int(cap.get("limit", 0)):
        return False, f"{label} has reached the level-up limit for {choice.capitalize()}."
    set_stat(choice, get_stat(choice) + 1)
    counts[choice] += 1
    entity["level"] = level + 1
    entity.setdefault("level_history", []).append(
        {"level": level + 1, "choice": choice, "detail": f"+1 {choice.capitalize()}", "when": _now()}
    )
    return True, f"{label} +1 {choice.capitalize()} (level {level + 1})."


def _reverse_last_stat_level_up(entity: dict, get_stat, set_stat, label: str) -> tuple[bool, str]:
    history = entity.setdefault("level_history", [])
    if not history:
        return False, f"No {label} level-ups to reverse."
    entry = history.pop()
    choice = entry.get("choice")
    if choice not in LEVELUP_STATS:
        history.append(entry)
        return False, f"Cannot reverse unknown {label} level-up."
    set_stat(choice, get_stat(choice) - 1)
    counts = entity.setdefault("levelup_counts", {s: 0 for s in LEVELUP_STATS})
    counts[choice] = max(0, int(counts.get(choice, 0)) - 1)
    entity["level"] = max(0, int(entity.get("level", 1)) - 1)
    return True, f"Reversed {label} level-up: {entry.get('detail', choice)}."


def apply_captain_level_up(wb: dict, choice: str) -> tuple[bool, str]:
    """Spend one pending captain level-up (flat 100 XP/level, same as the wizard);
    per-stat caps are homerule-editable (limit + unlimited toggle)."""
    cap = wb.get("captain")
    if not cap:
        return False, "No captain hired."
    hr = wb.setdefault("homerules", default_homerules())
    ok, msg = _spend_stat_level_up(
        cap,
        choice,
        hr.get("captain_stat_caps") or CAPTAIN_STAT_CAPS,
        int(hr.get("captain_max_level", CAPTAIN_MAX_LEVEL)),
        get_stat=lambda s: int(cap["stats"].get(s, 0)),
        set_stat=lambda s, v: cap["stats"].__setitem__(s, v),
        label="Captain",
    )
    if ok:
        add_history(wb, msg)
    return ok, msg


def apply_captain_trick(wb: dict, trick_id: str) -> tuple[bool, str]:
    """Spend one pending captain level-up on learning a new trick instead of a stat
    point (FG1E Sellswords p.21: "he may select a new trick... he does not already
    have"). Purely descriptive — not mechanically simulated, same as Mind Control."""
    cap = wb.get("captain")
    if not cap:
        return False, "No captain hired."
    if trick_id not in CAPTAIN_TRICK_IDS:
        return False, "Invalid trick."
    hr = wb.setdefault("homerules", default_homerules())
    captain_max = int(hr.get("captain_max_level", CAPTAIN_MAX_LEVEL))
    ok, msg = _pending_level_check(cap, captain_max, "Captain", xp_level_cap=captain_max)
    if not ok:
        return False, msg
    known = cap.setdefault("known_tricks", [])
    if trick_id in known:
        return False, "Captain already knows this trick."
    level = int(cap.get("level", 0))
    known.append(trick_id)
    cap["level"] = level + 1
    name = CAPTAIN_TRICK_BY_ID[trick_id]["name"]
    cap.setdefault("level_history", []).append(
        {"level": level + 1, "choice": "trick", "trick_id": trick_id, "detail": f"New trick: {name}", "when": _now()}
    )
    text = f"Captain learned a new trick: {name} (level {level + 1})."
    add_history(wb, text)
    return True, text


def reverse_last_captain_level_up(wb: dict) -> tuple[bool, str]:
    cap = wb.get("captain")
    if not cap:
        return False, "No captain hired."
    history = cap.get("level_history") or []
    if history and history[-1].get("choice") == "trick":
        entry = history.pop()
        trick_id = entry.get("trick_id")
        known = cap.setdefault("known_tricks", [])
        if trick_id in known:
            known.remove(trick_id)
        cap["level"] = max(0, int(cap.get("level", 1)) - 1)
        msg = f"Reversed captain level-up: {entry.get('detail', trick_id)}."
        add_history(wb, msg)
        return True, msg
    ok, msg = _reverse_last_stat_level_up(
        cap,
        get_stat=lambda s: int(cap["stats"].get(s, 0)),
        set_stat=lambda s, v: cap["stats"].__setitem__(s, v),
        label="captain",
    )
    if ok:
        add_history(wb, msg)
    return ok, msg


def add_captain_xp(wb: dict, amount: int) -> tuple[bool, str]:
    cap = wb.get("captain")
    if not cap:
        return False, "No captain hired."
    hr = wb.setdefault("homerules", default_homerules())
    overall_max = int(hr.get("captain_max_level", CAPTAIN_MAX_LEVEL))
    ok, msg = _apply_xp_delta(
        cap, amount, lambda: reverse_last_captain_level_up(wb), overall_max, "Captain",
        xp_level_cap=overall_max,
    )
    if ok:
        add_history(wb, msg)
    return ok, msg


def _promotion_blocked_reason(type_key: str) -> str | None:
    """None if this soldier type may be promoted to Captain, else the reason
    it can't be — temporary members, Animal Companions, and any other
    spell-summoned/magical creature (constructs, Demonic Servant, ...) are
    never eligible, regardless of stats or specialist status."""
    info = SOLDIERS.get(type_key, {}) or {}
    if info.get("temporary"):
        return "Temporary members (raised/summoned for one game) can't be promoted to Captain."
    if type_key in animal_companion_type_keys():
        return "Animal Companions can't be promoted to Captain."
    # construct_hound is bought outright rather than summoned, but it's the
    # same creature as construct_hound_summoned — gating by acquisition path
    # would let one instance of "Construct Hound" promote and not the other.
    if type_key in construct_type_keys() or type_key in ("construct_hound", "war_hound"):
        return "Constructs and war hounds can't be promoted to Captain."
    if info.get("requires_spell"):
        return "Summoned creatures can't be promoted to Captain."
    return None


def promote_soldier_to_captain(
    wb: dict,
    soldier_id: str,
    extra_stat: str | None = None,
    tricks: list[str] | None = None,
) -> tuple[bool, str]:
    """Convert an active soldier into the warband's Captain (mutually exclusive with
    hiring — only one captain slot exists at a time)."""
    hr = wb.setdefault("homerules", default_homerules())
    if hr.get("captain_mode") not in ("promote", "both"):
        return False, "Promoting a captain is not enabled for this warband (see Homerules)."
    if "The Frostgrave Folio" not in enabled_sources(wb):
        return False, "The Captain is from The Frostgrave Folio; enable that source under Additional Rules and Homerules first."
    if wb.get("captain"):
        return False, "Warband already has a captain."
    # Promotion has its own trick allowance, separate from hiring's.
    n_tricks = int(hr.get("promote_captain_tricks", PROMOTE_CAPTAIN_TRICKS))
    ok, msg = _validate_tricks(tricks, n_tricks)
    if not ok:
        return False, msg
    soldiers = wb.get("soldiers") or []
    soldier = None
    idx = None
    for i, s in enumerate(soldiers):
        if s.get("id") == soldier_id:
            soldier, idx = s, i
            break
    if soldier is None:
        return False, "Soldier not found."
    if soldier.get("status") != "active":
        return False, "Only an active soldier can be promoted."
    blocked = _promotion_blocked_reason(soldier.get("type_key", ""))
    if blocked:
        return False, blocked
    if hr.get("promote_captain_specialist_only") and not _soldier_is_specialist(wb, soldier):
        return False, "Only specialists may be promoted to Captain (see Homerules)."
    cost = int(hr.get("promote_captain_cost", PROMOTE_CAPTAIN_COST))
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc to promote a captain."

    info = get_soldier(soldier.get("type_key", ""), wb) or {}
    # The promoted soldier leaves the roster (a wash on the soldier-count cap —
    # one member out, the Captain in). Which cap the new Captain is checked
    # against depends on Legendary Soldiers, same as hire_captain(): off, a
    # Captain always counts as a specialist regardless of what they were
    # promoted from, so promoting a non-specialist can still push the
    # specialist count over the cap; on, the Captain is a Legendary Soldier
    # instead (see expansions.legendary_soldiers_enabled()).
    if expansions.legendary_soldiers_enabled(wb):
        leg_cap = expansions.max_legendary_soldiers(wb)
        if legendary_soldier_count(wb) >= leg_cap:
            return False, (
                f"A Captain is a Legendary Soldier (Spellcaster Magazine, Issue 4) — limit reached "
                f"({leg_cap} at wizard level {expansions.wizard_level(wb)}) — level up to hire more."
            )
    else:
        spec_cap = expansions.max_specialists(wb)
        if not _soldier_is_specialist(wb, soldier) and specialist_count(wb) >= spec_cap:
            return False, f"Specialist limit reached ({spec_cap})."
    _dismount_if_riding(wb, "soldier", soldier_id)
    # Soldiers don't normally persist move/armour at all (they're read from the
    # catalog at display time) until a mutation writes them — so all six stats
    # must fall back to the catalog the same way, or mutation-driven move/armour
    # changes are silently discarded on promotion while fight/shoot/will/health
    # changes are kept (G2).
    stats = {
        "move": int(soldier.get("move", info.get("move", 0)) or 0),
        "fight": int(soldier.get("fight", info.get("fight", 0)) or 0),
        "shoot": int(soldier.get("shoot", info.get("shoot", 0)) or 0),
        "armour": int(soldier.get("armour", info.get("armour", 0)) or 0),
        "will": int(soldier.get("will", info.get("will", 0)) or 0),
        "health": int(soldier.get("health", info.get("health", 0)) or 0),
    }
    # The promotion bonus package is always applied in full — it's defined by
    # the homerule, not a per-promotion player choice. Only the optional extra
    # +1 (gated by promote_captain_bonus_choice_enabled) is player-selectable.
    # Both are capped by the absolute stat limits, fixed bonus first, then the
    # chosen +1 — a stat already at/over its limit (e.g. from the soldier's own
    # prior leveling) keeps its higher value rather than being reduced.
    limits = hr.get("captain_stat_absolute_limits") or CAPTAIN_STAT_ABSOLUTE_LIMITS
    bonus = hr.get("promote_captain_bonus") or PROMOTE_CAPTAIN_BONUS
    for stat in LEVELUP_STATS:
        stats[stat] = _apply_stat_absolute_limit(stats.get(stat, 0), int(bonus.get(stat, 0)), limits.get(stat))
    applied_extra_stat = None
    if hr.get("promote_captain_bonus_choice_enabled") and extra_stat in CAPTAIN_BONUS_STATS:
        current = stats.get(extra_stat, 0)
        limit = limits.get(extra_stat)
        if limit is None or current < limit:
            stats[extra_stat] = _apply_stat_absolute_limit(current, bonus_choice_amount(extra_stat), limit)
            applied_extra_stat = extra_stat

    wb["gold"] = int(wb.get("gold", 0)) - cost
    n = int(hr.get("promote_captain_item_slots", PROMOTE_CAPTAIN_ITEM_SLOTS))
    name = soldier.get("name", "Captain")
    cap = {
        "name": name,
        "stats": stats,
        "bonus_extra_stat": applied_extra_stat,
        # Same default starting gear a hired captain gets (empty_captain()) —
        # a promoted soldier's own equipment doesn't carry over; the roster
        # slot it vacated is what gets refunded/removed, not its gear.
        "item_slots": _default_item_slots(CAPTAIN_DEFAULT_GEAR, n),
        "has_dagger": True,
        "notes": soldier.get("notes", ""),
        "portrait": soldier.get("portrait"),
        "portrait_source_name": soldier.get("portrait_source_name"),
        # Kept so a promoted captain who never uploaded a picture keeps showing
        # the default artwork of the soldier type they were promoted from.
        "type_key": soldier.get("type_key"),
        "xp": 0,
        "level": 0,
        "levelup_counts": {s: 0 for s in LEVELUP_STATS},
        "level_history": [],
        "origin": "promoted",
        "known_tricks": list(tricks or []),
        # Carried over rather than reset (G2) — a mutated soldier's grave
        # mutations, and the audit trail (stat_backup) needed to remove them
        # later, shouldn't vanish just because they were promoted. Permanent
        # injuries are real ongoing character history for the same reason.
        "mutations": deepcopy(soldier.get("mutations") or []),
        "permanent_injuries": deepcopy(soldier.get("permanent_injuries") or []),
    }
    wb["captain"] = cap
    soldiers.pop(idx)
    wb["soldiers"] = soldiers
    text = (
        f"Promoted {name} to Captain for {cost} gc "
        "(prior soldier XP/levels are folded into the new base stats, not carried as banked XP)."
    )
    add_history(wb, text)
    return True, text


def _soldier_leveling_blocked(hr: dict, type_key: str) -> str | None:
    """Reason a summoned creature can't level, or None if it's allowed to."""
    if type_key in animal_companion_type_keys() and not hr.get("soldier_leveling_animal_companions"):
        return "Animal companions can't level up for this warband (see Homerules)."
    if type_key in construct_type_keys() and not hr.get("soldier_leveling_constructs"):
        return "Constructs can't level up for this warband (see Homerules)."
    return None


def apply_soldier_level_up(wb: dict, soldier_id: str, choice: str) -> tuple[bool, str]:
    """Spend one pending soldier level-up. Requires the Soldier Leveling homerule."""
    hr = wb.setdefault("homerules", default_homerules())
    if not hr.get("soldier_leveling_enabled"):
        return False, "Soldier Leveling is not enabled for this warband (see Homerules)."
    for s in wb.get("soldiers") or []:
        if s.get("id") == soldier_id:
            blocked = _soldier_leveling_blocked(hr, s.get("type_key", ""))
            if blocked:
                return False, blocked
            ok, msg = _spend_stat_level_up(
                s,
                choice,
                hr.get("soldier_stat_caps") or SOLDIER_STAT_CAPS,
                int(hr.get("soldier_max_levels", SOLDIER_MAX_LEVELS)),
                get_stat=lambda st: int(s.get(st, 0) or 0),
                set_stat=lambda st, v: s.__setitem__(st, v),
                label=s.get("name", "Soldier"),
            )
            if ok:
                add_history(wb, msg)
            return ok, msg
    return False, "Soldier not found."


def reverse_last_soldier_level_up(wb: dict, soldier_id: str) -> tuple[bool, str]:
    for s in wb.get("soldiers") or []:
        if s.get("id") == soldier_id:
            ok, msg = _reverse_last_stat_level_up(
                s,
                get_stat=lambda st: int(s.get(st, 0) or 0),
                set_stat=lambda st, v: s.__setitem__(st, v),
                label=s.get("name", "Soldier"),
            )
            if ok:
                add_history(wb, msg)
            return ok, msg
    return False, "Soldier not found."


def apply_animal_companion_crit_bonus(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """One-time +1 Health for an Animal Companion whose casting roll was a
    critical success (Spellcaster Magazine's Casting Roll Criticals) but whose
    player picked the normal +1 Health option rather than the White Gorilla."""
    for s in wb.get("soldiers") or []:
        if s.get("id") == soldier_id:
            if s.get("type_key") not in animal_companion_type_keys():
                return False, "Only an Animal Companion can take this bonus."
            if s.get("crit_health_bonus"):
                return False, f"{s.get('name', 'This companion')} already took its critical-success Health bonus."
            info = get_soldier(s.get("type_key", "")) or {}
            s["health"] = int(s.get("health", info.get("health", 0)) or 0) + 1
            s["crit_health_bonus"] = True
            text = f"{s.get('name', 'Companion')} summoned with a critical success: +1 Health."
            add_history(wb, text)
            return True, text
    return False, "Soldier not found."


def add_soldier_xp(wb: dict, soldier_id: str, amount: int) -> tuple[bool, str]:
    hr = wb.setdefault("homerules", default_homerules())
    overall_max = int(hr.get("soldier_max_levels", SOLDIER_MAX_LEVELS))
    for s in wb.get("soldiers") or []:
        if s.get("id") == soldier_id:
            ok, msg = _apply_xp_delta(
                s,
                amount,
                lambda: reverse_last_soldier_level_up(wb, soldier_id),
                overall_max,
                s.get("name", "Soldier"),
                xp_level_cap=overall_max,
            )
            if ok:
                add_history(wb, msg)
            return ok, msg
    return False, "Soldier not found."


def adjust_gold(wb: dict, delta: int, reason: str = "") -> None:
    wb["gold"] = int(wb.get("gold", 0)) + int(delta)
    sign = "+" if delta >= 0 else ""
    text = f"Gold {sign}{delta} gc (now {wb['gold']})"
    if reason:
        text += f" — {reason}"
    wb.setdefault("history", []).append({"when": _now(), "text": text})


def add_history(wb: dict, text: str) -> None:
    wb.setdefault("history", []).append({"when": _now(), "text": text.strip()})


def add_vault_item(wb: dict, name: str, notes: str = "", source: str = "loot") -> None:
    name = name.strip()
    if not name:
        return
    wb.setdefault("vault_items", []).append(
        {"id": uuid.uuid4().hex[:8], "name": name, "notes": notes.strip(), "source": source}
    )


def buy_standard_item(wb: dict, item_name: str) -> tuple[bool, str]:
    """Buys a costed standard item — the black-powder firearms — into the
    vault, same slot the After-the-Game loot picker fills. Ordinary starting
    gear (dagger, bow, armour, ...) has no cost and is never bought this way
    — it stays free to pick straight into an item slot. Firearm upgrades
    aren't bought standalone either — see upgrade_firearm() — since they
    only mean anything applied to an owned gun. The Spell Component Bag also
    has a `cost` (so it's excluded from the free-starting-gear picker too)
    but is bought through its own panel/cap instead — see
    buy_component_bag(). Once bought, the item-slot picker offers exactly as
    many copies as the vault holds (see expansions.equipped_item_holders())."""
    catalog = {it["name"]: it for it in game_content.load_standard_items()}
    info = catalog.get(item_name)
    if not info or "cost" not in info:
        return False, "Not a purchasable item."
    if info.get("compatible_bases"):
        return False, "Firearm upgrades are commissioned onto an owned firearm below, not bought alone."
    if item_name == SPELL_COMPONENT_BAG_NAME:
        return False, "Spell Component Bags are bought from the Spell & potion components panel instead."
    hr = wb.get("homerules") or {}
    if item_name in expansions.FIREARM_BASE_NAMES and not hr.get("firearms_rules_enabled", True):
        return False, "Switch on Spellcaster Magazine: Firearms Rules under Additional Rules and Homerules."
    src = info.get("source", "Core Rules")
    if src not in enabled_sources(wb):
        return False, f"{item_name} is from {src}; enable that source under Additional Rules and Homerules first."
    cost = int(info["cost"])
    gold = int(wb.get("gold", 0))
    if gold < cost:
        return False, f"Need {cost} gc to buy {item_name} (have {gold} gc)."
    wb["gold"] = gold - cost
    add_vault_item(wb, item_name, source="bought")
    text = f"Bought {item_name} for {cost} gc."
    add_history(wb, text)
    return True, text


def upgrade_firearm(wb: dict, item_name: str, upgrade_name: str) -> tuple[bool, str]:
    """Commissions a firearm upgrade onto an already-owned Pistol/Musket/
    Blunderbuss (or an already-upgraded one, to stack a second upgrade).
    Consumes one vault-owned copy of `item_name` and adds the combined item
    in its place — e.g. "Pistol" + Double-barrelled -> "Pistol
    (Double-barrelled)" — rather than requiring the base gun to sit equipped
    in a separate item slot alongside the upgrade (see
    expansions.parse_firearm_name())."""
    parsed = expansions.parse_firearm_name(item_name)
    if not parsed:
        return False, f"{item_name} isn't a firearm."
    hr = wb.get("homerules") or {}
    if not hr.get("firearms_rules_enabled", True):
        return False, "Switch on Spellcaster Magazine: Firearms Rules under Additional Rules and Homerules."
    base, upgrades = parsed
    catalog = {it["name"]: it for it in game_content.load_standard_items()}
    info = catalog.get(upgrade_name)
    if not info or "cost" not in info or not info.get("compatible_bases"):
        return False, "Not a firearm upgrade."
    if base not in info["compatible_bases"]:
        return False, f"{info['name']} can't be fitted to a {base}."
    short_name = info["name"].removesuffix(" (Firearm Upgrade)")
    if short_name in upgrades:
        return False, f"This {item_name} already has {short_name}."
    src = info.get("source", "Core Rules")
    if src not in enabled_sources(wb):
        return False, (
            f"{info['name']} is from {src}; enable that source under Additional Rules and Homerules first."
        )
    cost = int(info["cost"])
    gold = int(wb.get("gold", 0))
    if gold < cost:
        return False, f"Need {cost} gc to commission {info['name']} (have {gold} gc)."
    vault = wb.get("vault_items") or []
    idx = next((i for i, it in enumerate(vault) if (it.get("name") or "").strip() == item_name), None)
    if idx is None:
        return False, f"Don't own a {item_name}."
    vault.pop(idx)
    wb["vault_items"] = vault
    wb["gold"] = gold - cost
    new_name = f"{base} ({', '.join([*upgrades, short_name])})"
    add_vault_item(wb, new_name, source="bought")
    text = f"Commissioned {info['name']} for {cost} gc, turning a {item_name} into a {new_name}."
    add_history(wb, text)
    return True, text


def remove_vault_item(wb: dict, item_id: str) -> bool:
    items = wb.get("vault_items") or []
    for i, it in enumerate(items):
        if it.get("id") == item_id:
            items.pop(i)
            wb["vault_items"] = items
            return True
    return False


def set_vault_item_activated(wb: dict, item_id: str, activated: bool) -> tuple[bool, str]:
    """Mark a Red King artefact unlocked, or lock it again (The Red King p.77).

    Unlocking is a Will Roll against the artefact's own target number after each
    game; the app records the outcome rather than rolling it, since the target
    number lives in the item's Lexicon entry and the roll happens at the table.
    Reversible, because the only way to correct a misclick is to press it again.
    """
    for it in wb.get("vault_items") or []:
        if it.get("id") == item_id:
            if activated:
                it["activated"] = True
            else:
                it.pop("activated", None)
            verb = "Unlocked" if activated else "Locked"
            text = f"{verb} {it.get('name', 'artefact')}."
            add_history(wb, text)
            return True, text
    return False, "Item not found in the vault."


def record_game_loot(
    wb: dict,
    gold: int,
    items: list[str],
    xp: int = 0,
    notes: str = "",
    captain_xp: int = 0,
) -> str:
    parts = []
    if gold:
        adjust_gold(wb, gold, "after-game loot")
        parts.append(f"{gold:+d} gc")
    for item_name in items:
        item_name = item_name.strip()
        if item_name:
            add_vault_item(wb, item_name, source="manual")
            parts.append(item_name)
    if xp:
        # Routed through _apply_xp_delta (G3) rather than a bare assignment, so a
        # negative after-game XP entry clamps at 0 and auto-reverses any level-ups
        # the reduced total no longer earns, instead of leaving them held for free.
        wiz = wb.setdefault("wizard", {})
        ok, msg = _apply_xp_delta(
            wiz,
            int(xp),
            lambda: reverse_last_level_up(wb),
            None,
            "Wizard",
            expansions.xp_per_level(wb),
            expansions.max_wizard_level(wb),
        )
        if ok:
            parts.append(msg)
    if captain_xp and wb.get("captain"):
        hr = wb.setdefault("homerules", default_homerules())
        overall_max = int(hr.get("captain_max_level", CAPTAIN_MAX_LEVEL))
        ok, msg = _apply_xp_delta(
            wb["captain"], int(captain_xp), lambda: reverse_last_captain_level_up(wb), overall_max, "Captain"
        )
        if ok:
            parts.append(msg)
    if notes.strip():
        add_history(wb, f"Game notes: {notes.strip()}")
    summary = "After-game: " + (", ".join(parts) if parts else "no loot")
    if not notes.strip():
        add_history(wb, summary)
    return summary


def apply_level_up(
    wb: dict,
    choice: str,
    spell_key: str | None = None,
    improve_spell_id: str | None = None,
    flourish_key: str | None = None,
) -> tuple[bool, str]:
    """Spend one pending level-up on the wizard; apprentice auto-syncs."""
    wiz = wb.setdefault("wizard", {})
    xp = int(wiz.get("xp", 0))
    level = int(wiz.get("level", 0))
    earned = level_from_xp(xp, expansions.xp_per_level(wb), expansions.max_wizard_level(wb))
    if level >= earned:
        return False, f"No pending level-ups (level {level}, XP {xp}). Earn more XP first."

    stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))
    detail = ""
    meta: dict = {"choice": choice}
    allowed = {o["id"] for o in expansions.level_up_options(wb)}
    if choice not in allowed:
        # The only way to get here is a hand-crafted POST or a stale page: a Lich
        # may never raise Fight or Shoot.
        label = expansions.STATE_LABELS[expansions.state_kind(wb)]
        article = "An" if label[0] in "AEIOU" else "A"
        return False, f"{article} {label} cannot choose that."

    if choice in ("fight", "shoot", "will", "health"):
        caps = expansions.wizard_stat_caps(wb)
        cap = caps.get(choice)
        current = int(stats.get(choice, 0))
        # The limit applies to the stat before permanent injuries lowered it.
        uninjured = current + figure_injury_penalties(wiz).get(choice, 0)
        if cap is not None and uninjured >= cap:
            injury_note = f", {uninjured} before injuries" if uninjured != current else ""
            label = expansions.STATE_LABELS[expansions.state_kind(wb)]
            article = "an" if label[0] in "AEIOU" else "a"
            return False, (
                f"{choice.capitalize()} is capped at {cap} for {article} {label} "
                f"(currently {current}{injury_note})."
            )
        stats[choice] = current + 1
        detail = f"+1 {choice.capitalize()}"
        meta["stat"] = choice
    elif choice == "learn_spell":
        if not spell_key:
            return False, "Pick a spell to learn."
        sp = resolve_spell(spell_key)
        if not sp:
            return False, "Unknown spell."
        if not is_custom_spell(sp) and sp["source"] not in enabled_sources(wb):
            return False, (
                f"{sp['name']} is from {sp['source']}; enable that source under "
                "Additional Rules and Homerules first."
            )
        blocked = expansions.spell_state_block(wb, sp)
        if blocked:
            return False, blocked
        known_ids = {s.get("id") for s in wiz.get("spells") or []}
        if sp["id"] in known_ids:
            return False, "Spell already known."
        wschool = wiz.get("school") or "Elementalist"
        symmetric = school_symmetry(wb)
        pen = cn_penalty(wschool, sp["school"], symmetric)
        eff = int(sp["cn"]) + pen
        wiz.setdefault("spells", []).append(
            {
                "id": sp["id"],
                "name": sp["name"],
                "school": sp["school"],
                "base_cn": int(sp["cn"]),
                "cn_penalty": pen,
                "cn_improve": 0,
                "cn": eff,
                "type": sp["type"],
                "relation": school_relation(wschool, sp["school"], symmetric),
                **({"description": sp["description"]} if is_custom_spell(sp) else {}),
            }
        )
        detail = f"Learned {sp['name']} (effective CN {eff})"
        meta["spell_id"] = sp["id"]
        meta["spell_name"] = sp["name"]
        # The grimoire is consumed by learning; kept in the history entry so
        # reversing the level-up can put it back.
        vault = wb.get("vault_items") or []
        for i, item in enumerate(vault):
            iname = (item.get("name") if isinstance(item, dict) else str(item)) or ""
            m = expansions._GRIMOIRE_SPELL_RE.match(iname.strip())
            if m and m.group("spell").strip().lower() == sp["name"].lower():
                meta["consumed_grimoire"] = vault.pop(i)
                detail += "; grimoire removed from vault"
                break
    elif choice == "improve_spell":
        if not improve_spell_id:
            return False, "Pick a spell to improve."
        found = False
        for s in wiz.get("spells") or []:
            if s.get("id") == improve_spell_id:
                s["cn_improve"] = int(s.get("cn_improve", 0)) + 1
                base = int(s.get("base_cn", s.get("cn", 10)))
                pen = int(s.get("cn_penalty", 0))
                s["cn"] = max(expansions.casting_number_minimum(wb), base + pen - int(s["cn_improve"]))
                detail = f"Improved {s['name']} to CN {s['cn']}"
                meta["spell_id"] = s["id"]
                meta["spell_name"] = s["name"]
                found = True
                break
        if not found:
            return False, "Spell not found on wizard."
    elif choice == "learn_flourish":
        # Advanced Spellcraft p.11: a grimoire for a spell the wizard already
        # knows teaches one of its flourishes, for a level like a new spell.
        spell_id, _, flourish = (flourish_key or "").rpartition("::")
        target = next((s for s in wiz.get("spells") or [] if s.get("id") == spell_id), None)
        if target is None or not flourish:
            return False, "Pick a flourish to learn."
        codex = game_content.spell_codex_view(target.get("name", "")) or {}
        offered = [f["name"] for f in codex.get("flourishes", [])]
        if flourish not in offered:
            return False, f"{flourish} is not a flourish of {target.get('name')}."
        learned = target.setdefault("flourishes", [])
        if flourish in learned:
            return False, f"{flourish} is already learned."
        learned.append(flourish)
        detail = f"Learned the {flourish} flourish for {target['name']}"
        meta.update(spell_id=spell_id, spell_name=target["name"], flourish=flourish)
        vault = wb.get("vault_items") or []
        for i, item in enumerate(vault):
            m = expansions._GRIMOIRE_SPELL_RE.match((item.get("name") or "").strip())
            if m and m.group("spell").strip().lower() == target["name"].lower():
                meta["consumed_grimoire"] = vault.pop(i)
                detail += "; grimoire removed from vault"
                break
    else:
        return False, "Invalid level-up choice."

    wiz["level"] = level + 1
    wiz.setdefault("level_history", []).append(
        {
            "level": wiz["level"],
            "choice": choice,
            "detail": detail,
            "when": _now(),
            **meta,
        }
    )
    recompute_spell_cns(wb)
    sync_apprentice(wb)
    ap_note = ""
    if wb.get("apprentice"):
        ap = wb["apprentice"]
        ap_note = f" Apprentice auto-updated to level {ap.get('level', 0)}."
    msg = f"Wizard reached level {wiz['level']}: {detail}.{ap_note}"
    add_history(wb, msg)
    return True, msg


def reverse_last_level_up(wb: dict) -> tuple[bool, str]:
    """Undo the most recent level-up (LIFO). XP is unchanged; level and benefits reverse."""
    wiz = wb.setdefault("wizard", {})
    history = wiz.setdefault("level_history", [])
    if not history:
        return False, "No level-ups to reverse."
    if int(wiz.get("level", 0)) <= 0:
        return False, "Wizard is already level 0."

    entry = history[-1]
    choice = entry.get("choice") or ""
    detail = entry.get("detail") or choice
    stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))

    if choice in ("fight", "shoot", "will", "health") or entry.get("stat") in (
        "fight",
        "shoot",
        "will",
        "health",
    ):
        stat = entry.get("stat") or choice
        if stat not in ("fight", "shoot", "will", "health"):
            return False, f"Cannot reverse unknown stat choice: {choice}"
        # Undo exactly what this level-up recorded, floored at 0 (1 for Health)
        # rather than at WIZARD_BASE (G4) — a mutation or wizard state can lower
        # a stat below its starting value independently of level-ups, and the
        # level_history entry (not the base stat) is the source of truth for
        # what a reversal should subtract.
        floor = 1 if stat == "health" else 0
        new_val = max(floor, int(stats.get(stat, 0)) - 1)
        stats[stat] = new_val
    elif choice == "learn_spell":
        spell_id = entry.get("spell_id")
        spell_name = entry.get("spell_name")
        spells = wiz.get("spells") or []
        removed = False
        if spell_id:
            for i, s in enumerate(spells):
                if s.get("id") == spell_id:
                    # only remove if no improvements were made after learning via later undos...
                    # If improved later, those should have been undone first (LIFO).
                    spells.pop(i)
                    removed = True
                    break
        if not removed and spell_name:
            for i, s in enumerate(spells):
                if s.get("name") == spell_name and int(s.get("cn_improve", 0)) == 0:
                    spells.pop(i)
                    removed = True
                    break
        if not removed:
            # parse "Learned Name (...)"
            import re

            m = re.match(r"Learned\s+(.+?)\s*\(", detail)
            if m:
                name = m.group(1).strip()
                for i, s in enumerate(spells):
                    if s.get("name") == name:
                        spells.pop(i)
                        removed = True
                        break
        if not removed:
            return False, f"Could not find learned spell to remove ({detail})."
        wiz["spells"] = spells
        grimoire = entry.get("consumed_grimoire")
        if isinstance(grimoire, dict):
            wb["vault_items"] = _normalize_vault_items(
                list(wb.get("vault_items") or []) + [grimoire]
            )
    elif choice == "improve_spell":
        spell_id = entry.get("spell_id")
        spells = wiz.get("spells") or []
        target = None
        if spell_id:
            for s in spells:
                if s.get("id") == spell_id:
                    target = s
                    break
        if target is None:
            import re

            m = re.match(r"Improved\s+(.+?)\s+to", detail)
            if m:
                name = m.group(1).strip()
                for s in spells:
                    if s.get("name") == name:
                        target = s
                        break
        if target is None:
            return False, f"Could not find improved spell to reverse ({detail})."
        imp = int(target.get("cn_improve", 0))
        if imp <= 0:
            return False, f"{target.get('name')} has no improvements left to reverse."
        target["cn_improve"] = imp - 1
        base = int(target.get("base_cn", target.get("cn", 10)))
        pen = int(target.get("cn_penalty", 0))
        target["cn"] = max(expansions.casting_number_minimum(wb), base + pen - int(target["cn_improve"]))
    elif choice == "learn_flourish":
        target = next((s for s in wiz.get("spells") or [] if s.get("id") == entry.get("spell_id")), None)
        flourish = entry.get("flourish")
        if target is None or flourish not in (target.get("flourishes") or []):
            return False, f"Could not find the learned flourish to remove ({detail})."
        target["flourishes"].remove(flourish)
        grimoire = entry.get("consumed_grimoire")
        if isinstance(grimoire, dict):
            wb["vault_items"] = _normalize_vault_items(
                list(wb.get("vault_items") or []) + [grimoire]
            )
    else:
        return False, f"Cannot reverse level-up type “{choice}” (missing undo data)."

    history.pop()
    wiz["level"] = max(0, int(wiz.get("level", 1)) - 1)
    recompute_spell_cns(wb)
    sync_apprentice(wb)
    msg = f"Reversed level-up: {detail}. Wizard is now level {wiz['level']}."
    if wb.get("apprentice"):
        msg += f" Apprentice re-synced to level {wb['apprentice'].get('level', 0)}."
    add_history(wb, msg)
    return True, msg


def add_wizard_xp(wb: dict, amount: int) -> tuple[bool, str]:
    wiz = wb.setdefault("wizard", {})
    ok, msg = _apply_xp_delta(
        wiz,
        amount,
        lambda: reverse_last_level_up(wb),
        None,
        "Wizard",
        expansions.xp_per_level(wb),
        expansions.max_wizard_level(wb),
    )
    if ok:
        add_history(wb, msg)
    return ok, msg


# Blood Legacy's Alternate Experience Point Expenditure (Chapter Three): ways
# to spend banked XP other than a wizard level. Two of these (casting_boost,
# black_market) don't correspond to a stat this app tracks — Out-of-Game
# Casting Rolls and Black Market rolls are dice the player makes at the table,
# not something the app simulates — so they're logged to the campaign history
# for the player's own bookkeeping rather than applied anywhere automatically.
ALT_XP_CONVERSIONS = {
    "gold": {
        "label": "Gold crowns (100 XP → 100gc)",
        "xp_per_unit": 100,
        "value_per_unit": 100,
        "kind": "gold",
    },
    "casting_boost": {
        "label": "Out-of-Game Casting Roll boost (20 XP → +1, max +5 per casting)",
        "xp_per_unit": 20,
        "value_per_unit": 1,
        "kind": "note",
        "note": "+{amount} to one Out-of-Game Casting Roll",
        "max_xp_per_use": 100,
    },
    "potion_ingredients": {
        "label": "Potion ingredients (1 XP → 2gc)",
        "xp_per_unit": 1,
        "value_per_unit": 2,
        "kind": "gold",
        "note": "toward potion ingredients",
    },
    "apprentice": {
        "label": "New apprentice (1 XP → 3gc)",
        "xp_per_unit": 1,
        "value_per_unit": 3,
        "kind": "gold",
        "note": "toward a new apprentice",
    },
    "black_market": {
        "label": "Extra Black Market roll (25 XP → 1 roll, max 100 XP/scenario)",
        "xp_per_unit": 25,
        "value_per_unit": 1,
        "kind": "note",
        "note": "+{amount} extra Black Market roll(s), usable on any potion/weapon/armour/magic-item/grimoire table from any book",
        "max_xp_per_use": 100,
    },
}


def spend_alt_xp(wb: dict, conversion: str, xp_amount: int) -> tuple[bool, str]:
    """Trade banked XP for gold or a logged one-off bonus instead of a wizard
    level — has no effect on the wizard's level. See ALT_XP_CONVERSIONS."""
    if not expansions.alt_xp_enabled(wb):
        return False, "Alternate Experience Point Expenditure needs Blood Legacy and its own homerule switched on."
    conv = ALT_XP_CONVERSIONS.get(conversion)
    if not conv:
        return False, "Unknown conversion."
    try:
        xp_amount = int(xp_amount)
    except (TypeError, ValueError):
        return False, "Enter a whole number of XP to spend."
    if xp_amount <= 0:
        return False, "Enter a positive amount of XP to spend."
    if xp_amount % conv["xp_per_unit"] != 0:
        return False, f"Amount must be a multiple of {conv['xp_per_unit']} XP."
    max_use = conv.get("max_xp_per_use")
    if max_use and xp_amount > max_use:
        return False, f"Max {max_use} XP per use for this option."
    wiz = wb.setdefault("wizard", {})
    xp = int(wiz.get("xp", 0))
    if xp < xp_amount:
        return False, f"Not enough XP (have {xp}, need {xp_amount})."
    units = xp_amount // conv["xp_per_unit"]
    amount = units * conv["value_per_unit"]
    wiz["xp"] = xp - xp_amount
    if conv["kind"] == "gold":
        wb["gold"] = int(wb.get("gold", 0)) + amount
        suffix = f" {conv['note']}" if conv.get("note") else ""
        text = f"Spent {xp_amount} XP for {amount}gc{suffix}."
    else:
        text = f"Spent {xp_amount} XP: {conv['note'].format(amount=amount)}."
    wb.setdefault("history", []).append({"when": _now(), "text": text})
    return True, text


def known_spell_ids(wb: dict) -> set[str]:
    return {s.get("id") for s in (wb.get("wizard") or {}).get("spells") or []}


def known_spell_names(wb: dict) -> set[str]:
    """Spell names the wizard knows — used to gate spell-summoned hires."""
    return {s.get("name") for s in (wb.get("wizard") or {}).get("spells") or [] if s.get("name")}


def count_animal_companions(wb: dict) -> int:
    """How many Animal Companions the warband currently fields (dead ones don't count)."""
    companion_keys = animal_companion_type_keys()
    return sum(
        1
        for s in wb.get("soldiers") or []
        if s.get("type_key") in companion_keys and s.get("status") != "dead"
    )


def animal_companion_limit(wb: dict) -> int:
    """Animal Companions allowed at once — normally one per spellcaster (the wizard,
    plus the apprentice if the warband has one), since each can cast the spell.
    A Beastcrafter II wizard raises the per-caster allowance to two."""
    casters = 2 if wb.get("apprentice") else 1
    return casters * expansions.companions_per_caster(wb)


def has_animal_companion(wb: dict) -> bool:
    """True if the warband is at its Animal Companion limit already."""
    return count_animal_companions(wb) >= animal_companion_limit(wb)


# --- Blood Legacy: Becoming a Vampire ----------------------------------------


def become_vampire(wb: dict) -> tuple[bool, str]:
    """Blood Legacy's "Becoming a Vampire" (usually accidental, page 13):
    converts an already-created, ordinary wizard into a Vampire mid-campaign.

    Folded into the wizard-state mechanic (expansions.STATE_VAMPIRE) alongside
    Lich/Beastcrafter/Pact, rather than living outside it as a bespoke
    school-only mutation — but unlike those three, the book's own text
    describes concrete, one-time bookkeeping at the moment of transformation
    (spells lost, apprentice dismissed), not just a dynamically-applied cap.
    So entering STATE_VAMPIRE always goes through this function — picked from
    the same wizard-state dropdown as the other three, but set_wizard_state()
    delegates to it immediately rather than running the generic assignment —
    which records everything it's about to change into
    state["vampire_savepoint"] first so revert_vampire() can undo it later.

    Distinct from choosing Vampire as a starting school at creation (see
    empty_wizard()/playable_schools() and expansions.is_vampire()'s "school
    marker" note) — that wizard never held any other state, so there's
    nothing to save or revert.

    Applies exactly what the book says happens, and nothing more: loses
    Thaumaturge spells, every remaining spell's Casting Number goes up by 1
    flat (NOT recalculated against the Vampire school's own aligned/neutral/
    antithetical relations — the book keeps the wizard's original spell
    relations, it just taxes every casting roll by 1), Will/Health are
    clamped to the Vampire's caps, and an apprentice is dismissed for a 9th
    soldier slot. It does not attempt to recompute the wizard's level for the
    XP a lost spell/stat point would no longer justify — the same
    "left to the player" boundary as this app's other reminder-only
    bookkeeping (Niggling Injury upkeep, Ragged Warbands' restrictions)."""
    if "Blood Legacy" not in enabled_sources(wb):
        return False, "Becoming a Vampire needs Blood Legacy switched on under Additional Rules and Homerules first."
    wiz = wb.setdefault("wizard", {})
    school = wiz.get("school")
    if school == "Vampire":
        return False, "Your wizard is already a Vampire."
    if school == "Fire Giant":
        return False, "A Fire Giant Wizard cannot become a Vampire."
    stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))
    spells = wiz.get("spells") or []

    hr = wb.setdefault("homerules", default_homerules())
    _dismount_if_riding(wb, "apprentice")
    savepoint = {
        "school": school,
        "spells": deepcopy(spells),
        "apprentice": deepcopy(wb.get("apprentice")),
        "max_soldiers": hr.get("max_soldiers", MAX_SOLDIERS),
    }

    lost = [s for s in spells if s.get("school") == "Thaumaturge"]
    kept = [s for s in spells if s.get("school") != "Thaumaturge"]
    for s in kept:
        s["cn"] = int(s.get("cn", s.get("base_cn", 10))) + 1
    wiz["spells"] = kept
    wiz["school"] = "Vampire"
    clamped = []
    for stat, cap in expansions.wizard_stat_caps(wb).items():
        cur = int(stats.get(stat, 0))
        if cur > cap:
            stats[stat] = cap
            clamped.append(f"{stat.capitalize()} {cur} -> {cap}")
    ap_note = ""
    if wb.get("apprentice"):
        dismiss_apprentice(wb)
        ap_note = "; lost his apprentice, gaining a 9th soldier slot instead"
    hr["max_soldiers"] = max(int(hr.get("max_soldiers", MAX_SOLDIERS)), VAMPIRE_MIN_MAX_SOLDIERS)

    state = expansions.default_wizard_state()
    state["kind"] = expansions.STATE_VAMPIRE
    state["vampire_savepoint"] = savepoint
    wiz["state"] = state

    spell_note = f"; lost {len(lost)} Thaumaturge spell(s) (remaining Casting Numbers +1)" if lost else ""
    cap_note = f"; {', '.join(clamped)}" if clamped else ""
    text = (
        f"{wiz.get('name', 'The wizard')} became a Vampire (Blood Legacy){spell_note}{cap_note}{ap_note}. "
        "Recalculate his level for any XP a lost spell or capped stat no longer justifies."
    )
    add_history(wb, text)
    return True, text


def revert_vampire(wb: dict) -> tuple[bool, str]:
    """Undoes become_vampire() using the savepoint it recorded: restores the
    wizard's prior school, spells (with their original Casting Numbers — no
    recompute needed, the savepoint already has them), and apprentice (if
    they had one), and clears the wizard's state back to none.

    Does not restore stats clamped down at transformation time — the
    savepoint only ever promised to remember school/spells/apprentice (per
    the book, vampirism is normally a one-way accident; this app's revert is
    the "your group decided to reverse it anyway" escape hatch, not a
    the-transformation-never-happened undo)."""
    wiz = wb.get("wizard") or {}
    state = wiz.get("state") or {}
    if state.get("kind") != expansions.STATE_VAMPIRE:
        return False, "Your wizard is not a transformed Vampire."
    savepoint = state.get("vampire_savepoint")
    if not savepoint:
        return False, "No record of what your wizard was before becoming a Vampire."
    wiz["school"] = savepoint["school"]
    wiz["spells"] = savepoint["spells"]
    # become_vampire() raises max_soldiers unconditionally (the Vampire's 9-soldier
    # floor applies whether or not there was an apprentice to trade for it), so the
    # restore has to be unconditional too — not nested under the apprentice branch,
    # which would strand a wizard who transformed without one on the raised cap.
    hr = wb.setdefault("homerules", default_homerules())
    hr["max_soldiers"] = savepoint.get("max_soldiers", hr.get("max_soldiers", MAX_SOLDIERS))
    if savepoint.get("apprentice"):
        wb["apprentice"] = savepoint["apprentice"]
    wiz["state"] = expansions.default_wizard_state()
    text = f"{wiz.get('name', 'The wizard')} is no longer a Vampire; school, spells and apprentice restored."
    add_history(wb, text)
    return True, text


# --- Blood Legacy: The Grimoire of Fin Dalka --------------------------------
#
# This app doesn't roll dice for the player, so the Will Roll (TN20) itself
# happens at the table; these actions apply whatever the player reports as its
# outcome. Available to any wizard (the grimoire is found/bought treasure, not
# tied to being a Fire Giant), which is also why it isn't folded into the
# wizard-state mechanic used by Lich/Beastcrafter/Pact/Vampire. Ownership
# itself isn't tracked by a dedicated action — it's found/bought like any
# other magic item, through the Treasury, Vault and Workshop card's normal
# vault-item route; see expansions.fin_dalka_owned().


def _fin_dalka_gate(wb: dict) -> str | None:
    if "Blood Legacy" not in enabled_sources(wb):
        return "Blood Legacy is switched off; enable it under Additional Rules and Homerules first."
    return None


def _fin_dalka_sell_price(fd: dict) -> int:
    learned = sum(1 for a in (fd.get("attempts") or {}).values() if a.get("learned"))
    return max(0, FIN_DALKA_BASE_SELL - FIN_DALKA_SELL_PER_SPELL * learned)


def sell_fin_dalka_grimoire(wb: dict) -> tuple[bool, str]:
    if not expansions.fin_dalka_owned(wb):
        return False, "Doesn't own the Grimoire of Fin Dalka."
    wiz = wb.setdefault("wizard", {})
    fd = wiz.setdefault("fin_dalka", {"attempts": {}})
    price = _fin_dalka_sell_price(fd)
    wb["vault_items"] = [
        it
        for it in wb.get("vault_items") or []
        if not expansions.is_fin_dalka_name(it.get("name") if isinstance(it, dict) else str(it))
    ]
    wb["gold"] = int(wb.get("gold", 0)) + price
    text = f"Sold the Grimoire of Fin Dalka for {price} gc."
    add_history(wb, text)
    return True, text


def fin_dalka_decipher(wb: dict, target_spell_id: str, outcome: str) -> tuple[bool, str]:
    """One decipher attempt against a single Fire Giant spell on the grimoire.

    outcome is "success" | "fail" | "nat1", reported by the player after
    rolling the Will Roll (TN20 + any cumulative bonus already recorded here)
    at the table. Costs FIN_DALKA_DECIPHER_COST regardless of outcome (the
    book's own wording — you pay to attempt, not to succeed)."""
    err = _fin_dalka_gate(wb)
    if err:
        return False, err
    if outcome not in ("success", "fail", "nat1"):
        return False, "Unknown outcome."
    if not expansions.fin_dalka_owned(wb):
        return False, "Doesn't own the Grimoire of Fin Dalka."
    wiz = wb.setdefault("wizard", {})
    fd = wiz.setdefault("fin_dalka", {"attempts": {}})
    if target_spell_id not in fin_dalka_spell_ids():
        return False, "Not a Fire Giant spell."
    attempts = fd.setdefault("attempts", {})
    rec = attempts.setdefault(target_spell_id, {"bonus": 0, "locked": False, "learned": False})
    if rec.get("locked"):
        return False, "That spell is permanently locked for this wizard (a prior natural 1)."
    if rec.get("learned"):
        return False, "Already learned that spell from the grimoire."
    known_ids = {s.get("id") for s in wiz.get("spells") or []}
    if target_spell_id in known_ids:
        return False, "Spell already known."
    if int(wb.get("gold", 0)) < FIN_DALKA_DECIPHER_COST:
        return False, f"Need {FIN_DALKA_DECIPHER_COST} gc to attempt deciphering."
    wb["gold"] = int(wb.get("gold", 0)) - FIN_DALKA_DECIPHER_COST
    sp = find_spell(target_spell_id)
    name = sp["name"] if sp else target_spell_id
    if outcome == "nat1":
        rec["locked"] = True
        text = f"Deciphering {name} failed badly (natural 1) — permanently locked for {wiz.get('name', 'the wizard')}."
    elif outcome == "fail":
        rec["bonus"] = int(rec.get("bonus", 0)) + 1
        text = (
            f"Deciphering {name} failed; +{rec['bonus']} cumulative bonus recorded for the next attempt."
        )
    else:
        wschool = wiz.get("school") or "Elementalist"
        symmetric = school_symmetry(wb)
        pen = cn_penalty(wschool, sp["school"], symmetric)
        eff = int(sp["cn"]) + pen
        wiz.setdefault("spells", []).append(
            {
                "id": sp["id"],
                "name": sp["name"],
                "school": sp["school"],
                "base_cn": int(sp["cn"]),
                "cn_penalty": pen,
                "cn_improve": 0,
                "cn": eff,
                "type": sp["type"],
                "relation": school_relation(wschool, sp["school"], symmetric),
            }
        )
        rec["learned"] = True
        text = f"Deciphered and learned {name} from the Grimoire of Fin Dalka (effective CN {eff})."
    add_history(wb, text)
    return True, text


def unlock_fin_dalka_spell(wb: dict, target_spell_id: str) -> tuple[bool, str]:
    """Clears a natural-1 lock on one spell. Not a rules mechanic — the book
    has no way to undo a natural 1 — this exists purely as a misclick safety
    net for the "Natural 1" button, since that lock is otherwise permanent
    and unrecoverable through the UI."""
    wiz = wb.setdefault("wizard", {})
    fd = wiz.setdefault("fin_dalka", {"attempts": {}})
    attempts = fd.get("attempts") or {}
    rec = attempts.get(target_spell_id)
    if not rec or not rec.get("locked"):
        return False, "That spell isn't locked."
    rec["locked"] = False
    sp = find_spell(target_spell_id)
    name = sp["name"] if sp else target_spell_id
    text = f"Unlocked {name} on the Grimoire of Fin Dalka (misclick correction)."
    add_history(wb, text)
    return True, text


# --- Spellcaster Magazine, Issue 1: Horses in Frostgrave --------------------
#
# Requires the Stable base resource (bought via buy_base_resource, gated
# generically by BASE_RESOURCES["stable"]["source"]); these apply once a
# Stable is owned. Only one horse per warband, and only one rider at a time —
# mounting someone new automatically dismounts whoever had it.


def _horse_gate(wb: dict) -> str | None:
    if "Spellcaster Magazine" not in enabled_sources(wb):
        return "Spellcaster Magazine is switched off; enable it under Additional Rules and Homerules first."
    return None


def buy_horse(wb: dict) -> tuple[bool, str]:
    err = _horse_gate(wb)
    if err:
        return False, err
    if "stable" not in ((wb.get("base") or {}).get("resources") or []):
        return False, "Needs a Stable (base resource) first."
    horse = wb.setdefault("horse", {"owned": False, "rider": None})
    if horse.get("owned"):
        return False, "Already own a horse."
    if int(wb.get("gold", 0)) < HORSE_COST:
        return False, f"Need {HORSE_COST} gc for a horse."
    wb["gold"] = int(wb.get("gold", 0)) - HORSE_COST
    horse["owned"] = True
    text = f"Bought a horse for {HORSE_COST} gc."
    add_history(wb, text)
    return True, text


def _rider_mount_delta(wb: dict, rider: dict) -> dict:
    """What the mount added to this rider's stats. Recorded at mount time so an
    Advanced Horsemanship upgrade bought mid-ride can't change what dismounting
    takes back off; the current delta is the fallback for a rider mounted
    before that was stored."""
    delta = rider.get("delta")
    if isinstance(delta, dict) and delta:
        return {stat: _as_int(amount, 0) for stat, amount in delta.items()}
    return expansions.horse_mount_delta(wb)


def _dismount_rider(wb: dict, horse: dict) -> None:
    rider = horse.get("rider")
    if not rider:
        return
    entity, get_stat, set_stat, _label = _mutation_target(wb, rider["kind"], rider.get("soldier_id"))
    if entity is not None and set_stat is not None:
        # Subtract what the mount added rather than restoring the stats it
        # snapshotted: a mutation, level-up or equipment change made while
        # mounted belongs to the figure, and the old restore silently threw it
        # away — a captain who took Long Legs in the saddle lost the +1 Move
        # the moment he stepped down.
        for stat, amount in _rider_mount_delta(wb, rider).items():
            set_stat(stat, get_stat(stat) - amount)
    horse["rider"] = None


def _dismount_if_riding(wb: dict, kind: str, soldier_id: str | None = None) -> None:
    """Call before a figure leaves its role: a rider record outliving its
    figure would resolve to whoever fills that role next, and dismounting
    then takes a modifier off stats that never had it."""
    if expansions.is_horse_rider(wb, kind, soldier_id):
        _dismount_rider(wb, wb["horse"])


def sell_or_release_horse(wb: dict) -> tuple[bool, str]:
    horse = wb.setdefault("horse", {"owned": False, "rider": None})
    if not horse.get("owned"):
        return False, "Doesn't own a horse."
    _dismount_rider(wb, horse)
    horse["owned"] = False
    horse["upgrades"] = []
    horse.pop("animal_mutation", None)
    text = "Released the warband's horse."
    add_history(wb, text)
    return True, text


def buy_horse_upgrade(wb: dict, upgrade_id: str) -> tuple[bool, str]:
    """Advanced Horsemanship: a one-off, stacking purchase per upgrade. See
    expansions.horse_riderless_stats()/horse_mount_delta() for how an owned
    upgrade's stat effect (if any) is folded into the horse's two profiles."""
    err = _horse_gate(wb)
    if err:
        return False, err
    horse = wb.setdefault("horse", {"owned": False, "rider": None, "upgrades": []})
    if not horse.get("owned"):
        return False, "The warband doesn't own a horse."
    upgrade = HORSE_UPGRADE_BY_ID.get(upgrade_id)
    if not upgrade:
        return False, "Unknown horse upgrade."
    owned = horse.setdefault("upgrades", [])
    if upgrade_id in owned:
        return False, f"Already bought {upgrade['name']}."
    cost = int(upgrade["cost"])
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for {upgrade['name']}."
    wb["gold"] = int(wb.get("gold", 0)) - cost
    owned.append(upgrade_id)
    text = f"Bought {upgrade['name']} for the warband's horse ({cost} gc)."
    add_history(wb, text)
    return True, text


def mount_horse(wb: dict, kind: str, soldier_id: str | None = None) -> tuple[bool, str]:
    err = _horse_gate(wb)
    if err:
        return False, err
    horse = wb.setdefault("horse", {"owned": False, "rider": None})
    if not horse.get("owned"):
        return False, "The warband doesn't own a horse."
    if kind == "soldier":
        soldiers = wb.get("soldiers") or []
        soldier = next((s for s in soldiers if s.get("id") == soldier_id), None)
        if soldier is None:
            return False, "Soldier not found."
        if soldier.get("type_key") not in horse_rider_eligible_type_keys(wb):
            return False, "Only a non-Animal, non-Undead, non-Demon, non-Construct model may ride."
    entity, get_stat, set_stat, label = _mutation_target(wb, kind, soldier_id)
    if entity is None:
        return False, label
    rider = horse.get("rider")
    if rider and rider["kind"] == kind and rider.get("soldier_id") == soldier_id:
        return False, f"{label} is already mounted."
    if rider:
        _dismount_rider(wb, horse)
    mount_delta = expansions.horse_mount_delta(wb)
    backup = {stat: get_stat(stat) for stat in mount_delta}
    for stat, delta in mount_delta.items():
        set_stat(stat, backup[stat] + delta)
    # `delta` is what dismounting takes back off. `backup` is kept for the
    # warbands saved before this field existed, and read only as a fallback:
    # restoring it wholesale is what used to discard a mutation or a level-up
    # gained while mounted.
    horse["rider"] = {
        "kind": kind,
        "soldier_id": soldier_id,
        "backup": backup,
        "delta": dict(mount_delta),
    }
    text = f"{label} mounted the warband's horse."
    add_history(wb, text)
    return True, text


def dismount_horse(wb: dict) -> tuple[bool, str]:
    horse = wb.setdefault("horse", {"owned": False, "rider": None})
    if not horse.get("rider"):
        return False, "No one is mounted."
    _dismount_rider(wb, horse)
    text = "Dismounted the warband's horse."
    add_history(wb, text)
    return True, text


# --- The Wildwoods: Supplies & Cargo Transports ------------------------------
#
# Supply Points (sp) are bought/sold for gold and consumed by the warband
# after every wilderness scenario (WILDERNESS_SUPPLY_CONSUMPTION_PER_MEMBER
# per member). A warband can carry SUPPLY_CARRY_CAPACITY_BASE unaided; a
# Cargo Transport (bought once, max one/warband) and its upgrades raise that
# — see expansions.supply_carry_capacity(). The transport's on-table
# push/combat rules are reference-only (this app doesn't simulate movement),
# same as Horses' mounted stat deltas are the only mechanical part modelled.

# Guide, Trapper and Trophy Hunter (frostgrave_data.SOLDIERS) carry the
# Wilderness Survival trait ("never consumes Supply Points" / "no Supply
# Point upkeep unless reduced to 0 Health") — this app has no per-game "was
# reduced to 0 Health" state to check, so they're treated as always exempt.
WILDWOODS_SUPPLY_EXEMPT_TYPE_KEYS = frozenset({"guide", "expert_guide", "trapper", "trophy_hunter"})


def _wildwoods_supplies_gate(wb: dict) -> str | None:
    if "The Wildwoods" not in enabled_sources(wb):
        return "The Wildwoods is switched off; enable it under Additional Rules and Homerules first."
    hr = wb.get("homerules") or {}
    if not hr.get("wildwoods_supplies_enabled"):
        return (
            "Supplies & Cargo Transports needs its own homerule switched on under "
            "Additional Rules and Homerules first."
        )
    return None


def buy_supply_points(wb: dict, amount: int) -> tuple[bool, str]:
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    amount = int(amount)
    if amount <= 0:
        return False, "Enter a positive amount of sp to buy."
    cap = expansions.supply_carry_capacity(wb)
    current = int(wb.get("supply_points", 0))
    if current + amount > cap:
        return False, f"Can't carry more than {cap}sp (have {current}sp)."
    cost = amount * SUPPLY_POINT_BUY_RATE
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for {amount}sp."
    wb["gold"] = int(wb["gold"]) - cost
    wb["supply_points"] = current + amount
    text = f"Bought {amount}sp for {cost} gc."
    add_history(wb, text)
    return True, text


def sell_supply_points(wb: dict, amount: int) -> tuple[bool, str]:
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    amount = int(amount)
    if amount <= 0:
        return False, "Enter a positive amount of sp to sell."
    current = int(wb.get("supply_points", 0))
    if amount > current:
        return False, f"Only have {current}sp."
    proceeds = amount // SUPPLY_POINT_SELL_RATE
    if proceeds <= 0:
        return False, f"Need at least {SUPPLY_POINT_SELL_RATE}sp to sell for gold."
    spent = proceeds * SUPPLY_POINT_SELL_RATE
    wb["supply_points"] = current - spent
    wb["gold"] = int(wb.get("gold", 0)) + proceeds
    text = f"Sold {spent}sp for {proceeds} gc."
    add_history(wb, text)
    return True, text


def _wildwoods_eating_entities(wb: dict) -> list[dict]:
    """Every entity that eats Supply Points post-scenario: wizard, apprentice
    (if hired), captain (if hired), and every active soldier — except any of
    them with Wilderness Survival (see WILDWOODS_SUPPLY_EXEMPT_TYPE_KEYS)."""
    entities = [wb.setdefault("wizard", {})]
    if wb.get("apprentice"):
        entities.append(wb["apprentice"])
    cap = wb.get("captain")
    if cap and cap.get("type_key") not in WILDWOODS_SUPPLY_EXEMPT_TYPE_KEYS:
        entities.append(cap)
    entities.extend(
        s for s in active_soldiers(wb) if s.get("type_key") not in WILDWOODS_SUPPLY_EXEMPT_TYPE_KEYS
    )
    return entities


def _wildwoods_supply_eating_members(wb: dict) -> int:
    """Warband members who consume Supply Points post-scenario — see
    _wildwoods_eating_entities()."""
    return len(_wildwoods_eating_entities(wb))


def _consume_supplies_at_rate(wb: dict, rate: int, members: int) -> tuple[int, int]:
    """Deducts rate sp per eating member from supply_points, capped at what's
    available. Returns (consumed, shortfall)."""
    needed = members * rate
    current = int(wb.get("supply_points", 0))
    consumed = min(current, needed)
    wb["supply_points"] = current - consumed
    return consumed, needed - consumed


def consume_wilderness_supplies(wb: dict) -> tuple[bool, str]:
    """Post-scenario upkeep: each warband member eats
    WILDERNESS_SUPPLY_CONSUMPTION_PER_MEMBER sp. Deciding *which* individual
    figures go short on a shortfall is left to the player (same as this
    app's other reminder-only per-game upkeep rules) — mark them Hungry/Very
    Hungry via each figure's status control afterward; the Health/Will
    penalty is then applied automatically wherever their stats are shown."""
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    members = _wildwoods_supply_eating_members(wb)
    consumed, shortfall = _consume_supplies_at_rate(wb, WILDERNESS_SUPPLY_CONSUMPTION_PER_MEMBER, members)
    if shortfall <= 0:
        text = f"Consumed {consumed}sp feeding {members} member(s). Everyone is fed."
    else:
        text = (
            f"Consumed {consumed}sp feeding {members} member(s), {shortfall}sp short. "
            "Mark who goes hungry (-2 Health/-1 Will next game) or very hungry "
            "(-5 Health/-2 Will next game) via its status control."
        )
    add_history(wb, text)
    return True, text


def consume_wilderness_supplies_half(wb: dict) -> tuple[bool, str]:
    """Post-scenario upkeep at half rations: each member eats
    WILDERNESS_HALF_RATIONS_PER_MEMBER sp (half the full ration) instead, and
    every eating figure is marked "hungry" (-2 Health/-1 Will next game) —
    per the book, 1sp consumed is "hungry," and a deliberate half-rations
    feed always hits exactly that, shortfall or not."""
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    entities = _wildwoods_eating_entities(wb)
    consumed, shortfall = _consume_supplies_at_rate(wb, WILDERNESS_HALF_RATIONS_PER_MEMBER, len(entities))
    for e in entities:
        e["status"] = "hungry"
    if shortfall <= 0:
        text = (
            f"Consumed {consumed}sp on half rations feeding {len(entities)} member(s) — "
            "everyone marked hungry (-2 Health/-1 Will next game)."
        )
    else:
        text = (
            f"Consumed {consumed}sp on half rations feeding {len(entities)} member(s), "
            f"{shortfall}sp short — everyone marked hungry (-2 Health/-1 Will next game)."
        )
    add_history(wb, text)
    return True, text


def consume_wilderness_supplies_none(wb: dict) -> tuple[bool, str]:
    """Skips rations entirely: no sp is spent, and every eating figure is
    marked "very hungry" (-5 Health/-2 Will next game) — 0sp consumed per the
    book's Supply Point table."""
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    entities = _wildwoods_eating_entities(wb)
    for e in entities:
        e["status"] = "very_hungry"
    text = (
        f"Skipped rations for {len(entities)} member(s) — "
        "everyone marked very hungry (-5 Health/-2 Will next game)."
    )
    add_history(wb, text)
    return True, text


def use_supply_points(wb: dict, amount: int) -> tuple[bool, str]:
    """Manually spends sp with no gold involved — e.g. an Out of Game
    spell's 1sp cost — same shape as buy_supply_points()/sell_supply_points()
    but without the gc conversion."""
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    amount = int(amount)
    if amount <= 0:
        return False, "Enter a positive amount of sp to consume."
    current = int(wb.get("supply_points", 0))
    if amount > current:
        return False, f"Only have {current}sp."
    wb["supply_points"] = current - amount
    text = f"Consumed {amount}sp."
    add_history(wb, text)
    return True, text


def buy_cargo_transport(wb: dict) -> tuple[bool, str]:
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    transport = wb.setdefault("cargo_transport", {"owned": False, "upgrades": []})
    if transport.get("owned"):
        return False, "Already own a Cargo Transport."
    if int(wb.get("gold", 0)) < CARGO_TRANSPORT_COST:
        return False, f"Need {CARGO_TRANSPORT_COST} gc for a Cargo Transport."
    wb["gold"] = int(wb.get("gold", 0)) - CARGO_TRANSPORT_COST
    transport["owned"] = True
    transport.setdefault("upgrades", [])
    text = f"Bought a Cargo Transport for {CARGO_TRANSPORT_COST} gc."
    add_history(wb, text)
    return True, text


def sell_cargo_transport(wb: dict) -> tuple[bool, str]:
    transport = wb.setdefault("cargo_transport", {"owned": False, "upgrades": []})
    if not transport.get("owned"):
        return False, "Doesn't own a Cargo Transport."
    transport["owned"] = False
    transport["upgrades"] = []
    excess = int(wb.get("supply_points", 0)) - expansions.supply_carry_capacity(wb)
    if excess > 0:
        wb["supply_points"] = int(wb["supply_points"]) - excess
    text = "Sold/scrapped the warband's Cargo Transport."
    add_history(wb, text)
    return True, text


def buy_cargo_transport_upgrade(wb: dict, upgrade_key: str) -> tuple[bool, str]:
    err = _wildwoods_supplies_gate(wb)
    if err:
        return False, err
    info = CARGO_TRANSPORT_UPGRADES.get(upgrade_key)
    if not info:
        return False, "Unknown Cargo Transport upgrade."
    transport = wb.setdefault("cargo_transport", {"owned": False, "upgrades": []})
    if not transport.get("owned"):
        return False, "Buy a Cargo Transport first."
    upgrades = transport.setdefault("upgrades", [])
    if upgrade_key in upgrades:
        return False, f"Already own {info['name']} (each upgrade once)."
    cost = int(info["cost"])
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for {info['name']}."
    wb["gold"] = int(wb["gold"]) - cost
    upgrades.append(upgrade_key)
    text = f"Fitted the Cargo Transport with {info['name']} for {cost} gc."
    add_history(wb, text)
    return True, text


def wildwoods_summary(wb: dict) -> dict:
    transport = wb.get("cargo_transport") or {}
    upgrades = [
        {"key": k, **CARGO_TRANSPORT_UPGRADES[k]}
        for k in transport.get("upgrades") or []
        if k in CARGO_TRANSPORT_UPGRADES
    ]
    members = _wildwoods_supply_eating_members(wb)
    return {
        "supply_points": int(wb.get("supply_points", 0)),
        "capacity": expansions.supply_carry_capacity(wb),
        "transport_owned": bool(transport.get("owned")),
        "transport_upgrades": upgrades,
        "available_upgrades": [
            {"key": k, **v}
            for k, v in CARGO_TRANSPORT_UPGRADES.items()
            if k not in (transport.get("upgrades") or [])
        ],
        "consumption_per_scenario": members * WILDERNESS_SUPPLY_CONSUMPTION_PER_MEMBER,
    }


# --- Spellcaster Magazine, Issue 3: Underworld Favours (a debt economy) -----
#
# Markers are tracked on the wizard. Taking an Underworld Loan or claiming a
# free Favour adds Markers; paying one off costs UNDERWORLD_PAYOFF_COST gold.
# After a game with Markers held, roll_underworld_debt_call() resolves the
# book's own call-in table — the parts that are pure bookkeeping (paying
# Markers from gold, who's owed a permanent injury) are applied automatically;
# the parts that need a table-side choice (which soldiers sit out, which
# magic item gets sold) stay descriptive, same as the rest of this app's
# "doesn't roll combat/table choices for you" precedent.


def _underworld_favors_gate(wb: dict) -> str | None:
    if "Spellcaster Magazine" not in enabled_sources(wb):
        return "Spellcaster Magazine is switched off; enable it under Additional Rules and Homerules first."
    return None


def take_underworld_loan(wb: dict, amount: int) -> tuple[bool, str]:
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    amount = int(amount)
    if amount < UNDERWORLD_LOAN_MIN or amount > UNDERWORLD_LOAN_MAX or amount % 100 != 0:
        return False, f"Loan amount must be a multiple of 100, between {UNDERWORLD_LOAN_MIN} and {UNDERWORLD_LOAN_MAX} gc."
    wiz = wb.setdefault("wizard", {})
    uf = wiz.setdefault("underworld_favors", {"markers": 0})
    markers_cost = amount // 100
    wb["gold"] = int(wb.get("gold", 0)) + amount
    uf["markers"] = int(uf.get("markers", 0)) + markers_cost
    text = f"Took an Underworld Loan of {amount}gc for {markers_cost} Marker(s) (now {uf['markers']} held)."
    add_history(wb, text)
    return True, text


def claim_free_underworld_favor(wb: dict) -> tuple[bool, str]:
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    wiz = wb.setdefault("wizard", {})
    uf = wiz.setdefault("underworld_favors", {"markers": 0})
    level = int(wiz.get("level", 0))
    if int(uf.get("markers", 0)) >= level:
        return False, f"Maximum Markers held for a level {level} wizard is {level} — pay one off first."
    uf["markers"] = int(uf.get("markers", 0)) + 1
    text = (
        f"Claimed a Favour for free (now {uf['markers']} Marker(s) held) — resolve whichever "
        "Favour (Loan/Intimidation/Muscle) you're claiming at the table."
    )
    add_history(wb, text)
    return True, text


# Spellcaster Magazine Issue 3, Hired Muscle Table. Each entry is the roster
# type the model is played as, plus its cost in Markers. Barber-Surgeon and
# Burglar are the guild's names for an Apothecary and a Treasure Hunter (the
# Burglar additionally climbs at full speed, a table-play detail).
UNDERWORLD_MUSCLE = {
    "thug": {"label": "Thug", "markers": 1},
    "thief": {"label": "Thief", "markers": 1},
    "trap_expert": {"label": "Trap Expert", "markers": 1},
    "assassin": {"label": "Assassin", "markers": 2},
    "apothecary": {"label": "Barber-Surgeon", "markers": 2},
    "treasure_hunter": {"label": "Burglar", "markers": 2},
}
UNDERWORLD_MUSCLE_MAX = 2
# "+1 modifiers (to a maximum of +3) may also be purchased at the cost of 1
# Underworld Marker per modifier."
UNDERWORLD_INTIMIDATION_MAX_MODIFIER = 3


def underworld_muscle_count(wb: dict) -> int:
    return sum(
        1
        for s in wb.get("soldiers") or []
        if s.get("underworld_muscle") and s.get("status") != "dead"
    )


def _underworld_markers(wb: dict) -> dict:
    return wb.setdefault("wizard", {}).setdefault("underworld_favors", {"markers": 0})


def _take_underworld_markers(wb: dict, count: int) -> str | None:
    """Add `count` Markers, or refuse if that would break the level cap."""
    wiz = wb.setdefault("wizard", {})
    uf = _underworld_markers(wb)
    level = int(wiz.get("level", 0))
    held = int(uf.get("markers", 0))
    if held + count > level:
        return (
            f"That needs {count} Marker(s) and you hold {held}; a level {level} wizard may "
            f"hold at most {level} — pay some off first."
        )
    uf["markers"] = held + count
    return None


def hire_underworld_muscle(wb: dict, type_key: str, name: str = "") -> tuple[bool, str]:
    """Recruit hired muscle for Markers (Spellcaster Issue 3).

    "Hired muscle does not count against the warband's usual size limit", so
    the roster entry is flagged and active_permanent_soldiers() skips it — the
    same shape as a temporary member, but permanent until dismissed or killed.
    """
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    entry = UNDERWORLD_MUSCLE.get(type_key)
    if entry is None:
        return False, "Not on the Hired Muscle Table."
    if underworld_muscle_count(wb) >= UNDERWORLD_MUSCLE_MAX:
        return False, f"A warband may hold at most {UNDERWORLD_MUSCLE_MAX} hired muscle."
    err = _take_underworld_markers(wb, entry["markers"])
    if err:
        return False, err
    ok, msg = add_soldier(wb, type_key, name or entry["label"], off_roster=True)
    if not ok:
        # Roll the Markers back rather than charging for a hire that didn't
        # happen (a source book switched off, an unknown type).
        uf = _underworld_markers(wb)
        uf["markers"] = int(uf.get("markers", 0)) - entry["markers"]
        return False, msg
    wb["soldiers"][-1]["underworld_muscle"] = True
    held = int(_underworld_markers(wb).get("markers", 0))
    text = (
        f"Hired {entry['label']} as Underworld muscle for {entry['markers']} Marker(s) "
        f"({held} held). Doesn't count against the warband size; if they die, take one more Marker."
    )
    add_history(wb, text)
    return True, text


def resolve_underworld_muscle(wb: dict, soldier_id: str, outcome: str) -> tuple[bool, str]:
    """Settle up with a hired-muscle model after the game (Spellcaster Issue 3).

    Either way they leave the roster — the guild lends them "for the next
    game", not permanently. The difference is the debt: "If the hired muscle
    dies, the guild demands further reimbursement - the wizard takes one
    additional Underworld Marker."

    That Marker is taken even when it puts the wizard over the level cap that
    _take_underworld_markers() enforces: the cap limits what a wizard may
    *ask* for, and a death is the guild collecting, not the wizard choosing.
    """
    if outcome not in ("home", "died"):
        return False, "Pick whether it went home or died."
    soldiers = wb.get("soldiers") or []
    figure = next(
        (s for s in soldiers if s.get("id") == soldier_id and s.get("underworld_muscle")), None
    )
    if figure is None:
        return False, "That isn't a hired-muscle model."
    name = figure.get("name") or "The hired muscle"
    soldiers.remove(figure)
    if outcome == "home":
        text = f"{name} went back to the guild after the game. Nothing further owed."
    else:
        uf = _underworld_markers(wb)
        uf["markers"] = int(uf.get("markers", 0)) + 1
        text = (
            f"{name} died in action — the guild takes one more Marker "
            f"({uf['markers']} held)."
        )
    add_history(wb, text)
    return True, text


def underworld_intimidation(
    wb: dict,
    modifier: int = 0,
    own_roll: int | None = None,
    target_will: int = 0,
    target_roll: int | None = None,
) -> tuple[bool, str]:
    """Resolve an Intimidation Favour (Spellcaster Issue 3).

    1 Marker to attempt, plus one per +1 modifier up to +3. Both players roll a
    d20; the attacker adds their modifiers, the defender the target's Will.
    A tie goes to the defender. On a failure "the wizard may remove half (round
    up) of the Underworld Markers generated in this attempt", never dropping
    below the one Marker the attempt always costs.
    """
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    modifier = max(0, int(modifier or 0))
    if modifier > UNDERWORLD_INTIMIDATION_MAX_MODIFIER:
        return False, f"The modifier tops out at +{UNDERWORLD_INTIMIDATION_MAX_MODIFIER}."
    for label, value in (("your", own_roll), ("the target's", target_roll)):
        if value is not None and not (1 <= int(value) <= 20):
            return False, f"{label.capitalize()} roll must be between 1 and 20."
    taken = 1 + modifier
    err = _take_underworld_markers(wb, taken)
    if err:
        return False, err
    mine = int(own_roll) if own_roll is not None else random.randint(1, 20)
    theirs = int(target_roll) if target_roll is not None else random.randint(1, 20)
    attack = mine + modifier
    defence = theirs + int(target_will or 0)
    detail = f"{mine}+{modifier} = {attack} vs {theirs}+{target_will} = {defence}"
    if attack > defence:
        text = (
            f"Intimidation succeeded ({detail}) for {taken} Marker(s) — the target misses the "
            "next game, staying in its warband and unfireable until it's over."
        )
    else:
        # Half, rounded up — but "a wizard always receives a minimum of one
        # Underworld Maker", so a bare 1-Marker attempt returns nothing.
        returned = min(-(-taken // 2), taken - 1)
        uf = _underworld_markers(wb)
        uf["markers"] = int(uf.get("markers", 0)) - returned
        text = (
            f"Intimidation failed ({detail}). {returned} of {taken} Marker(s) returned; "
            f"{int(uf['markers'])} held."
        )
    add_history(wb, text)
    return True, text


def pay_off_underworld_marker(wb: dict) -> tuple[bool, str]:
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    wiz = wb.setdefault("wizard", {})
    uf = wiz.setdefault("underworld_favors", {"markers": 0})
    if int(uf.get("markers", 0)) < 1:
        return False, "No Markers held."
    if int(wb.get("gold", 0)) < UNDERWORLD_PAYOFF_COST:
        return False, f"Need {UNDERWORLD_PAYOFF_COST} gc to pay off a Marker."
    wb["gold"] = int(wb.get("gold", 0)) - UNDERWORLD_PAYOFF_COST
    uf["markers"] = int(uf.get("markers", 0)) - 1
    text = f"Paid off a Marker for {UNDERWORLD_PAYOFF_COST}gc ({uf['markers']} remaining)."
    add_history(wb, text)
    return True, text


def roll_underworld_debt_call(
    wb: dict,
    call_roll: int | None = None,
    outcome_roll: int | None = None,
    who_roll: int | None = None,
) -> tuple[bool, str]:
    """Resolves the post-game debt-call table. By default the app rolls for
    you (pure bookkeeping — this isn't a table-play roll anyone's already
    made). Pass call_roll/outcome_roll/who_roll (each 1-20) to instead record
    dice actually rolled at the table; any left as None are still rolled by
    the app, so a player can report as much or as little of the physical roll
    as they want."""
    err = _underworld_favors_gate(wb)
    if err:
        return False, err
    for label, value in (("call", call_roll), ("table", outcome_roll), ("who", who_roll)):
        if value is not None and not (1 <= int(value) <= 20):
            return False, f"The {label} roll must be between 1 and 20."
    wiz = wb.setdefault("wizard", {})
    uf = wiz.setdefault("underworld_favors", {"markers": 0})
    markers = int(uf.get("markers", 0))
    if markers < 1:
        return False, "No Markers held — nothing to call in."
    call_roll = int(call_roll) if call_roll is not None else random.randint(1, 20)
    if call_roll > markers:
        text = f"No call this time (rolled {call_roll} vs. {markers} Marker(s) held)."
        add_history(wb, text)
        return True, text
    outcome_roll = int(outcome_roll) if outcome_roll is not None else random.randint(1, 20)
    paid_from_gold = 0
    # "Pay what you owe" (1-6) really does clear as many Markers as the Treasury
    # can cover, not just one: "The warband must immediately pay off as many
    # Underworld Markers (at 150gc each) as possible with the gold in its
    # Treasury" (Issue 3, Underworld Debts Table) — hence the loop.
    while outcome_roll <= 6 and uf["markers"] > 0 and int(wb.get("gold", 0)) >= UNDERWORLD_PAYOFF_COST:
        wb["gold"] = int(wb.get("gold", 0)) - UNDERWORLD_PAYOFF_COST
        uf["markers"] -= 1
        paid_from_gold += 1
    cascaded = outcome_roll <= 6 and paid_from_gold == 0
    if outcome_roll <= 6 and not cascaded:
        text = (
            f"Debt called in (rolled {call_roll} vs. {markers}; table roll {outcome_roll}): "
            f"paid off {paid_from_gold} Marker(s) from Treasury gold ({UNDERWORLD_PAYOFF_COST}gc each), "
            f"{uf['markers']} remaining."
        )
    elif outcome_roll <= 12 or cascaded:
        uf["markers"] = max(0, uf["markers"] - 1)
        text = (
            f"Debt called in (rolled {call_roll} vs. {markers}; table roll {outcome_roll}): "
            "sell a magic item from the vault to cover it — 1 Marker paid off "
            f"({uf['markers']} remaining)."
        )
    elif outcome_roll <= 18:
        text = (
            f"Debt called in (rolled {call_roll} vs. {markers}; table roll {outcome_roll}): "
            "warband members (not the wizard) miss the next game — remove 1 Marker per full "
            f"50gc of their combined base cost, then use \"Pay off a Marker\" to record it "
            f"({uf['markers']} currently held)."
        )
    else:
        who_roll = int(who_roll) if who_roll is not None else random.randint(1, 20)
        target = "wizard" if who_roll <= 5 else ("apprentice" if wb.get("apprentice") else "wizard")
        text = (
            f"Debt called in (rolled {call_roll} vs. {markers}; table roll {outcome_roll}): "
            f"the {target} is beaten and receives a permanent injury on top of any suffered "
            "in-game — roll and record it as usual."
        )
    add_history(wb, text)
    return True, text


# --- Spellcaster Magazine, Issue 5: Monster Hunting: For Fun and Profit -----
#
# The Master Monster Table (data/monster_hunting.json, via
# game_content.load_monster_hunting()) gives each monster an XP value and a
# harvestable prize — a gc-value item to sell, or a +1 spell/potion
# component. A kill is recorded first (its XP sits pending), then its prize
# may be claimed separately (sold, or given to the wizard/apprentice's
# component inventory) — a kill can be logged for the XP alone without ever
# claiming a prize. apply_monster_hunting_results() is the single settle-up
# button that banks the pending XP/gold and clears the log, the same way a
# player would tally results once after the game.


def _monster_hunting_gate(wb: dict) -> str | None:
    if "Spellcaster Magazine" not in enabled_sources(wb):
        return "Spellcaster Magazine is switched off; enable it under Additional Rules and Homerules first."
    hr = wb.get("homerules") or {}
    if not hr.get("monster_hunting_enabled"):
        return (
            "Monster Hunting needs its own homerule switched on under Additional Rules and "
            "Homerules first."
        )
    return None


def _monster_hunting_row(monster: str) -> dict | None:
    monster = (monster or "").strip().lower()
    for row in load_monster_hunting():
        if row["monster"].strip().lower() == monster:
            return row
    return None


MONSTER_HUNTING_RECORD_MODES = ("killed", "no_loot", "loot_only")


def record_monster_kill(wb: dict, monster: str, mode: str = "killed") -> tuple[bool, str]:
    """mode "killed" (default) records the full row: XP plus a claimable
    prize. "no_loot" is a kill that went unlooted (someone/something else got
    to the body first, you ran out of time, etc.) — XP only, no prize.
    "loot_only" is a prize harvested from a monster your warband didn't kill
    itself — the prize, claimable as normal, but no XP.

    With the "Replace Edition 1 Loot with Gold" homerule on, a prize the
    extractor flagged "known": False (targets a spell/potion this app has no
    record of) is swapped for a flat EDITION1_LOOT_GOLD_VALUE gc prize here,
    at record time, rather than at claim time."""
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    if mode not in MONSTER_HUNTING_RECORD_MODES:
        return False, "Unknown recording mode."
    row = _monster_hunting_row(monster)
    if row is None:
        return False, f"Unknown monster: {monster!r}."
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    xp = 0 if mode == "loot_only" else row["xp"]
    if mode == "no_loot":
        prize = {"name": None, "kind": "none", "target": None, "gold": 0, "known": True}
    else:
        prize = row["prize"]
        hr = wb.get("homerules") or {}
        if (
            hr.get("monster_hunting_edition1_loot_gold")
            and prize.get("kind") in ("spell", "potion")
            and not prize.get("known", True)
        ):
            prize = {
                "name": prize.get("name") or f"{row['monster']} (Edition 1 loot)",
                "kind": "gold",
                "target": None,
                "gold": EDITION1_LOOT_GOLD_VALUE,
                "known": True,
            }
    entry = {
        "id": uuid.uuid4().hex[:8],
        "monster": row["monster"],
        "xp": xp,
        "prize": prize,
        "claimed": False,
    }
    mh.setdefault("kills", []).append(entry)
    if mode == "no_loot":
        text = f"Recorded a kill: {row['monster']} ({xp:+d} XP pending, not looted)."
    elif mode == "loot_only":
        text = f"Recorded loot from {row['monster']} (looted, not killed by this warband — no XP)."
    else:
        text = f"Recorded a kill: {row['monster']} ({xp:+d} XP pending)."
    add_history(wb, text)
    return True, text


def remove_monster_kill(wb: dict, kill_id: str) -> tuple[bool, str]:
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    kills = mh.setdefault("kills", [])
    for i, k in enumerate(kills):
        if k.get("id") == kill_id:
            kills.pop(i)
            text = f"Removed the recorded {k['monster']} kill."
            add_history(wb, text)
            return True, text
    return False, "Kill not found."


def claim_monster_prize(wb: dict, kill_id: str, holder: str) -> tuple[bool, str]:
    """holder is "wizard"/"apprentice" for a component prize, or "sell" for a
    gc prize (gold prizes always go to the pending pool regardless of which
    of those three is passed, since there's nowhere else for them to go —
    "sell" is simply what the UI sends for a gold row)."""
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    if holder not in ("wizard", "apprentice", "sell"):
        return False, "Invalid holder."
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    kill = next((k for k in mh.get("kills", []) if k.get("id") == kill_id), None)
    if kill is None:
        return False, "Kill not found."
    if kill.get("claimed"):
        return False, "This kill's prize has already been claimed."
    prize = kill.get("prize") or {}
    kind = prize.get("kind", "none")
    if kind == "none":
        return False, f"{kill['monster']} has no harvestable prize."

    if kind == "gold":
        bonus = MONSTER_HUNTER_PRIZE_BONUS if expansions.monster_hunter_active(wb) else 0
        amount = int(prize.get("gold", 0)) + bonus
        mh.setdefault("prizes", []).append(
            {"id": uuid.uuid4().hex[:8], "name": prize.get("name") or kill["monster"], "gold": amount}
        )
        kill["claimed"] = True
        text = f"Claimed {prize.get('name') or kill['monster']} — {amount}gc pending settle-up."
        add_history(wb, text)
        return True, text

    # Spell/potion component.
    if holder == "sell":
        return False, "This prize is a component, not a sellable item."
    figure = wb.get("wizard") if holder == "wizard" else wb.get("apprentice")
    if not figure:
        return False, f"No {holder} on this warband."
    doses = MONSTER_HUNTER_COMPONENTS_PER_KILL if expansions.monster_hunter_active(wb) else 1
    capacity = expansions.component_capacity(wb, figure, holder)
    components = figure.setdefault("components", [])
    if len(components) + doses > capacity:
        return False, (
            f"{holder.capitalize()}'s component pouch can't hold {doses} more "
            f"(has {len(components)}/{capacity})."
        )
    for _ in range(doses):
        components.append(
            {
                "id": uuid.uuid4().hex[:8],
                "name": prize.get("name") or kill["monster"],
                "kind": kind,
                "target": prize.get("target"),
                "known": prize.get("known", True),
            }
        )
    kill["claimed"] = True
    text = f"Claimed {doses} dose(s) of {prize.get('name')} for the {holder} (+1 to {prize.get('target')})."
    add_history(wb, text)
    return True, text


def _component_holder(wb: dict, holder: str) -> dict | None:
    if holder == "wizard":
        return wb.get("wizard")
    if holder == "apprentice":
        return wb.get("apprentice")
    return None


def buy_component_bag(wb: dict) -> tuple[bool, str]:
    """Buys one Spell Component Bag into the warband's shared bought-budget.
    Capped at SPELL_COMPONENT_BAG_LIMIT bags per warband, per the book. Carry
    a bought bag by writing "Spell Component Bag" into the wizard's or
    apprentice's own item slots (like any other piece of gear) — see
    expansions.component_bag_credit() for how that's capped by this count."""
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    bought = int(mh.get("bags_bought", 0))
    if bought >= SPELL_COMPONENT_BAG_LIMIT:
        return False, f"Already own the maximum {SPELL_COMPONENT_BAG_LIMIT} {SPELL_COMPONENT_BAG_NAME}s."
    if wb.get("gold", 0) < SPELL_COMPONENT_BAG_COST:
        return False, f"Not enough gold (need {SPELL_COMPONENT_BAG_COST} gc, have {wb.get('gold', 0)} gc)."
    wb["gold"] = int(wb.get("gold", 0)) - SPELL_COMPONENT_BAG_COST
    mh["bags_bought"] = bought + 1
    text = (
        f"Bought a {SPELL_COMPONENT_BAG_NAME} for {SPELL_COMPONENT_BAG_COST}gc "
        f"({bought + 1}/{SPELL_COMPONENT_BAG_LIMIT} owned)."
    )
    add_history(wb, text)
    return True, text


def use_component(wb: dict, holder: str, component_id: str) -> tuple[bool, str]:
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    figure = _component_holder(wb, holder)
    if not figure:
        return False, f"No {holder} on this warband."
    components = figure.setdefault("components", [])
    for i, c in enumerate(components):
        if c.get("id") == component_id:
            components.pop(i)
            text = f"Used {c['name']} for +1 to {c.get('target') or 'the roll'}."
            add_history(wb, text)
            return True, text
    return False, "Component not found."


def discard_component(wb: dict, holder: str, component_id: str) -> tuple[bool, str]:
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    figure = _component_holder(wb, holder)
    if not figure:
        return False, f"No {holder} on this warband."
    components = figure.setdefault("components", [])
    for i, c in enumerate(components):
        if c.get("id") == component_id:
            components.pop(i)
            text = f"Discarded {c['name']}."
            add_history(wb, text)
            return True, text
    return False, "Component not found."


def apply_monster_hunting_results(wb: dict) -> tuple[bool, str]:
    """Settles the pending kill log: banks the total XP (via record_game_loot,
    so it goes through the same level-up/reversal path as any other after-game
    XP) and the total pending prize gold, then clears both lists."""
    err = _monster_hunting_gate(wb)
    if err:
        return False, err
    mh = wb.setdefault("monster_hunting", {"kills": [], "prizes": [], "bags_bought": 0})
    kills = mh.get("kills", [])
    prizes = mh.get("prizes", [])
    if not kills and not prizes:
        return False, "No monster kills or prizes to apply yet."
    total_xp = sum(int(k.get("xp", 0)) for k in kills)
    total_gold = sum(int(p.get("gold", 0)) for p in prizes)
    summary = record_game_loot(wb, total_gold, [], xp=total_xp)
    mh["kills"] = []
    mh["prizes"] = []
    return True, f"Monster Hunting settled: {summary}"


# --- Wizard states (Lich / Beastcrafter / Demonic Pact) ---------------------
#
# expansions.py holds the rules and the validation; these apply the result and
# write the campaign log.


def set_wizard_state(wb: dict, kind: str) -> tuple[bool, str]:
    """Put the wizard into a state, replacing whatever they were in before.

    The three plain states are mutually exclusive by the rules, so this is a
    plain assignment rather than an accumulation — taking one clears the
    others, which is exactly what Forgotten Pacts describes happening to an
    existing pact. Vampire is picked from this same dropdown but, unlike the
    other three, needs the one-time bookkeeping become_vampire() performs
    (spells lost, apprentice dismissed, a savepoint for revert_vampire()), so
    it's delegated there rather than handled by the generic assignment below.
    """
    if kind == expansions.STATE_VAMPIRE:
        return become_vampire(wb)
    ok, msg = expansions.can_enter_state(wb, kind, enabled_sources(wb))
    if not ok:
        return False, msg
    wiz = wb.setdefault("wizard", {})
    was = expansions.state_kind(wb)
    if was == expansions.STATE_VAMPIRE:
        return False, "Use \"Revert from Vampire\" to leave that state — it restores what a plain state change would discard."
    if was == kind:
        return False, f"Your wizard is already {expansions.STATE_LABELS[kind].lower()}."
    state = expansions.default_wizard_state()
    state["kind"] = kind
    if kind == expansions.STATE_BEASTCRAFTER:
        state["tier"] = 1
    wiz["state"] = state

    label = expansions.STATE_LABELS[kind]
    if kind == expansions.STATE_NONE:
        text = f"{wiz.get('name', 'The wizard')} is no longer {expansions.STATE_LABELS[was].lower()}."
    elif was == expansions.STATE_NONE:
        text = f"{wiz.get('name', 'The wizard')} became {label}."
    else:
        text = (
            f"{wiz.get('name', 'The wizard')} became {label}, "
            f"ending their time as {expansions.STATE_LABELS[was].lower()}."
        )
    add_history(wb, text)
    return True, text


def break_wizard_pact(wb: dict) -> tuple[bool, str]:
    """End a demonic pact, paying the 1 level + 1 Health per Sacrifice held.

    The level cost is charged as XP (G5) — burned via _apply_xp_delta, the
    same machinery add_wizard_xp uses — rather than only popping level_history,
    so the penalty actually sticks instead of leaving `earned` XP the player
    can immediately re-spend for free. The reported Health loss is computed
    from before/after values rather than the raw penalty, since a reversed
    level-up that happened to be a Health level also reduces Health.
    """
    if expansions.state_kind(wb) != expansions.STATE_PACT:
        return False, "Your wizard holds no pact."
    penalty = expansions.pact_break_penalty(wb)
    wiz = wb.setdefault("wizard", {})
    stats = wiz.setdefault("stats", deepcopy(WIZARD_BASE))
    level_before = int(wiz.get("level", 0))
    health_before = int(stats.get("health", 14))

    per_level = expansions.xp_per_level(wb)
    xp_cost = penalty["levels"] * per_level
    if xp_cost:
        _apply_xp_delta(
            wiz, -xp_cost, lambda: reverse_last_level_up(wb), None, "Wizard",
            per_level, expansions.max_wizard_level(wb),
        )
    if penalty["health"]:
        stats["health"] = max(1, int(stats.get("health", 14)) - penalty["health"])

    lost = level_before - int(wiz.get("level", 0))
    health_lost = health_before - int(stats.get("health", 14))
    wiz["state"] = expansions.default_wizard_state()
    text = (
        f"{wiz.get('name', 'The wizard')} broke their pact: "
        f"−{lost} level{'s' if lost != 1 else ''}, −{health_lost} Health."
    )
    add_history(wb, text)
    return True, text


def advance_beastcrafter(wb: dict) -> tuple[bool, str]:
    """Take the next Beastcrafter tier."""
    ok, msg = expansions.can_advance_beastcrafter(wb)
    if not ok:
        return False, msg
    wiz = wb.setdefault("wizard", {})
    state = wiz.setdefault("state", expansions.default_wizard_state())
    state["tier"] = int(state.get("tier") or 0) + 1
    name = expansions.BEASTCRAFTER_TIER_BY_N[state["tier"]]["name"]
    text = f"{wiz.get('name', 'The wizard')} advanced to {name}."
    add_history(wb, text)
    return True, text


def set_animal_feature(wb: dict, feature_id: str) -> tuple[bool, str]:
    """Pick the permanent Animal Feature a Beastcrafter III gains."""
    if expansions.beastcrafter_tier(wb) < 3:
        return False, "Only a Beastcrafter III may pick an Animal Feature."
    if feature_id not in expansions.ANIMAL_FEATURE_IDS:
        return False, "Unknown Animal Feature."
    wiz = wb.setdefault("wizard", {})
    state = wiz.setdefault("state", expansions.default_wizard_state())
    if state.get("feature") == feature_id:
        return False, "That feature is already chosen."
    state["feature"] = feature_id
    name = expansions.ANIMAL_FEATURE_BY_ID[feature_id]["name"]
    text = f"{wiz.get('name', 'The wizard')} gained the {name} Animal Feature."
    add_history(wb, text)
    return True, text


def _normalize_animal_mutation(target: dict) -> None:
    value = target.get("animal_mutation")
    if not isinstance(value, str) or value not in expansions.ANIMAL_MUTATION_BY_ID:
        target.pop("animal_mutation", None)


def _animal_mutation_target(
    wb: dict, kind: str, soldier_id: str | None
) -> tuple[dict | None, str]:
    """(record the mutation is stored on, name for the log), or (None, error)."""
    if kind == "horse":
        horse = wb.get("horse") or {}
        if not horse.get("owned"):
            return None, "The warband doesn't own a horse."
        return horse, "The warband's horse"
    soldier = next((s for s in wb.get("soldiers") or [] if s.get("id") == soldier_id), None)
    if soldier is None:
        return None, "Soldier not found."
    type_key = soldier.get("type_key", "")
    if kind == "companion" and type_key in SOLDIER_COMPANION_BY_TYPE_KEY:
        name = SOLDIER_COMPANION_BY_TYPE_KEY[type_key]["name"]
        return soldier.setdefault("companion", {}), f"{soldier.get('name', 'Soldier')}'s {name}"
    if kind == "soldier" and type_key in ANIMAL_TRAIT_TYPE_KEYS:
        return soldier, soldier.get("name", "Animal")
    return None, "Animal Mutation only works on animals."


def set_animal_mutation(
    wb: dict, kind: str, mutation_id: str, soldier_id: str | None = None
) -> tuple[bool, str]:
    """Animal Mutation (Into the Breeding Pits) on an animal soldier, a soldier's
    companion or the horse. Only the choice is stored; the stats follow from it."""
    hr = wb.get("homerules") or {}
    book = "Into the Breeding Pits"
    if book not in enabled_sources(wb) and not hr.get("disable_app_mechanics_enabled"):
        return False, f"{book} is switched off; enable it under Additional Rules and Homerules first."
    mutation = expansions.ANIMAL_MUTATION_BY_ID.get(mutation_id)
    if mutation is None:
        return False, "Pick what Animal Mutation changes."
    target, name = _animal_mutation_target(wb, kind, soldier_id)
    if target is None:
        return False, name
    if target.get("animal_mutation"):
        return False, f"{name} already has an Animal Mutation; an animal may only take one."
    target["animal_mutation"] = mutation_id
    text = f"{name} gained an Animal Mutation: {mutation['effect']}"
    add_history(wb, text)
    return True, text


def remove_animal_mutation(
    wb: dict, kind: str, soldier_id: str | None = None
) -> tuple[bool, str]:
    target, name = _animal_mutation_target(wb, kind, soldier_id)
    if target is None:
        return False, name
    if not target.pop("animal_mutation", None):
        return False, "No Animal Mutation to remove."
    text = f"Removed {name}'s Animal Mutation."
    add_history(wb, text)
    return True, text


def add_pact_tier(wb: dict, sacrifice: str, boon: str, demon: str = "") -> tuple[bool, str]:
    """Forge another pact tier: one Sacrifice paired with one Boon."""
    ok, msg = expansions.can_add_pact_tier(wb)
    if not ok:
        return False, msg
    if sacrifice not in expansions.PACT_SACRIFICE_IDS:
        return False, "Unknown Sacrifice."
    if boon not in expansions.PACT_BOON_IDS:
        return False, "Unknown Boon."
    wiz = wb.setdefault("wizard", {})
    state = wiz.setdefault("state", expansions.default_wizard_state())
    held = state.setdefault("pacts", [])
    if any(p.get("sacrifice") == sacrifice for p in held):
        return False, "That Sacrifice is already being paid."
    if any(p.get("boon") == boon for p in held):
        return False, "That Boon is already held."
    held.append({"sacrifice": sacrifice, "boon": boon})
    state["tier"] = len(held)
    if demon.strip():
        state["demon"] = demon.strip()
    s_name = expansions.PACT_SACRIFICE_BY_ID[sacrifice]["name"]
    b_name = expansions.PACT_BOON_BY_ID[boon]["name"]
    text = f"{wiz.get('name', 'The wizard')} forged a pact: {s_name} for {b_name}."
    add_history(wb, text)
    return True, text


def set_base_location(wb: dict, location_key: str) -> tuple[bool, str]:
    if location_key not in BASE_LOCATIONS:
        return False, "Unknown base location."
    old = (wb.get("base") or {}).get("location", "none")
    base = wb.setdefault("base", empty_base())
    if old == location_key:
        return True, "Base location unchanged."
    # Changing base loses upgrades (2e p.106)
    lost = list(base.get("resources") or [])
    base["location"] = location_key
    if location_key == "none":
        base["resources"] = []
        text = "Base cleared (no location)."
    else:
        if lost and old != "none":
            base["resources"] = []
            text = (
                f"Base moved to {BASE_LOCATIONS[location_key]['name']}. "
                f"Previous upgrades lost ({len(lost)})."
            )
        else:
            text = f"Base established: {BASE_LOCATIONS[location_key]['name']}."
    add_history(wb, text)
    return True, text


def buy_base_resource(wb: dict, resource_key: str) -> tuple[bool, str]:
    info = BASE_RESOURCES.get(resource_key)
    if not info:
        return False, "Unknown base resource."
    src = info.get("source", "Core Rules")
    if src not in enabled_sources(wb):
        return False, (
            f"{info['name']} is from {src}; enable that source under "
            "Additional Rules and Homerules first."
        )
    base = wb.setdefault("base", empty_base())
    if base.get("location", "none") == "none":
        return False, "Establish a base location first (free)."
    owned = base.setdefault("resources", [])
    if resource_key in owned and not info.get("repeatable"):
        return False, f"Already own {info['name']} (each type once)."
    cost = int(info["cost"])
    if int(wb.get("gold", 0)) < cost:
        return False, f"Need {cost} gc for {info['name']}."
    wb["gold"] = int(wb["gold"]) - cost
    owned.append(resource_key)
    count = owned.count(resource_key)
    suffix = f" (now own {count})" if info.get("repeatable") and count > 1 else ""
    text = f"Purchased base resource {info['name']} for {cost} gc{suffix}."
    add_history(wb, text)
    return True, text


def sell_or_remove_base_resource(wb: dict, resource_key: str, refund: bool = False) -> tuple[bool, str]:
    base = wb.setdefault("base", empty_base())
    owned = base.setdefault("resources", [])
    if resource_key not in owned:
        return False, "Resource not owned."
    info = BASE_RESOURCES.get(resource_key, {"name": resource_key, "cost": 0})
    owned.remove(resource_key)
    if refund:
        half = int(info.get("cost", 0)) // 2
        wb["gold"] = int(wb.get("gold", 0)) + half
        text = f"Removed {info['name']} (refunded {half} gc)."
    else:
        text = f"Removed base resource {info['name']}."
    add_history(wb, text)
    return True, text


# Core Rules p.106, the post-game half of the Base Location Table. Only these
# five do anything after a game. The Inn's extra soldier is a roster slot, the
# Temple/Crypt/Tower casting bonuses are applied at the table (CNs are never
# rewritten — see CLAUDE.md), and the Brewery's +1 Will is a roster effect
# toggled on the Home base card. "flat" grants a fixed amount with nothing to
# roll; "roll" resolves one d20.
BASE_POST_GAME = {
    "laboratory": {"kind": "flat", "summary": "+20 XP for the wizard."},
    "brewery": {"kind": "flat", "summary": "+20 gc from the sale of excess stock."},
    "temple": {"kind": "roll", "summary": "Roll a die: on 16+ gain a free potion of healing."},
    "library": {
        "kind": "roll",
        "summary": "Roll a die: 15-18 a random scroll, 19-20 a random grimoire.",
    },
    "treasury": {
        "kind": "roll",
        "summary": (
            "Roll a die to open a vault: 2-16 gains that many gc, 17-18 gains "
            "that many +100, 19-20 finds a treasure (roll it as a secured treasure)."
        ),
    },
}

BASE_POST_GAME_LABORATORY_XP = 20
BASE_POST_GAME_BREWERY_GOLD = 20


def base_post_game_effect(wb: dict) -> dict | None:
    """The current base location's post-game effect, or None. Feeds the
    After-the-game card's Base block."""
    loc_key = (wb.get("base") or {}).get("location", "none")
    entry = BASE_POST_GAME.get(loc_key)
    if not entry:
        return None
    return {"key": loc_key, "name": BASE_LOCATIONS[loc_key]["name"], **entry}


def apply_base_post_game(wb: dict, die: int | None = None) -> tuple[bool, str]:
    """Bank the base location's after-game result (Core Rules p.106).

    Like roll_underworld_debt_call(), the app rolls by default and accepts a
    `die` the player already threw at the table. Nothing here is once-per-game
    enforced: the app tracks no games, so the button is simply pressed once
    per game by the player.
    """
    effect = base_post_game_effect(wb)
    if effect is None:
        return False, "This base location grants nothing after a game."
    if die is not None and not (1 <= int(die) <= 20):
        return False, "The die roll must be between 1 and 20."
    key = effect["key"]

    if key == "laboratory":
        wiz = wb.setdefault("wizard", {})
        ok, msg = _apply_xp_delta(
            wiz,
            BASE_POST_GAME_LABORATORY_XP,
            lambda: reverse_last_level_up(wb),
            None,
            "Wizard",
            expansions.xp_per_level(wb),
            expansions.max_wizard_level(wb),
        )
        text = f"Laboratory: +{BASE_POST_GAME_LABORATORY_XP} XP. {msg}" if ok else msg
        add_history(wb, text)
        return True, text

    if key == "brewery":
        adjust_gold(wb, BASE_POST_GAME_BREWERY_GOLD, "Brewery sales")
        text = f"Brewery: +{BASE_POST_GAME_BREWERY_GOLD} gc from excess stock."
        add_history(wb, text)
        return True, text

    roll = int(die) if die is not None else random.randint(1, 20)

    if key == "temple":
        if roll >= 16:
            add_vault_item(wb, "Potion of Healing", source="base")
            text = f"Temple (rolled {roll}): a free potion of healing."
        else:
            text = f"Temple (rolled {roll}): nothing this time."
    elif key == "library":
        if 15 <= roll <= 18:
            add_vault_item(wb, "Scroll (random)", source="base")
            text = f"Library (rolled {roll}): a random scroll."
        elif roll >= 19:
            add_vault_item(wb, "Grimoire (random)", source="base")
            text = f"Library (rolled {roll}): a random grimoire."
        else:
            text = f"Library (rolled {roll}): nothing this time."
    else:  # treasury
        if roll >= 19:
            add_vault_item(wb, "Treasure (roll as secured treasure)", source="base")
            text = f"Treasury (rolled {roll}): a treasure — roll it as a secured treasure."
        elif roll >= 17:
            gained = roll + 100
            adjust_gold(wb, gained, "Treasury vault")
            text = f"Treasury (rolled {roll}): +{gained} gc."
        elif roll >= 2:
            adjust_gold(wb, roll, "Treasury vault")
            text = f"Treasury (rolled {roll}): +{roll} gc."
        else:
            text = f"Treasury (rolled {roll}): the vault stays shut."
    add_history(wb, text)
    return True, text


def set_inn_resident(wb: dict, soldier_id: str) -> tuple[bool, str]:
    """Record which soldier stays at the Inn this game (Core Rules p.106).
    An empty id clears it; the book lets the choice change between games."""
    if not expansions.inn_extra_slot(wb):
        return False, "Your base is not an Inn."
    soldiers = wb.get("soldiers") or []
    if soldier_id and not any(s.get("id") == soldier_id for s in soldiers):
        return False, "No such soldier."
    for s in soldiers:
        s["at_inn"] = s.get("id") == soldier_id and bool(soldier_id)
    if not soldier_id:
        text = "Nobody is staying at the Inn."
    else:
        who = next(s for s in soldiers if s.get("id") == soldier_id)
        text = f"{who.get('name') or 'A soldier'} stays at the Inn and misses the next game."
    add_history(wb, text)
    return True, text


def set_brewery_will(wb: dict, on: bool) -> tuple[bool, str]:
    """Toggle the Brewery's +1 Will for every soldier."""
    base = wb.setdefault("base", empty_base())
    if base.get("location") != "brewery":
        return False, "Your base is not a Brewery."
    base["brewery_will"] = bool(on)
    text = (
        "Brewery: soldiers get +1 Will."
        if base["brewery_will"]
        else "Brewery: the +1 Will is off."
    )
    add_history(wb, text)
    return True, text


def base_summary(wb: dict) -> dict:
    base = wb.get("base") or empty_base()
    loc_key = base.get("location", "none")
    loc = BASE_LOCATIONS.get(loc_key, BASE_LOCATIONS["none"])
    resources = []
    for key in base.get("resources") or []:
        info = BASE_RESOURCES.get(key)
        if info:
            resources.append({"key": key, **info})
    return {
        "location_key": loc_key,
        "location_name": loc["name"],
        "location_effects": loc["effects"],
        "resources": resources,
        "notes": base.get("notes", ""),
    }


def recruit_preview(wb: dict, type_key: str) -> dict:
    """Info for hire UI: cost, whether affordable, limit warnings."""
    info = get_soldier(type_key) or {}
    cost = expansions.soldier_cost(wb, info, type_key)
    active = soldier_count(wb)
    specs = specialist_count(wb)
    is_spec = info.get("category") == "specialist"
    gold = int(wb.get("gold", 0))
    return {
        "cost": cost,
        "affordable": gold >= cost,
        "gold_after": gold - cost,
        "soldiers_after": active + 1,
        "specialists_after": specs + (1 if is_spec else 0),
        "hits_soldier_limit": active >= expansions.max_soldiers(wb),
        "hits_specialist_limit": is_spec and specs >= expansions.max_specialists(wb),
        "category": info.get("category", "standard"),
        "name": info.get("name", type_key),
    }
