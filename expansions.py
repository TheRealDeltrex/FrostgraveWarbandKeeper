"""Supplement rules: the three wizard states and the numbers they change.

Frostgrave's supplements each add a long-term state a wizard can enter — Lichdom
(Thaw of the Lich Lord), the Beastcrafter track (Into the Breeding Pits) and a
Demonic Pact (Forgotten Pacts). They are mutually exclusive by the rules: a wizard
cannot pact while a Lich or Beastcrafter, and gaining either of those breaks an
existing pact.

Each state changes numbers the rest of the app reads straight from module
constants (XP per level, soldier cost, the soldier cap, level-up options). Those
call sites go through the hooks here instead, so a warband with no state set —
which is every warband that existed before this module — behaves exactly as it
did before.

This module deliberately knows nothing about persistence: it reads warband dicts
and returns values. warband_store owns the mutations and the campaign log.
"""

from __future__ import annotations

import re

import game_content
from frostgrave_data import (
    APPRENTICE_ITEM_SLOTS,
    BASE_LOCATIONS,
    BASE_RESOURCES,
    CARGO_TRANSPORT_BASE_CAPACITY,
    CARGO_TRANSPORT_UPGRADES,
    COMPONENT_POUCH_CAPACITY,
    CUSTOM_SOLDIER_PREFIX,
    CUSTOM_SOLDIER_SOURCE,
    FIN_DALKA_ITEM_NAME,
    FIRE_GIANT_HEALTH_CAP,
    FIRE_GIANT_WIZARD_BASE,
    FIRE_GIANT_XP_PER_LEVEL,
    HORSE_MOUNT_STAT_DELTA,
    HORSE_UPGRADE_BY_ID,
    HUNGER_STAT_PENALTY,
    KENNEL_ELIGIBLE_TYPE_KEYS,
    LEGENDARY_SOLDIER_BASE_MAX,
    LEGENDARY_SOLDIER_LEVEL_STEP,
    LEGENDARY_SOLDIER_MAX_CAP,
    LEGENDARY_SOLDIER_TYPE_KEYS,
    LEVEL_UP_OPTIONS,
    MAX_SOLDIERS,
    MAX_SPECIALISTS,
    MAX_WIZARD_LEVEL,
    MONSTER_HUNTER_TYPE_KEY,
    POTION_MASTER_TYPE_KEY,
    RANGIFER_HIRE_SURCHARGE,
    RANGIFER_MAX_SOLDIERS,
    RANGIFER_STAT_CAPS,
    RANGIFER_XP_PER_LEVEL,
    RIDERLESS_HORSE_STATS,
    SOLDIER_ITEM_SLOTS,
    SPELL_COMPONENT_BAG_CAPACITY,
    SPELL_COMPONENT_BAG_NAME,
    SUPPLY_CARRY_CAPACITY_BASE,
    VAMPIRE_HEALTH_CAP,
    VAMPIRE_WILL_CAP,
    VAMPIRE_XP_PER_LEVEL,
    WIZARD_ITEM_SLOTS,
    WIZARD_MIN_CASTING_NUMBER_DEFAULT,
    WIZARD_STAT_LIMITS_DEFAULT,
    XP_PER_LEVEL,
    animal_companion_type_keys,
    construct_type_keys,
    get_soldier,
    giant_blooded_eligible_type_keys,
    is_custom_spell,
)

# Internal sentinel for an "unlimited" wizard level cap — plain int rather than
# float('inf') so it stays a normal int everywhere it flows (level_from_xp(),
# comparisons, JSON round-tripping via save/load).
WIZARD_LEVEL_UNCAPPED = 100_000

# --- The states -------------------------------------------------------------

STATE_NONE = "none"
STATE_LICH = "lich"
STATE_BEASTCRAFTER = "beastcrafter"
STATE_PACT = "pact"
STATE_VAMPIRE = "vampire"

WIZARD_STATES = [STATE_NONE, STATE_LICH, STATE_BEASTCRAFTER, STATE_PACT, STATE_VAMPIRE]

STATE_LABELS = {
    STATE_NONE: "Ordinary wizard",
    STATE_LICH: "Lich",
    STATE_BEASTCRAFTER: "Beastcrafter",
    STATE_PACT: "Pact-holder",
    STATE_VAMPIRE: "Vampire (transformed)",
}

# Which source book has to be switched on for a state to be available at all.
STATE_SOURCE = {
    STATE_LICH: "Thaw of the Lich Lord",
    STATE_BEASTCRAFTER: "Into the Breeding Pits",
    STATE_PACT: "Forgotten Pacts",
    STATE_VAMPIRE: "Blood Legacy",
}


def default_wizard_state() -> dict:
    return {
        "kind": STATE_NONE,
        "tier": 0,  # Beastcrafter I–III; number of pact tiers held
        "feature": None,  # Beastcrafter III animal feature id
        "demon": "",  # pact: the demon whose True Name was found
        "pacts": [],  # pact: [{"sacrifice": id, "boon": id}, ...], one per tier
        # vampire: {"school", "spells", "apprentice", "max_soldiers"} as they
        # stood immediately before become_vampire() ran, so revert_vampire()
        # can restore them exactly. None unless the wizard is/was a Vampire.
        "vampire_savepoint": None,
    }


def wizard_state(wb: dict) -> dict:
    return (wb.get("wizard") or {}).get("state") or default_wizard_state()


def state_kind(wb: dict) -> str:
    kind = wizard_state(wb).get("kind") or STATE_NONE
    return kind if kind in WIZARD_STATES else STATE_NONE


def is_lich(wb: dict) -> bool:
    return state_kind(wb) == STATE_LICH


def is_fire_giant(wb: dict) -> bool:
    """Blood Legacy's Fire Giant Wizard — a school (like a race marker), not a
    wizard state: unlike Lich/Beastcrafter/Pact it replaces the wizard's base
    stat line outright rather than layering on top of an ordinary human one,
    so it's set once at creation via the wizard's own `school` field instead
    of `state.kind`. See warband_store.playable_schools()/empty_wizard()."""
    return (wb.get("wizard") or {}).get("school") == "Fire Giant"


def is_vampire(wb: dict) -> bool:
    """Blood Legacy's Vampire Wizard — same "school marker, not a wizard
    state" reasoning as is_fire_giant(); it uses the ordinary wizard's base
    stat line (WIZARD_BASE), unlike Fire Giant, so only its caps/leveling/
    spell restrictions differ."""
    return (wb.get("wizard") or {}).get("school") == "Vampire"


def is_rangifer_shaman(wb: dict) -> bool:
    """Spellcaster Magazine's Rangifer Shaman — same "school marker, not a
    wizard state" reasoning as is_fire_giant()/is_vampire(); it uses its own
    base stat line (RANGIFER_WIZARD_BASE) and its own XP/stat-cap/spell-list
    rules. See warband_store.playable_schools()/empty_wizard()."""
    return (wb.get("wizard") or {}).get("school") == "Rangifer"


def wizard_portrait_state(wb: dict) -> str | None:
    """The `state` arg for default_portrait_name()/resolve_portrait_path() for
    this wizard, or None for the plain art. A Fire Giant or Rangifer Shaman
    can independently become a Lich (state.kind, separate from the school
    marker); there's no combined portrait for that, so the school art wins."""
    if is_vampire(wb):
        return "vampire"
    if is_fire_giant(wb):
        return "fire_giant"
    if is_rangifer_shaman(wb):
        return "rangifer_shaman"
    if is_lich(wb):
        return "lich"
    return None


def beastcrafter_tier(wb: dict) -> int:
    """0 if the wizard isn't a Beastcrafter, else the tier (1–3) reached."""
    if state_kind(wb) != STATE_BEASTCRAFTER:
        return 0
    return max(0, min(len(BEASTCRAFTER_TIERS), int(wizard_state(wb).get("tier") or 0)))


def pact_tiers(wb: dict) -> list[dict]:
    """The {sacrifice, boon} pairs held, one per pact tier."""
    if state_kind(wb) != STATE_PACT:
        return []
    return [p for p in wizard_state(wb).get("pacts") or [] if isinstance(p, dict)]


# --- Lichdom (Thaw of the Lich Lord) ----------------------------------------

LICH_XP_PER_LEVEL = 150
# A Lich's Will caps at +10 and Health at 25. Nothing else about the wizard is
# capped in core, so these are the only two entries.
LICH_STAT_CAPS = {"will": 10, "health": 25}
# "May never raise Fight or Shoot on level-up."
LICH_FORBIDDEN_LEVELUP = {"fight", "shoot"}
# Transcendence is a Perilous Dark spell the app doesn't carry yet; listed so the
# restriction holds automatically if it is ever added.
LICH_FORBIDDEN_SPELLS = {"Familiar", "Transcendence"}
# The rangifer "will leave if any undead join the warband", and both a Lich
# and a Vampire are Undead — reused by is_vampire()'s soldier_state_block too.
LICH_BLOCKED_SOLDIERS = {"rangifer"}

# Casting Lichdom (CN 20, Out of Game) and missing. The app records the outcome
# rather than rolling it; the player applies the penalty through the existing
# XP / level-reversal controls.
LICH_FAILURE_TABLE = [
    {"missed_by": "1–5", "penalty": "−1 level, −1 Health stat."},
    {"missed_by": "6–10", "penalty": "−3 levels, −2 Health, −1 Will, 1 random permanent injury."},
    {"missed_by": "11–15", "penalty": "−5 levels, −3 Health, −2 Will, 2 random permanent injuries."},
    {"missed_by": "16–20", "penalty": "−8 levels, −6 Health, −2 Will, 3 random permanent injuries."},
    {"missed_by": "21+", "penalty": "The wizard's soul is lost — unrecoverable by any means."},
]

LICH_NOTES = [
    "Subject to all undead rules, but immune to Control Undead, Poison Dart, Restore Life "
    "and the Elixir of Life.",
    "Heal, Miraculous Cure and Restore Life only affect undead.",
    "Animal Companion yields undead animals.",
    "May still have an apprentice (fully human and unaffected) and recruits soldiers as normal.",
]


# --- Beastcrafter (Into the Breeding Pits) ----------------------------------

# Drinking the Elixir of the Beastcrafter converts a level-up into one of these
# stacking tiers instead of a normal advancement.
BEASTCRAFTER_TIERS = [
    {
        "tier": 1,
        "name": "Beastcrafter I",
        "min_level": 5,
        "surcharge": 2,
        "summary": (
            "+1 to cast Control Animal; adds boar and ice spider to the Animal Companion "
            "options; soldiers cost +2gc."
        ),
    },
    {
        "tier": 2,
        "name": "Beastcrafter II",
        "min_level": 10,
        "surcharge": 10,
        "summary": (
            "+1 to cast Animal Companion; up to 2 companions per spellcaster; may learn "
            "Animal Manipulation; soldiers cost +10gc."
        ),
    },
    {
        "tier": 3,
        "name": "Beastcrafter III",
        "min_level": 15,
        "surcharge": 20,
        "summary": (
            "May learn Animal Mutation; picks one permanent Animal Feature; soldiers cost +20gc."
        ),
    },
]

BEASTCRAFTER_TIER_BY_N = {t["tier"]: t for t in BEASTCRAFTER_TIERS}

# One permanent pick at tier III. Fast and Scales are real stat changes; the rest
# are situational and only described.
ANIMAL_FEATURES = [
    {
        "id": "claws",
        "name": "Claws",
        "effect": "Always counts as armed with a hand weapon.",
        "stat": None,
        "amount": 0,
    },
    {"id": "fast", "name": "Fast", "effect": "+1 Move.", "stat": "move", "amount": 1},
    {
        "id": "night_vision",
        "name": "Night Vision",
        "effect": "+6\" maximum line of sight when darkness limits it.",
        "stat": None,
        "amount": 0,
    },
    {
        "id": "poison_resistance",
        "name": "Poison Resistance",
        "effect": "While poisoned: a free Will roll (TN 10) each activation cures it.",
        "stat": None,
        "amount": 0,
    },
    {"id": "scales", "name": "Scales", "effect": "+1 Armour.", "stat": "armour", "amount": 1},
    {
        "id": "wings",
        "name": "Wings",
        "effect": "Never takes falling damage; may move 1\" horizontally for each full inch he falls.",
        "stat": None,
        "amount": 0,
    },
]

ANIMAL_FEATURE_IDS = {f["id"] for f in ANIMAL_FEATURES}
ANIMAL_FEATURE_BY_ID = {f["id"]: f for f in ANIMAL_FEATURES}

# Animal Mutation: one of these per animal, once, always with -1 Will.
ANIMAL_MUTATIONS = [
    {"id": "move", "name": "+1 Move", "effect": "+1 Move, -1 Will."},
    {"id": "fight", "name": "+1 Fight", "effect": "+1 Fight, -1 Will."},
    {"id": "armour", "name": "+1 Armour", "effect": "+1 Armour, -1 Will."},
    {
        "id": "treasure",
        "name": "Carries treasure",
        "effect": "May pick up and carry treasure like any other soldier, -1 Will.",
    },
]
ANIMAL_MUTATION_BY_ID = {m["id"]: m for m in ANIMAL_MUTATIONS}

# Companion types the Beastcrafter track unlocks, and the tier that does it.
BEASTCRAFTER_COMPANIONS = {"companion_boar": 1, "companion_ice_spider": 1}

# Spells gated on a Beastcrafter tier rather than only on their source book.
BEASTCRAFTER_SPELLS = {"Animal Manipulation": 2, "Animal Mutation": 3}

# Tier II: "up to 2 companions per caster".
BEASTCRAFTER_COMPANIONS_PER_CASTER = 2


# --- Demonic Pacts (Forgotten Pacts) ----------------------------------------

# A wizard may forge a pact at level 10, a second at 25, a third at 50 (max).
PACT_TIER_LEVELS = [10, 25, 50]
PACT_MAX_TIERS = len(PACT_TIER_LEVELS)

# Forging requires a demon's True Name, which is treasure-only and never bought.
PACT_TRUE_NAME_ITEM = "True Name"

PACT_SACRIFICES = [
    {"id": "blood", "name": "Blood", "cost": "Start each game at −4 Health."},
    {
        "id": "tithing",
        "name": "Tithing",
        "cost": "Discard one treasure token after the game, or pay 10gc if none was found.",
    },
    {
        "id": "worship",
        "name": "Worship",
        "cost": "One warband member must sit out the game performing devotions.",
    },
    {
        "id": "arcane_energy",
        "name": "Arcane Energy",
        "cost": "A randomly chosen known spell may not be cast this game.",
    },
    {
        "id": "prayer",
        "name": "Prayer",
        "cost": "The wizard's first activation is limited to a single movement action.",
    },
]

PACT_BOONS = [
    {
        "id": "demonic_endurance",
        "name": "Demonic Endurance",
        "effect": "Never treated as Wounded below 5 Health.",
    },
    {
        "id": "demonic_power",
        "name": "Demonic Power",
        "effect": "Roll a random Minor Demonic Attribute for the wizard.",
    },
    {"id": "lost_secrets", "name": "Lost Secrets", "effect": "Reroll one treasure-table result per game."},
    {
        "id": "pentaculum",
        "name": "Pentaculum",
        "effect": (
            "Bind Demon can imprison the demon in an amulet, discardable for +3 to an "
            "Out of Game Casting Roll."
        ),
    },
    {
        "id": "twist_of_fate",
        "name": "Twist of Fate",
        "effect": "Once per game, reroll any one die roll made by your warband.",
    },
    {
        "id": "chilopendra_soldier",
        "name": "Chilopendra Soldier",
        "effect": "(Tiszirain pact only) add a willing chilopendra to the warband as a soldier slot.",
    },
]

PACT_SACRIFICE_IDS = {s["id"] for s in PACT_SACRIFICES}
PACT_BOON_IDS = {b["id"] for b in PACT_BOONS}
PACT_SACRIFICE_BY_ID = {s["id"]: s for s in PACT_SACRIFICES}
PACT_BOON_BY_ID = {b["id"]: b for b in PACT_BOONS}

# The one boon with a mechanical effect on warband size.
BOON_EXTRA_SOLDIER = "chilopendra_soldier"
# ...and the soldier it lets you field.
PACT_BOON_SOLDIERS = {"chilopendra": BOON_EXTRA_SOLDIER}


# --- Treasure-gated content -------------------------------------------------

# Soldiers that join only because a particular item is in the vault. Matched the
# same loose way as the True Name, since vault items are typed by hand.
#
# The rangifer troop types (Spellcaster Magazine, Issue 3) are only fieldable
# via the Book of the Rangifer (Thaw of the Lich Lord). The Rangifer Boar is
# excluded here — it only comes with a Rangifer Shaman's own hide, not the
# Book of the Rangifer — and is blocked outright below instead. A Rangifer
# Shaman needs neither gate for their own kind — see is_rangifer_shaman()'s
# carve-outs in soldier_state_block() below.
RANGIFER_TROOP_TYPE_KEYS = frozenset({
    "rangifer",
    "rangifer_ambusher",
    "rangifer_charger",
    "rangifer_herdsman",
    "rangifer_hewer",
    "rangifer_hurler",
    "rangifer_packdeer",
    "rangifer_war_leader",
    "rangifer_boar",
})

# The Issue 3 troop types whose catalog cost has the +80gc ordinary-wizard
# surcharge baked in (RANGIFER_HIRE_SURCHARGE) — everything above except the
# Boar (never hireable by an ordinary wizard) and the plain "rangifer"
# (Thaw of the Lich Lord, priced separately). See soldier_cost().
RANGIFER_SURCHARGED_TYPE_KEYS = RANGIFER_TROOP_TYPE_KEYS - {"rangifer", "rangifer_boar"}

VAULT_ITEM_SOLDIERS = {
    "collegium_porter": "Porter Control Rod",
    "rangifer": "Book of the Rangifer",
    "rangifer_ambusher": "Book of the Rangifer",
    "rangifer_charger": "Book of the Rangifer",
    "rangifer_herdsman": "Book of the Rangifer",
    "rangifer_hewer": "Book of the Rangifer",
    "rangifer_hurler": "Book of the Rangifer",
    "rangifer_packdeer": "Book of the Rangifer",
    "rangifer_war_leader": "Book of the Rangifer",
    # The Red King's Random Recruit Table III bestiary hires (see
    # frostgrave_data.SOLDIERS' "werewolf" comment) — each names its own
    # magic-item prerequisite in its own flavor text.
    "werewolf": "Book of the Werewolf",
    "snow_troll": "Troll Shackles",
    "foulhorn": "Book of the Foulhorn",
    # Fireheart's Book of the Construct (p.71-72): the item found/bought is
    # generically named, but names one specific construct type via its own
    # sub-table roll — "there are actually numerous different Books of the
    # Construct, each giving instructions on how to build and animate a
    # specific type of construct." A vault item is hand-typed free text (see
    # has_vault_item's substring match above), so CONSTRUCT_BOOK_VARIANT_NAMES
    # below gives each roll result its own suggested name (e.g. "Book of the
    # Construct (Blade-Dog)") — a player records which one they actually
    # rolled, and only that result's construct type(s) unlock. also
    # requires_spell="Animate Construct" (frostgrave_data.SOLDIERS), so
    # add_soldier needs both gates satisfied.
    "blade_dog": "Book of the Construct (Blade-Dog)",
    "glass_man": "Book of the Construct (Glass Man)",
    "glass_man_large": "Book of the Construct (Glass Man)",
    "candle_jack": "Book of the Construct (Candle-Jack)",
    "candle_jack_two_handed": "Book of the Construct (Candle-Jack)",
    "candle_jack_large": "Book of the Construct (Candle-Jack)",
    "candle_jack_large_two_handed": "Book of the Construct (Candle-Jack)",
    "demonic_prison": "Book of the Construct (Demonic Prison)",
    "construct_of_burden": "Book of the Construct (Construct of Burden)",
}

# The five sub-table results a "Book of the Construct" can roll (Fireheart
# p.72's Book of the Construct Table), offered as vault "Add item" / loot
# picker suggestions alongside the plain catalog name — see the
# VAULT_ITEM_SOLDIERS comment above for why a specific name is required rather
# than the bare "Book of the Construct".
CONSTRUCT_BOOK_VARIANT_NAMES = [
    "Book of the Construct (Blade-Dog)",
    "Book of the Construct (Glass Man)",
    "Book of the Construct (Candle-Jack)",
    "Book of the Construct (Demonic Prison)",
    "Book of the Construct (Construct of Burden)",
]

# Not a real sub-table result — an app-only convenience item that satisfies
# every specific Book of the Construct gate at once (see soldier_state_block's
# vault-item check above). Covers scenarios/campaigns that call for a
# construct type the sub-table roll didn't happen to produce, and is handy for
# testing every type without rolling five separate books.
CONSTRUCT_BOOK_ALL_NAME = "Book of the Construct (All)"

# All six Book of the Construct vault-item suggestions together (the five
# rolled results plus the app-only "All" convenience item) — what app.py
# offers on the Vault "Add item" field and the loot picker under Fireheart.
CONSTRUCT_BOOK_SUGGESTED_NAMES = [*CONSTRUCT_BOOK_VARIANT_NAMES, CONSTRUCT_BOOK_ALL_NAME]

# The bare catalog name is never offered as a suggestion. Fireheart's own item
# carries it, but recording it satisfies no gate — has_vault_item() needs the
# specific sub-table result (CONSTRUCT_BOOK_VARIANT_NAMES), so the generic name
# is a dead end that reads as a construct that refuses to unlock. The Frostgrave
# Folio prints the identical name for an unrelated item (Enchant Weapon on a
# construct, not construct-building), and the pickers dedupe by name, so the two
# would merge into one entry either way. Both are dropped and the Folio's is
# offered under the disambiguated name below; /reference still shows each book's
# own printed name from magic_items.json.
# The Perilous Dark p.79: a bane weapon found or bought is resolved by two
# rolls — its weapon type (1-14 hand weapon, 15-20 two-handed) and the creature
# it was built to kill. It does double damage against that creature and counts
# as an ordinary magic weapon against everything else, so *which* bane weapon a
# figure carries is real, printable state: enumerated the same way
# CONSTRUCT_BOOK_VARIANT_NAMES is, rather than left to the vault's free text.
BANE_WEAPON_TYPES = ["Hand Weapon", "Two-Handed Weapon"]
BANE_WEAPON_TARGETS = [
    "Wraith",
    "Vampire",
    "Frost Giants",
    "Giant Worms",
    "Snow Trolls",
    "Werewolves",
]
BANE_WEAPON_VARIANT_NAMES = [
    f"Bane Weapon ({weapon}, {target})"
    for weapon in BANE_WEAPON_TYPES
    for target in BANE_WEAPON_TARGETS
]
BANE_WEAPON_BASE_NAME = "Bane Weapon"

CONSTRUCT_BOOK_BASE_NAME = "Book of the Construct"
CONSTRUCT_BOOK_FOLIO_NAME = "Book of the Construct (Folio)"

# Never hireable on its own — only a Rangifer Shaman's hide brings one, see
# the VAULT_ITEM_SOLDIERS comment above.
NEVER_HIREABLE_SOLDIERS = {"rangifer_boar"}

# The remaining two Random Recruit Table III bestiary hires (see
# frostgrave_data.SOLDIERS' "werewolf" comment) have no magic-item
# prerequisite at all — a genuine random-encounter/campaign result, not
# something a wizard can go acquire. Unlike VAULT_ITEM_SOLDIERS above, this
# is NOT a hire gate (soldier_state_block() doesn't consult it — nothing
# stops hiring them directly). app.py's "Hired by special condition" panel
# uses this set to keep them disabled there unless Ragged Warbands (the
# homerule that actually puts Random Recruit Table results in play) is
# switched on, or the "disable app mechanics" escape hatch is.
RANDOM_ONLY_SOLDIER_TYPE_KEYS = {"vampire", "minor_demon"}

# Soldier types kept out of the ordinary "Hire soldier" table because
# something beyond gold/cap gates them: a vault item (VAULT_ITEM_SOLDIERS), a
# pact boon (PACT_BOON_SOLDIERS), a Beastcrafter tier (BEASTCRAFTER_COMPANIONS),
# the wizard's undead state (LICH_BLOCKED_SOLDIERS), not being directly
# hireable at all (NEVER_HIREABLE_SOLDIERS), or only being a genuine
# random-encounter result (RANDOM_ONLY_SOLDIER_TYPE_KEYS). app.py's "Hired by
# special condition" panel lists these instead, whether or not the gate is
# currently satisfied — the Rangifer Boar included, alongside the other
# rangifer troop types, even though it never becomes hireable.
SPECIALLY_GATED_SOLDIERS = (
    set(VAULT_ITEM_SOLDIERS)
    | set(PACT_BOON_SOLDIERS)
    | set(BEASTCRAFTER_COMPANIONS)
    | LICH_BLOCKED_SOLDIERS
    | NEVER_HIREABLE_SOLDIERS
    | RANDOM_ONLY_SOLDIER_TYPE_KEYS
)

# Display order for the "Hired by special condition" panel: the non-rangifer
# item gates (alphabetical) — Foulhorn included, since Book of the Foulhorn is
# a vault-item gate like the rest — then the pact gate, then the two Random
# Recruit Table III results (alphabetical), then every rangifer type together
# at the bottom regardless of which of the gates above applies to it, sorted
# by cost then name, with the never-hireable Rangifer Boar forced last rather
# than sorted by its (irrelevantly low) cost. Anything not listed here falls
# back to catalog order.
SPECIAL_HIREABLE_ORDER = [
    "collegium_porter",
    "foulhorn",
    "snow_troll",
    "werewolf",
    "chilopendra",
    "minor_demon",
    "vampire",
    "rangifer",
    "rangifer_ambusher",
    "rangifer_herdsman",
    "rangifer_packdeer",
    "rangifer_charger",
    "rangifer_hurler",
    "rangifer_hewer",
    "rangifer_war_leader",
    "rangifer_boar",
]

# Reanimating a dead soldier (Thaw of the Lich Lord). Keeps their stats; Will
# becomes +0. Unlimited revenants per warband.
REVENANT_SPELL = "Revenant"
REVENANT_WILL = 0


def has_vault_item(wb: dict, needle: str) -> bool:
    """Whether something matching `needle` is recorded in the vault."""
    for it in wb.get("vault_items") or []:
        name = (it.get("name") if isinstance(it, dict) else str(it)) or ""
        if needle.lower() in name.lower():
            return True
    return False


# --- Effect hooks -----------------------------------------------------------
#
# Each of these replaces a constant the app used to read directly. They all
# return the unchanged core value when no state is set.


def xp_per_level(wb: dict) -> int:
    """XP one wizard level costs. A Lich levels more slowly; a Fire Giant
    levels more slowly still (Blood Legacy: 200xp, vs. a Lich's 150xp); a
    Vampire's 120xp sits between the two. A Rangifer Shaman levels fastest of
    all, at 100xp (Spellcaster Magazine, Issue 3) — the same rate as an
    ordinary wizard's XP_PER_LEVEL, but kept as its own constant since the two
    are set by unrelated books and shouldn't drift together by accident. The
    book also raises a Fire Giant's
    per-game XP cap to 400 (a Vampire's stays at the ordinary 300) — a
    per-game (not per-warband-lifetime) limit this app has no bookkeeping for
    anywhere else (same as the niggling injury/prosthetic upkeep fees), so
    it's left as a house rule to track at the table rather than enforced
    here."""
    if is_fire_giant(wb):
        return FIRE_GIANT_XP_PER_LEVEL
    if is_vampire(wb):
        return VAMPIRE_XP_PER_LEVEL
    if is_rangifer_shaman(wb):
        return RANGIFER_XP_PER_LEVEL
    return LICH_XP_PER_LEVEL if is_lich(wb) else XP_PER_LEVEL


def dire_hound_is_hound(wb: dict) -> bool:
    """Whether the Dire Hound counts as a hound (homerule, default on).

    The Dire Hound (Spellcaster Magazine) is both a beast and a Legendary
    Soldier, and no book settles which side wins. This one flag decides both
    places it matters — kennel eligibility and the Beastcrafter surcharge
    exemption — so the two can never disagree.
    """
    return bool((wb.get("homerules") or {}).get("dire_hound_counts_as_hound", True))


def kennel_eligible_type_keys(wb: dict) -> frozenset[str]:
    """KENNEL_ELIGIBLE_TYPE_KEYS, minus the Dire Hound when the homerule is off."""
    if dire_hound_is_hound(wb):
        return KENNEL_ELIGIBLE_TYPE_KEYS
    return KENNEL_ELIGIBLE_TYPE_KEYS - {"dire_hound"}


def soldier_surcharge(wb: dict, type_key: str = "") -> int:
    """Extra gold a soldier costs because of the wizard's state.

    Into the Breeding Pits (pp.29-30) exempts war hounds at all three tiers:
    "All soldiers (except war hounds) cost an additional 2gc/10gc/20gc to
    hire." The exemption is for *beasts*, so it is deliberately narrower than
    KENNEL_ELIGIBLE_TYPE_KEYS — that set is a roster-slot concept, and
    Fireheart p.29 says construct hounds "count as standard soldiers" and only
    stand in for the kennel slot, so they stay surcharged (a Beastcrafter who
    wants a cheap one summons it instead). The Dire Hound follows
    dire_hound_is_hound().
    """
    if type_key == "war_hound":
        return 0
    if type_key == "dire_hound" and dire_hound_is_hound(wb):
        return 0
    tier = beastcrafter_tier(wb)
    return BEASTCRAFTER_TIER_BY_N[tier]["surcharge"] if tier else 0


# Base bonuses to Casting Rolls, per resource/location key. These are bonuses
# to the *roll*, never reductions of the printed Casting Number — CNs are left
# exactly as the books print them (see CLAUDE.md), so this table is consulted
# only where the app itself rolls, and the figure is shown beside the result so
# a player rolling their own dice can apply it by hand.
#
# Deliberately partial: it covers what the app rolls for. Conditional bonuses
# are left out rather than applied wrongly — the Construct Repair Tools' +2
# is only for repairing or reviving a construct, not every Animate Construct.
BASE_CASTING_BONUSES: dict[str, tuple[int, frozenset[str]]] = {
    # Core Rules p.106-107 base resources.
    "giant_cauldron": (1, frozenset({"Brew Potion"})),
    "scriptorium": (1, frozenset({"Write Scroll"})),
    "enchanters_workshop": (1, frozenset({"Animate Construct", "Embed Enchantment"})),
    "crystal_ball": (1, frozenset({"Reveal Secret"})),
    "arcane_candle": (1, frozenset({"Control Demon"})),
    "summoning_candle": (1, frozenset({"Summon Demon"})),
    "homunculus_jar": (1, frozenset({"Homunculus"})),
    "lectern": (1, frozenset({"Absorb Knowledge"})),
    "sacrificial_altar": (1, frozenset({"Revenant"})),
    "shrine": (1, frozenset({"Miraculous Cure", "Restore Life"})),
    "breeding_cages": (1, frozenset({"Animal Manipulation"})),
}

# Core Rules p.106 base *locations* (one per warband, unlike resources).
BASE_LOCATION_CASTING_BONUSES: dict[str, tuple[int, frozenset[str]]] = {
    "temple": (3, frozenset({"Miraculous Cure"})),
    "crypt": (2, frozenset({"Raise Zombie", "Animate Skull"})),
    "tower": (2, frozenset({"Reveal Secret", "Awareness"})),
}


def base_casting_bonus(wb: dict, spell_name: str) -> tuple[int, list[str]]:
    """(total bonus, the base features granting it) for casting `spell_name`.

    Returned rather than folded into anything, so callers can both apply it to
    a roll they make and print it next to the result.
    """
    base = wb.get("base") or {}
    total = 0
    from_what: list[str] = []
    location = base.get("location", "none")
    entry = BASE_LOCATION_CASTING_BONUSES.get(location)
    if entry and spell_name in entry[1]:
        total += entry[0]
        from_what.append(f"{BASE_LOCATIONS[location]['name']} +{entry[0]}")
    for key in base.get("resources") or []:
        entry = BASE_CASTING_BONUSES.get(key)
        if entry and spell_name in entry[1]:
            total += entry[0]
            from_what.append(f"{BASE_RESOURCES[key]['name']} +{entry[0]}")
    return total, from_what


# Wizard reputations: campaign rewards a warband earns and then keeps. Stored
# on the wizard because that is where the book puts them ("add ... to the notes
# on their Wizard Sheet"), and because base["resources"] is wiped wholesale by
# set_base_location() on every base move.
#
# Deliberately exempt from the source-book gate: a reputation is *earned* by
# playing the book, and switching that book off afterwards is a misclick, not a
# retraction. See CLAUDE.md — acquisition is gated, possession persists.
REPUTATION_DEATH_OF_THE_LICH_LORD = "death_of_the_lich_lord"
REPUTATIONS = {
    REPUTATION_DEATH_OF_THE_LICH_LORD: {
        "name": "Death of the Lich Lord",
        "source": "Thaw of the Lich Lord",
        # p.34: "Wizards with 'Reputation - Death of the Lich Lord' pay 5gc
        # less whenever they hire any soldier and 10gc less when recruiting a
        # new apprentice."
        "effects": "Soldiers cost 5gc less to hire; a new apprentice costs 10gc less.",
        "soldier_discount": 5,
        "apprentice_discount": 10,
    },
}


def wizard_reputations(wb: dict) -> list[str]:
    return [
        r
        for r in ((wb.get("wizard") or {}).get("reputations") or [])
        if r in REPUTATIONS
    ]


def has_reputation(wb: dict, key: str) -> bool:
    return key in wizard_reputations(wb)


def reputation_discount(wb: dict, field: str) -> int:
    return sum(REPUTATIONS[r].get(field, 0) for r in wizard_reputations(wb))


def apprentice_cost(wb: dict) -> int:
    """What hiring an apprentice costs this warband right now.

    Core Rules p.103: "(wizard level - 6) x 10 + 160gc" — a level-0 wizard pays
    100gc (which is why warband creation is unaffected by the switch from a
    flat price), a level 40 wizard pays 500gc. Floored at 0 rather than at
    APPRENTICE_COST: a discount is allowed to take it below the starting price,
    and no wizard level makes the formula itself go negative.
    """
    level = int((wb.get("wizard") or {}).get("level", 0))
    return max(0, (level - 6) * 10 + 160 - reputation_discount(wb, "apprentice_discount"))


def soldier_discount(wb: dict) -> int:
    """Gold off every soldier hired: Carrier Pigeons -10gc, plus any wizard
    reputation's own discount. They stack — different sources, and
    soldier_cost() floors the total at 0 anyway."""
    owned = ((wb.get("base") or {}).get("resources")) or []
    base = 10 if "carrier_pigeons" in owned else 0
    return base + reputation_discount(wb, "soldier_discount")


# A homerule, on by default: several supplement soldiers (Into the Breeding
# Pits, The Maze of Malcor, Forgotten Pacts) read as costed closer to 1st
# edition than the rest of the 2e soldier tables. This bumps them to the
# house-corrected 2e-consistent prices. Trap Expert also gains a dagger and a
# hand weapon under this toggle. Off, the documented catalog costs/gear apply.
EDITION_2_SOLDIER_COSTS = {
    "assassin": 100,
    "demon_hunter": 125,
    "monk": 125,
    "mystic_warrior": 125,
}


def edition2_enabled(wb: dict) -> bool:
    return bool((wb.get("homerules") or {}).get("edition2_soldier_costs", True))


# Forgotten Pacts: any one of these known by the wizard adds to the Demon
# Hunter's variable cost (see demon_hunter_surcharge()).
DEMON_HUNTER_TRIGGER_SPELLS = {"Summon Demon", "Imp", "Possess"}


def demon_hunter_surcharge(wb: dict) -> int:
    """Forgotten Pacts' variable Demon Hunter cost: +25gc if the wizard knows
    Summon Demon, Imp, or Possess, +25gc if the wizard is a Summoner, +50gc if
    the base owns a Summoning Circle. Stacks on top of whichever base cost
    applies (100gc, or 125gc under the Edition 2 soldier costs homerule)."""
    wizard = wb.get("wizard") or {}
    surcharge = 0
    known = {s.get("name") for s in wizard.get("spells") or [] if s.get("name")}
    if known & DEMON_HUNTER_TRIGGER_SPELLS:
        surcharge += 25
    if wizard.get("school") == "Summoner":
        surcharge += 25
    if "summoning_circle" in ((wb.get("base") or {}).get("resources") or []):
        surcharge += 50
    return surcharge


def soldier_cost(wb: dict, info: dict, type_key: str = "", include_discount: bool = True) -> int:
    """What hiring this soldier type actually costs this warband, after any
    Edition 2 cost adjustment, the Demon Hunter's variable surcharge, the
    Beastcrafter surcharge, and any base-resource discount. Never negative,
    and free soldiers (thug, thief, summoned members) stay free.

    include_discount=False drops soldier_discount() (Carrier Pigeons: -10gc)
    from the total. Carrier Pigeons cuts the cost of *hiring*, not a standing
    price break on the roster — callers pricing an already-hired soldier
    (roster display, refund-on-dismiss, cost-estimate totals) pass False so
    buying Carrier Pigeons after the fact doesn't retroactively cheapen
    soldiers already paid for. New-hire pricing (the hireable list, the
    actual hire transaction) keeps the default True."""
    base = int(info.get("cost", 0))
    if base <= 0:
        return 0
    if type_key and edition2_enabled(wb) and type_key in EDITION_2_SOLDIER_COSTS:
        base = EDITION_2_SOLDIER_COSTS[type_key]
    if type_key == "demon_hunter":
        base += demon_hunter_surcharge(wb)
    if type_key in RANGIFER_SURCHARGED_TYPE_KEYS and is_rangifer_shaman(wb):
        base -= RANGIFER_HIRE_SURCHARGE
    discount = soldier_discount(wb) if include_discount else 0
    return max(0, base + soldier_surcharge(wb, type_key) - discount)


def max_soldiers(wb: dict) -> int:
    """The roster cap: the group's own base (settable at warband creation,
    default MAX_SOLDIERS — see default_homerules()), raised by the Chilopendra
    Soldier boon."""
    hr = wb.get("homerules") or {}
    base_raw = hr.get("max_soldiers")
    # max(1, ...) matches the clamp every writer of this homerule already
    # applies (create_warband(), the settings form) — but a warband loaded
    # from an untrusted/hand-edited .warbands file only has this value
    # type-coerced by _coerce_numeric_homerules(), never range-checked, so an
    # imported 0/negative value must still be floored here or the roster cap
    # goes negative and every hire silently rejects with a nonsense message.
    base = max(1, int(base_raw)) if base_raw is not None else MAX_SOLDIERS
    if is_rangifer_shaman(wb):
        base = min(base, RANGIFER_MAX_SOLDIERS)
    extra = sum(1 for p in pact_tiers(wb) if p.get("boon") == BOON_EXTRA_SOLDIER)
    return base + extra + (1 if inn_extra_slot(wb) else 0)


def inn_extra_slot(wb: dict) -> bool:
    """The Inn's extra roster place (Core Rules p.106).

    "The wizard may keep an extra soldier in their warband. This soldier can be
    a specialist. However, this extra soldier cannot be used in a game and must
    remain in the base." Unlike the Kennel's slot this isn't restricted by
    soldier type, so it folds straight into max_soldiers(); which body actually
    sits it out is recorded per-soldier (`at_inn`) and changeable between games,
    as the book allows.
    """
    return (wb.get("base") or {}).get("location") == "inn"


def brewery_will_bonus(wb: dict) -> int:
    """The Brewery's +1 Will for every soldier (Core Rules p.106), applied only
    while the Home base card's toggle is on — it lasts for a game, and the app
    tracks no games, so whether the casks are open is the player's call."""
    base = wb.get("base") or {}
    if base.get("location") != "brewery":
        return 0
    return 1 if base.get("brewery_will") else 0


def kennel_bonus_available(wb: dict, type_key: str) -> bool:
    """Whether hiring `type_key` right now would use the Kennel base
    resource's one extra roster slot (2e core, p.106-107: "may bring one war
    hound or wolf above normal soldier limit"; Fireheart's Construct Hound
    stands in for a war hound too — see KENNEL_ELIGIBLE_TYPE_KEYS).

    Unlike max_soldiers()'s other bonuses, this can't just be folded into a
    flat +1 there — the extra slot is only for a hound, not any soldier, so
    it has to be checked per hire attempt: the Kennel is owned, `type_key`
    is eligible, and no other eligible soldier already occupies the slot (a
    second hound past that needs genuine free roster space like anyone
    else). Checked both in add_soldier()'s cap enforcement and in the hire
    catalog's per-row "can I hire this" display, so the button and the
    backend never disagree."""
    eligible = kennel_eligible_type_keys(wb)
    if type_key not in eligible:
        return False
    if "kennel" not in ((wb.get("base") or {}).get("resources") or []):
        return False
    return not any(
        s.get("status") != "dead" and s.get("type_key") in eligible
        for s in wb.get("soldiers") or []
    )


def wizard_stat_caps(wb: dict) -> dict:
    """Hard ceilings on the wizard's stats, {stat: max}. For an ordinary
    wizard these come from the Wizard stat limits homerule (2e core defaults:
    Fight/Shoot 5, Will 8, Health 20); a Lich instead uses its own fixed caps
    (Will 10, Health 25), and a Rangifer Shaman its own (Fight 5, Shoot 5,
    Will 8, Health 18). Blood Legacy's Increased Maximum Health stacks its
    level-based bonus on top of whichever health cap applies either way."""
    hr = wb.get("homerules") or {}
    if is_lich(wb):
        caps = dict(LICH_STAT_CAPS)
    elif is_rangifer_shaman(wb):
        caps = dict(RANGIFER_STAT_CAPS)
    else:
        caps = dict(hr.get("wizard_stat_limits") or WIZARD_STAT_LIMITS_DEFAULT)
    if is_fire_giant(wb):
        # Only "Health cap 30" is spelled out for a Fire Giant; the other caps
        # are bumped no lower than its starting stat line so a brand-new Fire
        # Giant never starts above its own cap (see FIRE_GIANT_WIZARD_BASE).
        caps["health"] = FIRE_GIANT_HEALTH_CAP
        caps["fight"] = max(caps.get("fight", 0), FIRE_GIANT_WIZARD_BASE["fight"])
        caps["will"] = max(caps.get("will", 0), FIRE_GIANT_WIZARD_BASE["will"])
    if is_vampire(wb):
        # "Will capped at +5; Health cap 22" — both explicit, lower ceilings
        # than an ordinary wizard's (Will 8, Health 20+HLW), not a floor.
        caps["health"] = VAMPIRE_HEALTH_CAP
        caps["will"] = VAMPIRE_WILL_CAP
    if _hlw_active(wb, "hlw_max_health"):
        base = caps.get("health", WIZARD_STAT_LIMITS_DEFAULT["health"])
        caps["health"] = base + min(10, wizard_level(wb) // 10)
    return caps


# Reference-only text for the Lexicon's Wizard states panels (templates/
# reference.html) — same LICH_NOTES treatment: facts this app has no other
# tracking infrastructure for (per-game bookkeeping, item restrictions,
# GM-only subsystems), listed so a player can look them up without the book.

# "As a Vampire" — rules that apply regardless of how the wizard got there
# (built as one from creation, or transformed mid-campaign).
VAMPIRE_NOTES = [
    "Never has a Rangifer in the warband.",
    "Animal Companion yields an undead version of the animal.",
    "May never benefit from Heal or Miraculous Cure, and may not drink Healing Potions.",
    "Regains lost Health equal to the damage inflicted (up to his starting Health) whenever he "
    "damages a giant in hand-to-hand combat.",
]

# "Creating a Vampire" (Blood Legacy p.9-11) — the wizard's own school from
# the start, as a full PC/NPC build (is_vampire()).
VAMPIRE_CREATION_NOTES = [
    "No apprentice — may nominate one warband member before each game to act as an "
    "apprentice for the purposes of activating figures during the Apprentice Phase.",
    "9-soldier roster instead of the usual 8 (still 4 specialists).",
    "Same item slots as an ordinary wizard, but never armour or shields.",
    "Unnatural Health: no automatic healing between games. Pay 5gc per Health point "
    "regained, or consume a permanent (non-undead/construct/demon) warband member's blood "
    "instead — that soldier is removed from the roster, replaceable from the next game on.",
    "Sun Damage: 1 point of damage every activation spent in direct sunlight, unless under cover.",
]

# "Becoming a Vampire" (Blood Legacy p.13) — an ordinary wizard transformed
# mid-campaign, tracked as the STATE_VAMPIRE wizard state (become_vampire()/
# revert_vampire()).
VAMPIRE_TRANSFORM_NOTES = [
    "Loses any known Thaumaturge spells; every other known spell's Casting Number goes up by 1.",
    "Will drops to +5 if it was higher.",
    "Recalculate the wizard's level afterward: -1 for each spell whose Casting Number went "
    "up, -1 for each spell lost, -1 for each improvement lost with it, -1 for each point of "
    "Will lost.",
    "Loses his apprentice, gaining a 9th soldier slot instead (still capped at 4 specialists).",
]

# "Creating a Fire Giant Wizard" (Blood Legacy p.19-21) — the wizard's own
# school from the start; there's no mid-campaign transformation into one.
FIRE_GIANT_NOTES = [
    "No apprentice.",
    "Same item slots as an ordinary wizard, but never armour or shields.",
    "Can use grimoires normally, except Chronomancer or Write Scroll grimoires — those can be "
    "sold but never learned from.",
    "Can never use scrolls, only sell them.",
    "A found magic weapon is giant-usable only on a roll of 16+ — otherwise it can be given "
    "away, sold, or vaulted.",
    "Potions are human-sized; two doses of the same potion can be combined into one "
    "giant-sized dose (one item slot). Other magic items resize themselves to fit automatically.",
    "Still subject to the Maximum Armour rule.",
    "Empowering a spell or a Will Roll costs 2 Health per +1, instead of the usual 1-for-1 "
    "(Elemental Resistance).",
]


# --- Blood Legacy: High-Level Wizards ---------------------------------------
#
# A collection of optional rules (2e Blood Legacy, Chapter Three) that mainly
# come into play once a wizard reaches higher levels. The book is explicit
# that "each optional rule should be considered separately" — so each gets its
# own homerule toggle rather than one bundled switch, and all of them also
# need Blood Legacy itself switched on (they're that book's content).


def _hlw_active(wb: dict, key: str) -> bool:
    hr = wb.get("homerules") or {}
    if not (hr.get("enabled_sources") or {}).get("Blood Legacy"):
        return False
    return bool(hr.get(key))


def wizard_level(wb: dict) -> int:
    return int((wb.get("wizard") or {}).get("level", 0))


# --- Homunculus (Thaw of the Lich Lord p.39) ------------------------------
#
# A sliver of the wizard's soul in a miniature clone, "generally stored in a
# jar or similar container in the wizard's vault". It is *not* a vault entry
# here: it has no price, cannot be sold or looted, and every control it needs
# hangs off the wizard, so it lives as one flag on the wizard and shows as a
# badge on his card.
HOMUNCULUS_SPELL = "Homunculus"
# "Before casting this spell, the wizard must spend 50gc on materials. This
# money is spent whether the casting roll is successful or not."
HOMUNCULUS_MATERIALS_COST = 50
# "he begins each game with his Health reduced by 2 (write as a split stat)"
HOMUNCULUS_HEALTH_PENALTY = 2
# Killed in the post-game survival check: "-2 levels ... a permanent reduction
# of 2 points to his actual Health stat".
HOMUNCULUS_DEATH_PENALTY = {"levels": 2, "health": 2, "will": 0}
# The suicide branch, taken after a game in which the wizard picked up a
# permanent injury: "a total of -3 levels, -2 Health, -1 Will".
HOMUNCULUS_SUICIDE_PENALTY = {"levels": 3, "health": 2, "will": 1}


def has_homunculus(wb: dict) -> bool:
    return bool((wb.get("wizard") or {}).get("homunculus"))


def homunculus_health_penalty(wb: dict) -> int:
    """How much the wizard's Health is reduced *for play* while a homunculus
    exists — the right-hand half of the book's split stat.

    Display only, deliberately. wizard["stats"]["health"] stays the "actual
    Health stat" the book distinguishes from the effective one, so a Health
    level-up still raises it and wizard_stat_caps() is left alone: the cap
    governs advancement, while "he may not heal beyond this effective stat"
    governs in-game healing, which this app does not track at all. Lowering
    the cap here would block a legal advance.
    """
    return HOMUNCULUS_HEALTH_PENALTY if has_homunculus(wb) else 0


def legendary_soldiers_enabled(wb: dict) -> bool:
    """Spellcaster Magazine's Legendary Soldiers (Issue 4) — needs Spellcaster
    Magazine switched on plus the Legendary Soldiers homerule, which gates
    these and nothing else the book prints. See
    warband_store.soldier_from_book_enabled(). When on, the book also makes
    the Captain a Legendary Soldier ("Captains ... are now considered
    Legendary Soldiers and are thus subject to the hiring restrictions
    presented above. Otherwise, their rules are unchanged") — see
    warband_store.specialist_count()/legendary_soldier_count()."""
    hr = wb.get("homerules") or {}
    es = hr.get("enabled_sources") or {}
    return bool(es.get("Spellcaster Magazine")) and bool(hr.get("spellcaster_magazine_legendary_soldiers", True))


def _has_legendary_soldier(wb: dict) -> bool:
    """Whether the warband currently fields at least one Legendary Soldier,
    including a legendary Captain — feeds max_specialists()'s house-rule cap
    below (not from the book: fielding one shrinks the ordinary specialist
    allowance to make room for the more powerful hire)."""
    if any(
        s.get("type_key") in LEGENDARY_SOLDIER_TYPE_KEYS
        for s in wb.get("soldiers") or []
        if s.get("status") != "dead"
    ):
        return True
    return bool(wb.get("captain")) and legendary_soldiers_enabled(wb)


def max_specialists(wb: dict) -> int:
    """Specialist-soldier cap: the group's own base (settable at warband
    creation, default MAX_SPECIALISTS — see default_homerules()), raised by
    Increased Specialist Soldier Allowance: +1 per full 20 wizard levels,
    capped at +4 (8 total at level 80+ on top of the default base). House
    rule: fielding a Legendary Soldier (including a legendary Captain) caps
    this at 3, regardless of the above — see _has_legendary_soldier()."""
    hr = wb.get("homerules") or {}
    base_raw = hr.get("max_specialists")
    # max(0, ...) matches create_warband()'s/the settings form's own clamp —
    # see max_soldiers()'s comment on why an untrusted-import value still
    # needs range-checking here, not just type-checking.
    base = max(0, int(base_raw)) if base_raw is not None else MAX_SPECIALISTS
    extra = min(4, wizard_level(wb) // 20) if _hlw_active(wb, "hlw_specialist_allowance") else 0
    cap = base + extra
    if _has_legendary_soldier(wb):
        cap = min(cap, 3)
    # The Inn's extra roster place "can be a specialist" (Core Rules p.106), so
    # it raises this cap too — and after the Legendary clamp, not before. Both
    # limits count who is *on the roster*, and the Inn's body never takes the
    # field, so a legendary warband keeps the extra place rather than having it
    # clamped away: 4 specialists with an Inn, one of whom stays behind.
    return cap + (1 if inn_extra_slot(wb) else 0)


def max_legendary_soldiers(wb: dict) -> int:
    """Legendary Soldier cap (Spellcaster Magazine, Issue 4): every warband may
    field LEGENDARY_SOLDIER_BASE_MAX regardless of level, +1 more per full
    LEGENDARY_SOLDIER_LEVEL_STEP wizard levels, capped at
    LEGENDARY_SOLDIER_MAX_CAP. A wizard who drops in level keeps any Legendary
    Soldiers already hired — the cap only blocks hiring *more* while under it."""
    extra = wizard_level(wb) // LEGENDARY_SOLDIER_LEVEL_STEP
    return min(LEGENDARY_SOLDIER_MAX_CAP, LEGENDARY_SOLDIER_BASE_MAX + extra)


def _hlw_item_slot_bonus(wb: dict) -> int:
    if not _hlw_active(wb, "hlw_item_slots"):
        return 0
    level = wizard_level(wb)
    return (1 if level >= 30 else 0) + (1 if level >= 70 else 0)


def wizard_item_slots(wb: dict) -> int:
    """Wizard item slots, raised by Increased Item Slots: +1 at level 30, +1
    more at level 70 (max +2)."""
    return WIZARD_ITEM_SLOTS + _hlw_item_slot_bonus(wb)


def apprentice_item_slots(wb: dict) -> int:
    """Same Increased Item Slots bonus, applied to the apprentice too — the
    book raises both together."""
    return APPRENTICE_ITEM_SLOTS + _hlw_item_slot_bonus(wb)


# Spellcaster Magazine Issue 4's Elemental Archer: 2 ordinary item slots plus
# room for up to 3 magic arrows that don't cost one of those. Modeled as
# bonus slots appended after the ordinary 2 — grown one at a time as arrows
# are actually carried (see _elemental_archer_arrow_slot_bonus) rather than
# all three shown up front — that the item-slot picker restricts to arrow
# items only, see the arrow_only_from param on _item_slots.html.
ELEMENTAL_ARCHER_TYPE_KEY = "elemental_archer"
ELEMENTAL_ARCHER_BASE_ITEM_SLOTS = 2
ELEMENTAL_ARCHER_MAX_ARROW_SLOTS = 3


def is_magic_arrow_item(name: str) -> bool:
    """Whether a hand-typed item name is one of the Elemental Archer's
    free-carry magic arrows. Matched the same loose way as every other
    item-slot name in this app (no separate "is this an arrow" catalog
    flag exists): any name containing "arrow" — "Arrow of Piercing",
    "Wraith Arrow", etc."""
    return "arrow" in (name or "").lower()


def _elemental_archer_arrow_slot_bonus(current_items: list[str] | None) -> int:
    """How many bonus arrow-only slots the Elemental Archer currently needs,
    beyond the ordinary 2: enough to hold every magic arrow already in any of
    its slots, plus one spare to carry the next one — capped at 3. If the 2
    ordinary slots are both already full of other gear (leaving nowhere at
    all to type a first arrow), one bonus slot opens even with zero arrows
    carried yet, so there's somewhere to put it."""
    items = list(current_items or [])
    base = items[:ELEMENTAL_ARCHER_BASE_ITEM_SLOTS]
    base += [""] * (ELEMENTAL_ARCHER_BASE_ITEM_SLOTS - len(base))
    arrows = sum(1 for name in items if is_magic_arrow_item(name))
    if arrows == 0:
        base_has_room = any(not (name or "").strip() for name in base)
        return 0 if base_has_room else 1
    if arrows >= ELEMENTAL_ARCHER_MAX_ARROW_SLOTS:
        return ELEMENTAL_ARCHER_MAX_ARROW_SLOTS
    return arrows + 1


# Soldier types the books call undead or demons. Every one of them has zero item
# slots today, so these lists only matter if that ever changes — the exclusion
# that actually bites is a revenant (an ordinary soldier with a flag) or an
# undead wizard, both handled by figure_item_role() below.
UNDEAD_SOLDIER_TYPE_KEYS = frozenset(
    {"raised_zombie", "raised_skeleton", "raised_armoured_skeleton", "vampire"}
)
DEMON_SOLDIER_TYPE_KEYS = frozenset(
    {
        "demonic_servant",
        "summoned_imp",
        "summoned_minor_demon",
        "summoned_major_demon",
        "chilopendra",
        "minor_demon",
    }
)


def figure_item_role(wb: dict, role: str, figure: dict | None = None) -> str:
    """The role token to pass to item_eligible_for_role() for one figure —
    its bare role plus any trait tags an item can exclude on ("wizard:undead").

    A Lich and a Vampire Wizard are undead; their apprentice is not. A revenant
    keeps whatever it was in life and gains Undead, so the flag decides rather
    than the type_key.
    """
    traits = []
    if role == "wizard" and (is_lich(wb) or is_vampire(wb)):
        traits.append(game_content.UNDEAD_TRAIT)
    else:
        key = (figure or {}).get("type_key", "")
        if (figure or {}).get("revenant") or key in UNDEAD_SOLDIER_TYPE_KEYS:
            traits.append(game_content.UNDEAD_TRAIT)
        if key in DEMON_SOLDIER_TYPE_KEYS:
            traits.append(game_content.DEMON_TRAIT)
    return ":".join([role, *traits])


def item_eligible_for_role(name: str, role: str) -> bool:
    """True if this item (free-typed or vault name) carries no restriction, or
    `role` (a soldier type_key, or 'wizard'/'apprentice'/'captain') satisfies its
    restriction. Thin wrapper over game_content.item_eligible_for_role() so
    templates/app.py only need to import expansions."""
    return game_content.item_eligible_for_role(name, role)


def is_artefact(name: str) -> bool:
    """Whether a vault name is a Red King artefact. Thin wrapper over
    game_content.is_artefact() so templates/app.py only need expansions."""
    return game_content.is_artefact(name)


def item_restricted_for_type_key(name: str, type_key: str) -> bool:
    """True only if this item is specifically restricted to type_key — narrower
    than item_eligible_for_role(), which also allows unrestricted items through.
    Used to detect "does the warband own gear for this creature/class" and to
    filter a conditional bonus slot's dropdown to just that gear."""
    return game_content.item_restricted_for_type_key(name, type_key)


def item_restriction(name: str) -> dict | None:
    """The restriction/bonus/effect-text entry for this item, if any — see
    game_content.item_restriction()."""
    return game_content.item_restriction(name)


def _has_restricted_vault_item_for(wb: dict, type_key: str) -> bool:
    """Whether any vault_items entry is restricted specifically to type_key —
    used to spawn the Crow Master's one conditional item slot only once the
    warband actually owns the Sickle of the Crowmaster, mirroring how the
    Elemental Archer's bonus arrow slots only grow once arrows are actually
    carried."""
    for it in wb.get("vault_items") or []:
        name = (it.get("name") if isinstance(it, dict) else str(it)) or ""
        if item_restricted_for_type_key(name, type_key):
            return True
    return False


def _conditional_bonus_slot(wb: dict, type_key: str, current_items: list[str] | None) -> int:
    """One slot once the warband owns (or the soldier already carries) gear
    restricted specifically to type_key; zero otherwise. Used for the Crow
    Master, whose Sickle of the Crowmaster "bypasses the no-items rule" as a
    real printed exception, not a homerule."""
    if any((i or "").strip() for i in (current_items or [])):
        return 1
    return 1 if _has_restricted_vault_item_for(wb, type_key) else 0


def is_conditional_slot_type(type_key: str) -> bool:
    """True for every type_key whose item slots come from the "zero base slots,
    conditionally unlocked" branch of soldier_item_slots() below — the Crow
    Master, and animal companions/constructs under the creature_item_slot_enabled
    homerule. Used by warband_view.html to fully restrict that slot's dropdown to
    gear restricted to that exact type_key, rather than the ordinary catalog.
    False for the Elemental Archer, which has real base slots of its own — only
    its *bonus* slots are restricted, handled separately via restricted_from."""
    return (
        type_key == "crow_master"
        or type_key in animal_companion_type_keys()
        or type_key in construct_type_keys()
    )


def soldier_item_slots(wb: dict, type_key: str, current_items: list[str] | None = None) -> int:
    """A soldier's item slot count (2e core: 1). Zero for anything the book
    says "has no item slots" — animals, constructs, and temporary
    spell-summoned members (undead/demon/illusion) all carry that text
    verbatim in their own catalog description — unless the "Creatures get one
    item slot" homerule is on, which flatly grants animal companions and
    constructs one slot regardless of what's owned (see
    default_homerules()'s creature_item_slot_enabled). The Crow Master is a
    separate, non-homerule case: its catalog entry hardcodes 0 slots, but the
    Sickle of the Crowmaster "bypasses the no-items rule" as a real printed
    exception, so it gets one slot only once the warband owns (or it already
    carries) that specific item — see _conditional_bonus_slot(). An explicit
    "item_slots" key on the catalog entry (e.g. a Red King creature with no
    item slots of its own) always wins over every other case below it;
    otherwise it's derived from the entry's own flags.

    `current_items` (the soldier's present item_slots contents, if known)
    matters for the Elemental Archer (how many magic arrows it's currently
    carrying — see _elemental_archer_arrow_slot_bonus) and the Crow Master
    (whether it's already carrying its conditional item). Every other soldier
    type ignores it."""
    info = get_soldier(type_key, wb) or {}
    if type_key == ELEMENTAL_ARCHER_TYPE_KEY:
        return ELEMENTAL_ARCHER_BASE_ITEM_SLOTS + _elemental_archer_arrow_slot_bonus(current_items)
    if type_key == "crow_master":
        return _conditional_bonus_slot(wb, type_key, current_items)
    if type_key.startswith(CUSTOM_SOLDIER_PREFIX):
        # Keep occupied overflow slots editable in older saves and imports.
        occupied = (i for i, item in enumerate(current_items or [], start=1) if item)
        return max(int(info.get("item_slots", SOLDIER_ITEM_SLOTS)), max(occupied, default=0))
    if "item_slots" in info:
        return int(info["item_slots"])
    if type_key in animal_companion_type_keys() or type_key in construct_type_keys():
        hr = wb.get("homerules") or {}
        return 1 if hr.get("creature_item_slot_enabled") else 0
    if info.get("temporary"):
        return 0
    return SOLDIER_ITEM_SLOTS


def _count_gear_item(gear: str, phrase: str) -> int:
    """How many of `phrase` (e.g. "dagger", "hand weapon") a catalog gear
    string mentions, honoring a leading quantity word ("two"/"2") or English
    plural ("daggers")."""
    count = 0
    for m in re.finditer(rf'(?:\b(two|2)\s+)?\b{phrase}s?\b', gear, re.IGNORECASE):
        count += 2 if m.group(1) else 1
    return count


def free_dagger_gear(wb: dict, type_key: str, gear: str) -> str:
    """The Free Dagger homerule: every ordinary human soldier hire (reusing
    Giant-Blooded's "not an animal, construct, demon, or non-human troop
    type" eligibility) gets a backup dagger, since a single dagger costs no
    item slot under the core rules. Anyone already carrying a hand weapon
    and a dagger, or two daggers, is left alone (already has the backup);
    anyone with exactly one dagger and no hand weapon gets it upgraded to
    two. Everyone else — including two hand weapons, which isn't a dagger
    substitute — gets one added. Gear-text only — this never touches
    item_slots, matching how "gear" is descriptive everywhere else."""
    if not (wb.get("homerules") or {}).get("free_dagger_enabled"):
        return gear
    if type_key not in giant_blooded_eligible_type_keys() and (
        (get_soldier(type_key, wb) or {}).get("source") != CUSTOM_SOLDIER_SOURCE
    ):
        return gear
    daggers = _count_gear_item(gear, "dagger")
    hand_weapons = _count_gear_item(gear, "hand weapon")
    if daggers >= 2 or (daggers >= 1 and hand_weapons >= 1):
        return gear
    if daggers == 1:
        return re.sub(r'\bdaggers?\b', '2 daggers', gear, count=1, flags=re.IGNORECASE)
    return f"{gear}, dagger" if gear and gear != "—" else "Dagger"


def casting_number_minimum(wb: dict) -> int:
    """Floor a Casting Number can be improved down to via level-ups —
    configurable via the Wizard stat limits homerule (2e core default 5).
    Blood Legacy's Lower Casting Number Minimum drops it 1 further for a
    level 100+ wizard, on top of whatever floor is set here."""
    hr = wb.get("homerules") or {}
    # max(1, ...): same untrusted-import range-checking gap as max_soldiers()/
    # max_specialists() — a Casting Number floor of 0 or negative has no
    # in-game meaning.
    base = max(1, int(hr.get("wizard_min_casting_number", WIZARD_MIN_CASTING_NUMBER_DEFAULT)))
    if _hlw_active(wb, "hlw_casting_min") and wizard_level(wb) >= 100:
        return max(1, base - 1)
    return base


def max_wizard_level(wb: dict) -> int:
    """Level ceiling the wizard's earned XP can convert into — the Wizard
    stat limits homerule's Level field (unlimited by default; 2e core doesn't
    actually cap wizard level)."""
    hr = wb.get("homerules") or {}
    cap_cfg = hr.get("wizard_level_cap") or {"limit": MAX_WIZARD_LEVEL, "unlimited": True}
    if cap_cfg.get("unlimited"):
        return WIZARD_LEVEL_UNCAPPED
    return max(0, int(cap_cfg.get("limit", MAX_WIZARD_LEVEL)))


def alt_xp_enabled(wb: dict) -> bool:
    """Alternate Experience Point Expenditure — unlike the other High-Level
    Wizards rules this one has no level requirement (it's about spending XP
    that would otherwise sit unused, at any level), but it's still that book's
    content, so it needs the same Blood Legacy + own-toggle gate."""
    return _hlw_active(wb, "hlw_alt_xp")


def level_up_options(wb: dict) -> list[dict]:
    """The level-up choices open to this wizard."""
    opts = list(LEVEL_UP_OPTIONS)
    if is_lich(wb):
        opts = [o for o in opts if o["id"] not in LICH_FORBIDDEN_LEVELUP]
    if spellcraft_rule_on(wb, "flourishes"):
        opts.append(LEARN_FLOURISH_OPTION)
    return opts


# Advanced Spellcraft p.11: learning a flourish costs a level like a new spell.
LEARN_FLOURISH_OPTION = {"id": "learn_flourish", "label": "Learn a flourish", "stat": None}


def learnable_flourishes(wb: dict) -> list[dict]:
    """Flourishes the wizard could learn next: every listed flourish of a known
    core spell not learned yet, flagged with whether a grimoire for that spell
    is in the vault (the book asks for one; the picker warns, not refuses)."""
    held = vault_grimoire_spells(wb)
    out = []
    for sp in (wb.get("wizard") or {}).get("spells") or []:
        codex = None if is_custom_spell(sp) else game_content.spell_codex_view(sp.get("name", ""))
        if not codex:
            continue
        learned = set(sp.get("flourishes") or [])
        for f in codex["flourishes"]:
            if f["name"] in learned:
                continue
            out.append({
                "key": f"{sp.get('id')}::{f['name']}",
                "spell": sp.get("name", ""),
                "name": f["name"],
                "modifier": f["modifier"],
                "has_grimoire": has_grimoire_for(wb, sp.get("name", ""), held),
            })
    return out


# Vault entries the warband made itself (No Market for Created Items, Advanced
# Spellcraft p.13), by the `source` the app stamps when it creates them.
CREATED_VAULT_SOURCES = frozenset({"brew_potion", "write_scroll", "alchemical_workshop"})


def is_created_item(item: dict) -> bool:
    return item.get("source") in CREATED_VAULT_SOURCES


_NOT_DRAINABLE_RE = re.compile(r"(potion|scroll|grimoire)", re.I)


def drain_bonus(wb: dict, item: dict, sale: int | None) -> int | None:
    """Draining Magical Items (Advanced Spellcraft p.11): +1 to an Out of Game
    Casting Roll per full 100gc of sell price. None where the book rules the
    item out: potions, scrolls and grimoires, created items under No Market
    for Created Items, or no known sell price."""
    if not sale or _NOT_DRAINABLE_RE.search(item.get("name") or ""):
        return None
    if is_created_item(item) and spellcraft_rule_on(wb, "no_market_for_created_items"):
        return None
    return int(sale) // 100


def spellcraft_rule_on(wb: dict, rule_id: str) -> bool:
    """An Advanced Spellcraft optional rule is in play: the book is switched
    on and the group agreed to that rule (homerule "as_<id>")."""
    hr = (wb or {}).get("homerules") or {}
    return bool((hr.get("enabled_sources") or {}).get("Advanced Spellcraft")) and bool(
        hr.get(f"as_{rule_id}")
    )


def companions_per_caster(wb: dict) -> int:
    """Animal Companions each spellcaster may field. Beastcrafter II doubles it."""
    return BEASTCRAFTER_COMPANIONS_PER_CASTER if beastcrafter_tier(wb) >= 2 else 1


def wizard_state_stat_bonus(wb: dict) -> dict:
    """Stat changes the state grants outright — currently only the Beastcrafter III
    animal feature. Returned as {stat: amount} to add to the displayed stats."""
    bonus: dict[str, int] = {}
    feature = ANIMAL_FEATURE_BY_ID.get(wizard_state(wb).get("feature") or "")
    if feature and feature["stat"]:
        bonus[feature["stat"]] = bonus.get(feature["stat"], 0) + int(feature["amount"])
    return bonus


def animal_feature(wb: dict) -> dict | None:
    """The Animal Feature wizard and apprentice share, or None."""
    return ANIMAL_FEATURE_BY_ID.get(wizard_state(wb).get("feature") or "")


def with_animal_mutation(stats: dict, mutation_id: str | None) -> dict:
    """`stats` with an Animal Mutation applied. Never stored: removing the
    mutation is then always exact, whatever else changed in between."""
    if mutation_id not in ANIMAL_MUTATION_BY_ID:
        return stats
    out = dict(stats)
    out["will"] = int(out.get("will", 0)) - 1
    if mutation_id != "treasure":
        out[mutation_id] = int(out.get(mutation_id, 0)) + 1
    return out


def companion_stats(soldier: dict, companion: dict) -> dict:
    """A soldier's own companion (the Crow Master's blood crow) as it plays."""
    return with_animal_mutation(
        companion["stats"], (soldier.get("companion") or {}).get("animal_mutation")
    )


def animal_mutation_offered(wb: dict) -> bool:
    """Whether to show the picker: the wizard knows the spell, or the vault holds
    a scroll or grimoire of it. Keeps it off every other warband's war hounds."""
    hr = wb.get("homerules") or {}
    if hr.get("disable_app_mechanics_enabled"):
        return True
    if not (hr.get("enabled_sources") or {}).get("Into the Breeding Pits"):
        return False
    spells = (wb.get("wizard") or {}).get("spells") or []
    return any(s.get("name") == "Animal Mutation" for s in spells) or has_vault_item(
        wb, "Animal Mutation"
    )


# --- Gating -----------------------------------------------------------------


def soldier_state_block(wb: dict, type_key: str, ignore_vault_item: bool = False) -> str | None:
    """Why this soldier type is unavailable beyond its source book — the wizard's
    state forbids it, or it needs a pact boon or a treasure in the vault.
    None means nothing here blocks it.

    `ignore_vault_item` skips the vault-item check only — for Ragged Warbands
    (The Red King): a Random Recruit Table roll can legitimately produce any
    of these regardless of whether the matching item happens to be owned, so
    the "Hire soldier" panel passes True for the vault-item-gated entries
    once that homerule is on. Every other reason here still applies."""
    if type_key in LICH_BLOCKED_SOLDIERS and (is_lich(wb) or is_vampire(wb)):
        return "A Rangifer will not serve an undead wizard."
    if is_rangifer_shaman(wb) and type_key not in RANGIFER_TROOP_TYPE_KEYS:
        return "A Rangifer Shaman only fields his own kind (Spellcaster Magazine, Issue 3)."
    if type_key in NEVER_HIREABLE_SOLDIERS and not is_rangifer_shaman(wb):
        return "Only hireable by a Rangifer Shaman."
    need_tier = BEASTCRAFTER_COMPANIONS.get(type_key)
    if need_tier and beastcrafter_tier(wb) < need_tier:
        name = BEASTCRAFTER_TIER_BY_N[need_tier]["name"]
        return f"Only a {name} wizard may take this Animal Companion."
    need_boon = PACT_BOON_SOLDIERS.get(type_key)
    if need_boon and not any(p.get("boon") == need_boon for p in pact_tiers(wb)):
        boon = PACT_BOON_BY_ID[need_boon]["name"]
        return f"Requires the {boon} pact boon."
    # A Rangifer Shaman fields their own kind directly — neither the Book of
    # the Rangifer nor (for the Boar) any item is needed.
    if type_key in RANGIFER_TROOP_TYPE_KEYS and is_rangifer_shaman(wb):
        return None
    need_item = VAULT_ITEM_SOLDIERS.get(type_key)
    if (
        need_item
        and not ignore_vault_item
        and not has_vault_item(wb, need_item)
        # "Book of the Construct (All)" is an app-only convenience item (not in
        # the book) that satisfies any of the five specific rolls at once — for
        # a scenario that calls for a construct type the sub-table roll didn't
        # happen to produce, or for quickly testing every type without rolling
        # five separate books. See CONSTRUCT_BOOK_ALL_NAME.
        and not (
            need_item.startswith("Book of the Construct")
            and has_vault_item(wb, CONSTRUCT_BOOK_ALL_NAME)
        )
    ):
        # "the", not "a": every VAULT_ITEM_SOLDIERS entry is a uniquely named
        # item, and one of them ("Troll Shackles") is plural.
        return f"Requires the {need_item}."
    return None


def spell_state_block(wb: dict, spell: dict) -> str | None:
    """Why the wizard's state forbids learning this spell, or None."""
    name = spell.get("name", "")
    if name in LICH_FORBIDDEN_SPELLS and is_lich(wb):
        return f"A Lich cannot cast {name}."
    if is_fire_giant(wb) and (spell.get("school") == "Chronomancer" or name == "Write Scroll"):
        return "A Fire Giant Wizard cannot learn Chronomancer spells or Write Scroll (Blood Legacy)."
    if is_vampire(wb) and spell.get("school") == "Thaumaturge":
        return "A Vampire Wizard cannot learn Thaumaturge spells — Thaumaturge is antithetical (Blood Legacy)."
    if is_rangifer_shaman(wb) and spell.get("school") != "Rangifer":
        return "A Rangifer Shaman only learns spells from the Rangifer Spell List (Spellcaster Magazine)."
    need_tier = BEASTCRAFTER_SPELLS.get(name)
    if need_tier and beastcrafter_tier(wb) < need_tier:
        return f"Requires {BEASTCRAFTER_TIER_BY_N[need_tier]['name']}."
    return None


def spell_available(wb: dict, spell: dict, sources: set[str]) -> bool:
    """Whether this spell may be learned: its source book is on for the warband
    and the wizard's state allows it.

    `sources` is warband_store.enabled_sources(wb), passed in rather than looked
    up so this module stays free of the persistence layer.
    """
    if not is_custom_spell(spell) and spell.get("source", "Core Rules") not in sources:
        return False
    return spell_state_block(wb, spell) is None


# Grimoire vault entries name their spell in one of two shapes, depending on
# where they came from: the Shop composes "Grimoire: Bone Dart (Elementalist)",
# while the loot tables and the Black Market compose "Grimoire of Bone Dart".
# Anything else (a hand-typed "Grimoire", the base resource's "Grimoire
# (random)", Blood Legacy's "Grimoire of Fin Dalka") names no spell this app
# can match, and simply contributes nothing.
_GRIMOIRE_SPELL_RE = re.compile(
    r"^grimoire\s*(?::|\bof\b)\s*(?P<spell>[^(]+?)\s*(?:\([^)]*\)\s*)?$", re.I
)


_SPELL_ITEM_RE = re.compile(
    r"^(?:critical\s+)?(?:grimoire|scroll)\s*(?::|\bof\b)\s*(?P<spell>.+)$", re.I
)
_TRAILING_TAG_RE = re.compile(r"\s*\((?P<tag>[^()]*)\)$")


def vault_item_info(item: dict, enabled: set[str]) -> list[dict]:
    """What a vault entry does: [{"label", "text"}], empty if nothing matches.

    Vault names are free text and may carry trailing tags (book, spell school,
    sub-table result), which are peeled off one at a time until something
    matches. Where several books print the name, the book recorded on the entry
    wins, then the books in `enabled`; whatever is left is labelled by book."""
    name = (item.get("name") or "").replace("’", "'").strip()
    candidates, tags = [name], []
    while m := _TRAILING_TAG_RE.search(candidates[-1]):
        tags.append(m.group("tag").strip())
        candidates.append(candidates[-1][: m.start()].strip())
    books = set(tags)
    key_source, sep, _ = str(item.get("catalog_key") or "").partition("::")
    if sep:
        books.add(key_source)
    if name.lower() == CONSTRUCT_BOOK_FOLIO_NAME.lower():
        books.add("The Frostgrave Folio")
    elif name.lower() in {n.lower() for n in CONSTRUCT_BOOK_SUGGESTED_NAMES}:
        books.add("Fireheart")

    for cand in candidates:
        rows = game_content.magic_item_entries(cand)
        rows = (
            [r for r in rows if r["source"] in books]
            or [r for r in rows if r["source"] in enabled]
            or rows
        )
        if rows:
            return [
                {"label": r["source"] if len(rows) > 1 else "", "text": r["effect"]} for r in rows
            ]
        parsed = parse_firearm_name(cand)
        if parsed and parsed[1]:
            parts = [parsed[0], *(f"{u} (Firearm Upgrade)" for u in parsed[1])]
            texts = [(p, game_content.mundane_item_text(p)) for p in parts]
            if all(text for _, text in texts):
                return [{"label": p, "text": text} for p, text in texts]
        m = _SPELL_ITEM_RE.match(cand)
        if m:
            text = game_content.spell_text(m.group("spell"), tags)
            if text:
                return [{"label": m.group("spell"), "text": text}]
        text = game_content.mundane_item_text(cand)
        if text:
            return [{"label": "", "text": text}]
    return []


# Items that are a *set*, where one vault entry equips more than one figure.
# Keyed lowercase, valued by how many wearers a single copy supports.
#
# Eyes of Amoto (Thaw of the Lich Lord p.49): "This is a set of two amulets,
# one to be worn by a spellcaster, and one to be worn by any other member of
# the warband. Each amulet takes up an item slot for the models carrying
# them." One found set therefore has to fill two slots, on two figures, or the
# item cannot be used as printed. The book's "an amulet only works when used
# with its specific mate" and its two-sets bookkeeping are left to the player.
PAIRED_ITEM_WEARERS = {
    "eyes of amoto": 2,
}


def possessed_stats(catalog: dict, figure: dict) -> dict | None:
    """A possessable construct's stats with its demon inside, or None.

    The book prints possessed totals against the base profile, so the gap
    between the two is carried onto whatever the figure has now -- an item or
    mutation that raised its Fight still counts once the imp moves in."""
    possessed = catalog.get("possessed")
    if not isinstance(possessed, dict):
        return None
    return {
        stat: int(figure.get(stat, 0)) + int(value) - int(catalog.get(stat, 0))
        for stat, value in possessed.items()
    }


def paired_item_copies(name: str, owned: int) -> int:
    """How many figures can wear `owned` copies of `name`.

    Vault names are free text and usually carry the book they came from --
    the loot picker records "Eyes of Amoto (Thaw of the Lich Lord)" -- so a
    trailing parenthetical is stripped before the lookup. Without that the set
    matched only when the player had typed the bare name themselves, which is
    the minority of the time."""
    key = re.sub(r"\s*\([^)]*\)\s*$", "", (name or "").strip()).strip().lower()
    return owned * PAIRED_ITEM_WEARERS.get(key, 1)


def vault_grimoire_spells(wb: dict) -> set[str]:
    """Lowercased spell names the warband holds a grimoire for."""
    out = set()
    for item in wb.get("vault_items") or []:
        name = (item.get("name") if isinstance(item, dict) else str(item)) or ""
        m = _GRIMOIRE_SPELL_RE.match(name.strip())
        if m:
            out.add(m.group("spell").strip().lower())
    return out


def has_grimoire_for(wb: dict, spell_name: str, held: set[str] | None = None) -> bool:
    """Core Rules p.84: a wizard may learn a new spell "for which they have a
    grimoire in their vault". The app warns and confirms rather than refusing,
    so this only decides whether to warn. Pass `held` when checking a whole
    list, to parse the vault once.

    """
    if held is None:
        held = vault_grimoire_spells(wb)
    return (spell_name or "").strip().lower() in held


def has_true_name(wb: dict) -> bool:
    """Whether a demon's True Name is in the vault — the prerequisite for forging
    a pact. Matched loosely, since the item is recorded by hand and often reads
    'True Name (Tiszirain)'."""
    return has_vault_item(wb, PACT_TRUE_NAME_ITEM)


# --- Validation -------------------------------------------------------------
#
# Pure checks; warband_store applies the result and writes the campaign log.


def can_enter_state(wb: dict, kind: str, sources: set[str]) -> tuple[bool, str]:
    """Whether the wizard may take on `kind` right now."""
    if kind == STATE_NONE:
        return True, ""
    if kind not in WIZARD_STATES:
        return False, "Unknown wizard state."
    book = STATE_SOURCE[kind]
    if book not in sources:
        return False, f"{STATE_LABELS[kind]} comes from {book}; switch that book on first."
    level = int((wb.get("wizard") or {}).get("level", 0))
    if kind == STATE_BEASTCRAFTER and level < BEASTCRAFTER_TIERS[0]["min_level"]:
        return False, (
            f"Beastcrafter I needs a level {BEASTCRAFTER_TIERS[0]['min_level']} wizard "
            f"(yours is level {level})."
        )
    if kind == STATE_PACT:
        if level < PACT_TIER_LEVELS[0]:
            return False, (
                f"Forging a pact needs a level {PACT_TIER_LEVELS[0]} wizard (yours is level {level})."
            )
        # No True Name check here: item requirements are optional to track in the
        # app and can be handled at the gaming table instead.
    return True, ""


def can_advance_beastcrafter(wb: dict) -> tuple[bool, str]:
    """Whether the wizard may take the next Beastcrafter tier."""
    tier = beastcrafter_tier(wb)
    if not tier:
        return False, "Your wizard is not a Beastcrafter."
    if tier >= len(BEASTCRAFTER_TIERS):
        return False, "Already at Beastcrafter III."
    nxt = BEASTCRAFTER_TIER_BY_N[tier + 1]
    level = int((wb.get("wizard") or {}).get("level", 0))
    if level < nxt["min_level"]:
        return False, f"{nxt['name']} needs a level {nxt['min_level']} wizard (yours is level {level})."
    return True, ""


def can_add_pact_tier(wb: dict) -> tuple[bool, str]:
    """Whether the wizard may forge another pact tier."""
    if state_kind(wb) != STATE_PACT:
        return False, "Your wizard holds no pact."
    held = len(pact_tiers(wb))
    if held >= PACT_MAX_TIERS:
        return False, f"A wizard may hold at most {PACT_MAX_TIERS} pacts."
    level = int((wb.get("wizard") or {}).get("level", 0))
    need = PACT_TIER_LEVELS[held]
    if level < need:
        return False, f"The next pact needs a level {need} wizard (yours is level {level})."
    return True, ""


def pact_break_penalty(wb: dict) -> dict:
    """Breaking a pact costs 1 level and 1 Health per Sacrifice held."""
    n = sum(1 for p in pact_tiers(wb) if p.get("sacrifice"))
    return {"levels": n, "health": n}


# --- Vault-gated items (bought firearms, found artefacts) -------------------


def is_fin_dalka_name(raw: str) -> bool:
    """Whether a vault item's stored name refers to The Grimoire of Fin
    Dalka. Not a plain equality check: the "pick from a rulebook" loot
    picker (_loot_picker.html / warband_view.html's composeRow()) appends
    " (<book>)" to whatever item it fills in — e.g. "The Grimoire of Fin
    Dalka (Blood Legacy)" — same as any other magic item, since that's the
    natural way the help text tells a player to add it. A bare equality
    check against FIN_DALKA_ITEM_NAME would silently never match anything
    added that way, so also accept the name with that suffix attached."""
    name = (raw or "").strip().lower()
    base = FIN_DALKA_ITEM_NAME.lower()
    return name == base or name.startswith(base + " (")


def fin_dalka_owned(wb: dict) -> bool:
    """Whether the warband currently holds The Grimoire of Fin Dalka —
    found/bought like any other magic item via the Treasury, Vault and
    Workshop card's vault-item route, so ownership is just "is it in the
    vault" rather than a separate manually-toggled flag."""
    return any(
        is_fin_dalka_name(it.get("name") if isinstance(it, dict) else str(it))
        for it in wb.get("vault_items") or []
    )


# --- Spellcaster Magazine, Issue 1: Horses in Frostgrave (Advanced Horsemanship) ---


def horse_riderless_stats(wb: dict) -> dict:
    """RIDERLESS_HORSE_STATS with any owned Advanced Horsemanship upgrade's
    riderless_delta folded in (Aggressive/Loyal/Barding; the other three
    upgrades grant a trait or table-roll adjustment this app doesn't
    simulate, so they contribute no delta)."""
    stats = dict(RIDERLESS_HORSE_STATS)
    for upgrade_id in (wb.get("horse") or {}).get("upgrades") or []:
        upgrade = HORSE_UPGRADE_BY_ID.get(upgrade_id)
        if not upgrade:
            continue
        for stat, delta in upgrade["riderless_delta"].items():
            stats[stat] = stats.get(stat, 0) + delta
    return with_animal_mutation(stats, (wb.get("horse") or {}).get("animal_mutation"))


def horse_mount_delta(wb: dict) -> dict:
    """HORSE_MOUNT_STAT_DELTA with any owned upgrade's mount_delta folded in.
    Only applied going forward by mount_horse() — buying an upgrade doesn't
    retroactively adjust an already-mounted rider's bonus, same as any other
    homerule/purchase that only affects future actions."""
    delta = dict(HORSE_MOUNT_STAT_DELTA)
    for upgrade_id in (wb.get("horse") or {}).get("upgrades") or []:
        upgrade = HORSE_UPGRADE_BY_ID.get(upgrade_id)
        if not upgrade:
            continue
        for stat, amount in upgrade["mount_delta"].items():
            delta[stat] = delta.get(stat, 0) + amount
    return delta


# A mounted model's Armour can never end up below this, no matter how harsh
# the horse's Mounted Modifier (or an Advanced Horsemanship upgrade) makes it
# — Frostgrave's floor for a model on horseback. Enforced at effective-stat
# computation time (wizard_effective_stats(), apprentice_effective_stats(),
# captain_effective_stats(), enrich_soldier() in warband_store.py) rather than
# baked into the stored base stat once at mount_horse() time, so it can't be
# dodged by equipping (or unequipping) an Armour item afterward: those
# functions add the item's Armour bonus on top of the stored base fresh on
# every read, so flooring the base alone would let a later-equipped bonus
# stack on top of an artificially-raised floor instead of the true value.
MOUNTED_ARMOUR_FLOOR = 10


def is_horse_rider(wb: dict, kind: str, soldier_id: str | None = None) -> bool:
    """Whether `kind` (+ soldier_id for a soldier) is currently riding the
    warband's horse."""
    rider = (wb.get("horse") or {}).get("rider")
    if not rider or rider.get("kind") != kind:
        return False
    return rider.get("soldier_id") == soldier_id if kind == "soldier" else True


def equipped_item_holders(wb: dict) -> dict[str, list[str]]:
    """Maps each equipped item name (lowercased, stripped) to the display
    name of every figure — wizard, apprentice, captain, each soldier —
    currently holding a copy in an item slot, one list entry per slot
    occupied. Used to gate the item-slot picker to however many of that name
    the warband actually owns (a vault_items count) and to tell the player
    who already holds the copies that are spoken for."""
    holders: dict[str, list[str]] = {}
    figures: list[tuple[str, dict]] = []
    wiz = wb.get("wizard")
    if wiz:
        figures.append((wiz.get("name") or "the wizard", wiz))
    ap = wb.get("apprentice")
    if ap:
        figures.append((ap.get("name") or "the apprentice", ap))
    cap = wb.get("captain")
    if cap:
        figures.append((cap.get("name") or "the captain", cap))
    for s in wb.get("soldiers") or []:
        figures.append((s.get("name") or "a soldier", s))
    for label, figure in figures:
        for slot in (figure or {}).get("item_slots") or []:
            name = (slot or "").strip()
            if not name:
                continue
            holders.setdefault(name.lower(), []).append(label)
    return holders


# --- Black Powder Firearms upgrades (Spellcaster Magazine, Issue 1) ---------
#
# An upgrade (Double-barrelled, Axe-gun, Superior Craftsmanship, Silver
# Bullets) is commissioned onto an already-owned Pistol/Musket/Blunderbuss at
# the Treasury, Vault and Workshop card. Rather than living alongside the
# base gun in a second item slot, commissioning one consumes the base
# firearm from the vault and replaces it with a combined item — "Pistol" +
# Double-barrelled becomes "Pistol (Double-barrelled)" — so an upgraded
# firearm is a single vault-gated item like any other.

FIREARM_BASE_NAMES = ("Pistol", "Musket", "Blunderbuss")

_FIREARM_NAME_RE = re.compile(r"^(Pistol|Musket|Blunderbuss)(?: \((.+)\))?$")


def parse_firearm_name(name: str) -> tuple[str, list[str]] | None:
    """Splits a firearm's vault/item-slot name into (base, upgrades already
    applied), or None if `name` isn't a Pistol/Musket/Blunderbuss at all —
    e.g. "Pistol (Double-barrelled, Silver Bullets)" -> ("Pistol",
    ["Double-barrelled", "Silver Bullets"])."""
    m = _FIREARM_NAME_RE.match((name or "").strip())
    if not m:
        return None
    base = m.group(1)
    upgrades = [u.strip() for u in m.group(2).split(",")] if m.group(2) else []
    return base, upgrades


# --- Spellcaster Magazine, Issue 5: Monster Hunting --------------------------


def equipped_component_bags(figure: dict) -> int:
    """How many Spell Component Bag entries `figure` (the wizard or apprentice
    dict) is physically carrying — counted straight from its item slots, same
    as any other piece of gear, rather than a separate assign/unassign count."""
    name = SPELL_COMPONENT_BAG_NAME.strip().lower()
    return sum(
        1 for slot in (figure or {}).get("item_slots") or []
        if (slot or "").strip().lower() == name
    )


def component_bag_credit(wb: dict, holder: str) -> int:
    """How many of `holder`'s ("wizard" or "apprentice") equipped Spell
    Component Bags actually count towards capacity — capped by the warband's
    shared bags_bought budget (buy_component_bag(), warband_store.py), since
    writing "Spell Component Bag" into a slot doesn't itself cost gold (no
    item slot entry ever does — see CLAUDE.md). The wizard draws from the
    shared budget first; the apprentice gets whatever's left. Equipping more
    bags than the warband has ever bought is otherwise harmless, same as any
    other item slot over a soft limit — the excess just grants no capacity."""
    bought = int((wb.get("monster_hunting") or {}).get("bags_bought", 0))
    wizard_credit = min(equipped_component_bags(wb.get("wizard") or {}), bought)
    if holder == "wizard":
        return wizard_credit
    apprentice_equipped = equipped_component_bags(wb.get("apprentice") or {})
    return min(apprentice_equipped, max(0, bought - wizard_credit))


def component_capacity(wb: dict, figure: dict, holder: str) -> int:
    """How many spell/potion components `figure` (the wizard or apprentice
    dict) can hold: the free pouch, plus 10 more per Spell Component Bag it's
    actually carrying, up to however many the warband has bought (see
    component_bag_credit())."""
    return COMPONENT_POUCH_CAPACITY + SPELL_COMPONENT_BAG_CAPACITY * component_bag_credit(wb, holder)


def _has_active_soldier_of_type(wb: dict, type_key: str) -> bool:
    return any(
        s.get("type_key") == type_key and s.get("status") != "dead"
        for s in (wb.get("soldiers") or [])
    )


def monster_hunter_active(wb: dict) -> bool:
    """Whether an active Monster Hunter is on the roster — grants an extra
    component per kill and +5gc on sellable prizes (Issue 5)."""
    return _has_active_soldier_of_type(wb, MONSTER_HUNTER_TYPE_KEY)


def potion_master_active(wb: dict) -> bool:
    """Whether an active Potion Master is on the roster — doubles the Brew
    Potion component bonus (Issue 5)."""
    return _has_active_soldier_of_type(wb, POTION_MASTER_TYPE_KEY)


def brew_potion_component_bonus(wb: dict) -> tuple[int, int]:
    """(Casting Roll bonus, gc discount) a matching component gives when
    brewing a potion — doubled by an active Potion Master."""
    if potion_master_active(wb):
        return 2, 50
    return 1, 25


# --- The Wildwoods: Supplies & Cargo Transports ------------------------------


def cargo_transport_owned(wb: dict) -> bool:
    return bool((wb.get("cargo_transport") or {}).get("owned"))


def apply_hunger_penalty(stats: dict, status: str | None) -> dict:
    """Folds a "hungry"/"very hungry" Supply Point penalty (The Wildwoods,
    Ch.1) into a stat dict: -2 Health/-1 Will for 1sp consumed ("hungry"),
    -5 Health/-2 Will for 0sp consumed ("very hungry"). Health floors at 1;
    Will is left free to go negative (format_stat prints the sign)."""
    penalty = HUNGER_STAT_PENALTY.get(status or "")
    if not penalty:
        return stats
    out = dict(stats)
    out["health"] = max(1, int(out.get("health", 0)) + penalty["health"])
    out["will"] = int(out.get("will", 0)) + penalty["will"]
    return out


def supply_carry_capacity(wb: dict) -> int:
    """How much sp the warband can carry: SUPPLY_CARRY_CAPACITY_BASE unaided,
    plus a Cargo Transport's base capacity and any capacity-raising upgrades
    (currently just Additional Cargo Capacity) once owned."""
    cap = SUPPLY_CARRY_CAPACITY_BASE
    transport = wb.get("cargo_transport") or {}
    if transport.get("owned"):
        cap += CARGO_TRANSPORT_BASE_CAPACITY
        for key in transport.get("upgrades") or []:
            info = CARGO_TRANSPORT_UPGRADES.get(key)
            if info:
                cap += int(info.get("capacity", 0))
    return cap
