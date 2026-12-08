import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from threading import Lock
from urllib.parse import urlparse
from zipfile import BadZipFile

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
import requests

from pokexperto_catalog import (
    CatalogSyncError,
    fetch_catalog_from_pokexperto,
    fetch_individual_metadata,
    find_catalog_match,
)
from pokexperto_recipes import (
    CATEGORIES as RECIPE_CATEGORIES,
    INGREDIENTS,
    RecipeCatalogSyncError,
    fetch_recipe_catalog_from_pokexperto,
)
from pokexperto_events import (
    EventCalendarSyncError,
    active_events_on,
    fetch_event_calendar_from_pokexperto,
)
from pokemon_screenshot import parse_screenshot_text
from snorlax_data import (
    BERRY_NAMES,
    BERRY_POWER_BY_RANK,
    BERRY_POWER_LEVELS,
    BERRY_POWER_RANK,
    SNORLAX_ISLANDS,
    SNORLAX_RANKS,
)


APP_DIR = Path(__file__).resolve().parent
DATABASE_PATH = Path(
    os.environ.get("POKEMON_SLEEP_DB", APP_DIR / "data" / "inventory.sqlite3")
)

RECIPE_LEVEL_MULTIPLIERS = tuple(
    Decimal(value)
    for value in (
        "1.00", "1.02", "1.04", "1.06", "1.08", "1.09", "1.11", "1.13",
        "1.16", "1.18", "1.19", "1.21", "1.23", "1.24", "1.26", "1.28",
        "1.30", "1.31", "1.33", "1.35", "1.37", "1.40", "1.42", "1.45",
        "1.47", "1.50", "1.52", "1.55", "1.58", "1.61", "1.64", "1.67",
        "1.70", "1.74", "1.77", "1.81", "1.84", "1.88", "1.92", "1.96",
        "2.00", "2.04", "2.08", "2.13", "2.17", "2.22", "2.27", "2.32",
        "2.37", "2.42", "2.48", "2.53", "2.59", "2.65", "2.71", "2.77",
        "2.83", "2.90", "2.97", "3.03", "3.09", "3.15", "3.21", "3.27",
        "3.34", "3.39", "3.43", "3.48", "3.52", "3.58",
    )
)

POKEMON_FIELDS = (
    "pokedex",
    "pokemon",
    "variant",
    "is_shiny",
    "is_favorite",
    "level",
    "pokemon_type",
    "sleep_type",
    "specialty",
    "berry",
    "frequency",
    "current_frequency",
    "ingredient_1",
    "ingredient_2",
    "ingredient_3",
    "ingredient_quantity_1",
    "ingredient_quantity_2",
    "ingredient_quantity_3",
    "berry_quantity",
    "pokemon_power",
    "carry_limit",
    "candy_count",
    "experience_to_next",
    "encounter_date",
    "encounter_location",
    "shared_sleep_minutes",
    "nature",
    "nature_neutralized",
    "gender",
    "main_skill",
    "main_skill_level",
    "main_skill_description",
    "ribbon_level",
    "evolutions_remaining",
    "energy",
    "obtained_as",
    "evolution_count",
    "subskill_10",
    "subskill_25",
    "subskill_50",
    "subskill_70",
    "subskill_80",
)

CATALOG_FIELDS = (
    "pokedex",
    "pokemon",
    "pokemon_type",
    "sleep_type",
    "specialty",
    "frequency",
    "berry",
)

FIELD_ALIASES = {
    "pokedex": ("n", "numero", "numeropokedex", "pokedex"),
    "pokemon": ("pokemon",),
    "variant": ("variante", "forma", "disfraz"),
    "level": ("nivel",),
    "pokemon_type": ("tipo", "tipodepokemon"),
    "sleep_type": ("clasedesueno", "tipodesueno", "estilodesueno"),
    "specialty": ("especialidad",),
    "berry": ("baya", "bayas"),
    "frequency": ("frecuencia", "frecuenciaseg", "frecuencia(seg)"),
    "current_frequency": (
        "frecuenciaactual",
        "frecuenciadeljuego",
        "frecuenciaseg",
        "frecuencia(seg)",
    ),
    "ingredient_1": ("ingrediente1", "primeringrediente"),
    "ingredient_2": ("ingrediente2nivel30", "ingrediente2", "segundoingrediente"),
    "ingredient_3": ("ingrediente3nivel60", "ingrediente3", "terceringrediente"),
    "nature": ("naturaleza",),
    "gender": ("genero", "sexo"),
    "main_skill": ("habilidadprincipal", "habilidad"),
    "main_skill_level": ("nivelhprincipal", "nivelhabilidadprincipal"),
    "main_skill_description": ("descripcionhabilidadprincipal", "efectohabilidadprincipal"),
    "subskill_10": ("subskillnivel10", "subskill10"),
    "subskill_25": ("subskillnivel25", "subskill25"),
    "subskill_50": ("subskillnivel50", "subskill50"),
    "subskill_70": ("subskillnivel70", "subskill70", "subskillnivel75", "subskill75"),
    "subskill_80": ("subskillnivel80", "subskill80", "subskillnivel100", "subskill100"),
    "is_favorite": ("favorito", "favoritos", "esfavorito"),
    "ingredient_quantity_1": ("cantidadingrediente1", "ingrediente1cantidad"),
    "ingredient_quantity_2": ("cantidadingrediente2", "ingrediente2cantidad"),
    "ingredient_quantity_3": ("cantidadingrediente3", "ingrediente3cantidad"),
    "berry_quantity": ("cantidadbayas", "bayasporayuda"),
    "pokemon_power": ("pa", "poderdeayuda", "poder"),
    "carry_limit": ("puedellevar", "capacidaddecarga", "capacidad"),
    "candy_count": ("caramelos", "cantidaddecaramelos"),
    "experience_to_next": ("expparasiguientenivel", "experienciaparasiguientenivel"),
    "encounter_date": ("fechadeencuentro", "fechacaptura"),
    "encounter_location": ("lugardeencuentro", "lugarcaptura"),
    "shared_sleep_minutes": ("tiempodesuenocompartido", "suenocompartidominutos"),
}
INVENTORY_INSTANCE_FIELDS = (
    "level",
    "current_frequency",
    "carry_limit",
    "pokemon_power",
    "ingredient_1",
    "ingredient_2",
    "ingredient_3",
    "nature",
    "gender",
    "main_skill",
    "main_skill_level",
    "subskill_10",
    "subskill_25",
    "subskill_50",
    "subskill_70",
    "subskill_80",
    "evolutions_remaining",
)


def normalize_header(value):
    normalized = unicodedata.normalize(
        "NFD", str(value or "").replace("ñ", "n").replace("Ñ", "N")
    )
    normalized = "".join(
        char for char in normalized if unicodedata.category(char) != "Mn"
    )
    return re.sub(r"[^a-z0-9]", "", normalized.lower())


def normalize_subskill(value):
    normalized = normalize_header(value)
    if normalized in HELPING_SPEED_S:
        return "Velocidad Ayuda S"
    if normalized in HELPING_SPEED_M:
        return "Velocidad Ayuda M"
    return str(value or "").strip()


NATURE_SPEED_FACTORS = {
    "hurana": Decimal("0.9"),
    "firme": Decimal("0.9"),
    "picara": Decimal("0.9"),
    "audaz": Decimal("0.9"),
    "osada": Decimal("1.075"),
    "modesta": Decimal("1.075"),
    "serena": Decimal("1.075"),
    "miedosa": Decimal("1.075"),
    "lonely": Decimal("0.9"),
    "adamant": Decimal("0.9"),
    "naughty": Decimal("0.9"),
    "brave": Decimal("0.9"),
    "bold": Decimal("1.075"),
    "modest": Decimal("1.075"),
    "calm": Decimal("1.075"),
    "timid": Decimal("1.075"),
}
HELPING_SPEED_S = {"velocidadayudas", "helpingspeeds", "ayudas"}
HELPING_SPEED_M = {"velocidadayudam", "helpingspeedm", "ayudam"}
SUBSKILL_UNLOCK_LEVELS = (10, 25, 50, 70, 80)
SUBSKILL_FIELDS = tuple(
    f"subskill_{unlock_level}" for unlock_level in SUBSKILL_UNLOCK_LEVELS
)

NATURE_EFFECTS = {
    "hurana": ("speed", "energy"),
    "firme": ("speed", "ingredients"),
    "picara": ("speed", "skill"),
    "audaz": ("speed", "experience"),
    "osada": ("energy", "speed"),
    "agitada": ("energy", "ingredients"),
    "floja": ("energy", "skill"),
    "placida": ("energy", "experience"),
    "modesta": ("ingredients", "speed"),
    "afable": ("ingredients", "energy"),
    "alocada": ("ingredients", "skill"),
    "mansa": ("ingredients", "experience"),
    "serena": ("skill", "speed"),
    "amable": ("skill", "energy"),
    "cauta": ("skill", "ingredients"),
    "grosera": ("skill", "experience"),
    "miedosa": ("experience", "speed"),
    "activa": ("experience", "energy"),
    "alegre": ("experience", "ingredients"),
    "ingenua": ("experience", "skill"),
    "lonely": ("speed", "energy"),
    "adamant": ("speed", "ingredients"),
    "naughty": ("speed", "skill"),
    "brave": ("speed", "experience"),
    "bold": ("energy", "speed"),
    "impish": ("energy", "ingredients"),
    "lax": ("energy", "skill"),
    "relaxed": ("energy", "experience"),
    "modest": ("ingredients", "speed"),
    "mild": ("ingredients", "energy"),
    "rash": ("ingredients", "skill"),
    "quiet": ("ingredients", "experience"),
    "calm": ("skill", "speed"),
    "gentle": ("skill", "energy"),
    "careful": ("skill", "ingredients"),
    "sassy": ("skill", "experience"),
    "timid": ("experience", "speed"),
    "hasty": ("experience", "energy"),
    "jolly": ("experience", "ingredients"),
    "naive": ("experience", "skill"),
}

SUBSKILL_GROUPS = {
    "berry_finding_s": {"buscabayass", "berryfindings"},
    "helping_speed_s": {"velocidadayudas", "helpingspeeds", "ayudas"},
    "helping_speed_m": {"velocidadayudam", "helpingspeedm", "ayudam"},
    "ingredient_finder_s": {"masingredientess", "ingredientfinders"},
    "ingredient_finder_m": {"masingredientesm", "ingredientfinderm"},
    "skill_trigger_s": {"activacions", "skilltriggers"},
    "skill_trigger_m": {"activacionm", "skilltriggerm"},
    "skill_level_s": {"nivelhabilidads", "skilllevelups"},
    "skill_level_m": {"nivelhabilidadm", "skilllevelupm"},
    "helping_bonus": {"bonusayuda", "helpingbonus"},
    "inventory_s": {"inventarios", "inventoryups"},
    "inventory_m": {"inventariom", "inventoryupm"},
    "inventory_l": {"inventariol", "inventoryupl"},
    "energy_recovery_s": {"revitalizantes", "energyrecoverys"},
    "energy_recovery_m": {"revitalizantem", "energyrecoverym"},
    "energy_recovery_bonus": {"bonusrecuperaenergia", "energyrecoverybonus"},
    "dream_shard_bonus": {
        "bonusfragmentossuenos",
        "bonusfragmentossueno",
        "bonusfragmentosdesuenos",
        "bonusfragmentosdesueno",
        "dreamshardbonus",
    },
    "research_exp_bonus": {"bonusexpdeestudio", "researchexpbonus"},
    "sleep_exp_bonus": {"bonusexpaldormir", "sleepexpbonus"},
}

ROLE_SUBSKILL_POINTS = {
    "berries": {
        "berry_finding_s": 26,
        "helping_speed_s": 8,
        "helping_speed_m": 14,
        "helping_bonus": 5,
        "skill_trigger_s": 3,
        "skill_trigger_m": 5,
        "dream_shard_bonus": 4,
        "research_exp_bonus": 1,
        "sleep_exp_bonus": 2,
        "energy_recovery_s": 1,
        "energy_recovery_m": 2,
        "energy_recovery_bonus": 2,
    },
    "ingredients": {
        "ingredient_finder_s": 12,
        "ingredient_finder_m": 20,
        "helping_speed_s": 7,
        "helping_speed_m": 13,
        "helping_bonus": 5,
        "inventory_s": 3,
        "inventory_m": 4,
        "inventory_l": 5,
        "berry_finding_s": 4,
        "skill_trigger_s": 2,
        "skill_trigger_m": 4,
        "dream_shard_bonus": 4,
        "research_exp_bonus": 1,
        "sleep_exp_bonus": 2,
        "energy_recovery_s": 1,
        "energy_recovery_m": 2,
        "energy_recovery_bonus": 2,
    },
    "skills": {
        "skill_trigger_s": 14,
        "skill_trigger_m": 22,
        "skill_level_s": 4,
        "skill_level_m": 8,
        "helping_speed_s": 6,
        "helping_speed_m": 10,
        "helping_bonus": 5,
        "berry_finding_s": 3,
        "ingredient_finder_s": 3,
        "ingredient_finder_m": 5,
        "dream_shard_bonus": 4,
        "research_exp_bonus": 1,
        "sleep_exp_bonus": 2,
        "energy_recovery_s": 1,
        "energy_recovery_m": 2,
        "energy_recovery_bonus": 2,
    },
    "other": {
        "berry_finding_s": 8,
        "helping_speed_s": 7,
        "helping_speed_m": 12,
        "ingredient_finder_s": 7,
        "ingredient_finder_m": 12,
        "skill_trigger_s": 7,
        "skill_trigger_m": 12,
        "skill_level_s": 3,
        "skill_level_m": 6,
        "helping_bonus": 5,
        "inventory_s": 2,
        "inventory_m": 3,
        "inventory_l": 4,
        "dream_shard_bonus": 4,
        "research_exp_bonus": 1,
        "sleep_exp_bonus": 2,
        "energy_recovery_s": 1,
        "energy_recovery_m": 2,
        "energy_recovery_bonus": 2,
    },
}


def worksheet_rows(worksheet):
    rows = worksheet.iter_rows(values_only=True)
    headers = next(rows, None)
    if not headers:
        return []

    indexes = {}
    for index, header in enumerate(headers):
        normalized = normalize_header(header)
        if normalized:
            indexes[normalized] = index

    field_indexes = {}
    for field, aliases in FIELD_ALIASES.items():
        if worksheet.title.strip().casefold() == "miequipo" and field == "frequency":
            continue
        for alias in aliases:
            normalized = normalize_header(alias)
            if normalized in indexes:
                field_indexes[field] = indexes[normalized]
                break

    records = []
    for row in rows:
        record = {}
        for field, index in field_indexes.items():
            if index < len(row) and row[index] is not None:
                record[field] = str(row[index]).strip()
        if record.get("pokemon"):
            records.append(record)
    return records


def has_inventory_instance_details(record):
    record = dict(record)
    if any(str(record.get(field) or "").strip() for field in INVENTORY_INSTANCE_FIELDS):
        return True
    for field in ("is_shiny", "nature_neutralized", "keep_preference"):
        if str(record.get(field) or "").lower() in {"1", "true", "yes", "on"}:
            return True
    for field in ("ribbon_level", "evolution_count"):
        try:
            value = Decimal(str(record.get(field) or 0))
            if value.is_finite() and value > 0:
                return True
        except (InvalidOperation, TypeError, ValueError):
            continue
    obtained_as = normalize_header(record.get("obtained_as", ""))
    return obtained_as not in {"", "unknown", "desconocido"}


def is_registered_inventory_entry(entry):
    record = dict(entry)
    return not record.get("source_key") or has_inventory_instance_details(record)


def registered_inventory_entries(entries):
    return [
        dict(entry)
        for entry in entries
        if is_registered_inventory_entry(entry)
    ]


def split_variant(record):
    if record.get("variant"):
        return record
    match = re.fullmatch(r"\s*(.+?)\s*\((.+)\)\s*", record.get("pokemon", ""))
    if match:
        record["pokemon"] = match.group(1).strip()
        record["variant"] = match.group(2).strip()
    return record


def calculate_level_frequency(
    base_frequency,
    level,
    nature="",
    subskills=(),
    nature_neutralized=False,
):
    base = parse_frequency_seconds(base_frequency)
    try:
        level_value = Decimal(str(level))
    except (InvalidOperation, TypeError, ValueError):
        return ""
    if (
        base is None
        or not base.is_finite()
        or not level_value.is_finite()
        or level_value != level_value.to_integral_value()
        or not 1 <= level_value <= 100
    ):
        return ""

    neutralized = str(nature_neutralized).lower() in {"1", "true", "yes", "on"}
    nature_factor = (
        Decimal(1)
        if neutralized
        else NATURE_SPEED_FACTORS.get(normalize_header(nature), Decimal(1))
    )
    level_factor = Decimal(1) - (
        (level_value - Decimal(1)) * Decimal("0.002008")
    )
    estimate = base * level_factor * nature_factor
    for skill in subskills:
        normalized_skill = normalize_header(skill)
        if normalized_skill in HELPING_SPEED_S:
            estimate *= Decimal("0.93")
        elif normalized_skill in HELPING_SPEED_M:
            estimate *= Decimal("0.86")
    estimate = estimate.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return str(int(estimate))


def inventory_frequency_estimate(entry):
    try:
        level = int(
            Decimal(str(entry["level"] or 0)).to_integral_value(
                rounding=ROUND_DOWN
            )
        )
    except (InvalidOperation, TypeError, ValueError):
        return ""
    active_subskills = [
        entry[f"subskill_{unlock_level}"]
        for unlock_level in SUBSKILL_UNLOCK_LEVELS
        if level >= unlock_level
    ]
    return calculate_level_frequency(
        entry["frequency"],
        level,
        entry["nature"],
        active_subskills,
        entry.get("nature_neutralized", 0),
    )


def parse_frequency_seconds(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        seconds = Decimal(text.replace(",", "."))
        return seconds if seconds.is_finite() and seconds > 0 else None
    except InvalidOperation:
        pass

    colon_parts = text.split(":")
    if len(colon_parts) in (2, 3) and all(part.isdecimal() for part in colon_parts):
        values = [int(part) for part in colon_parts]
        if len(values) == 3:
            seconds = values[0] * 3600 + values[1] * 60 + values[2]
        else:
            seconds = values[0] * 60 + values[1]
        return Decimal(seconds) if seconds > 0 else None

    match = re.fullmatch(
        r"\s*(?:(\d+(?:[.,]\d+)?)\s*h)?\s*"
        r"(?:(\d+(?:[.,]\d+)?)\s*m)?\s*"
        r"(?:(\d+(?:[.,]\d+)?)\s*s)?\s*",
        text.lower(),
    )
    if not match or not any(match.groups()):
        return None
    hours, minutes, seconds = (
        Decimal(value.replace(",", ".")) if value else Decimal(0)
        for value in match.groups()
    )
    total = hours * 3600 + minutes * 60 + seconds
    return total if total > 0 else None


def berry_power_at_level(berry, level):
    rank = BERRY_POWER_RANK.get(normalize_header(berry))
    if rank is None:
        return Decimal(0)
    level = max(
        BERRY_POWER_LEVELS[0],
        min(BERRY_POWER_LEVELS[-1], int(level)),
    )
    powers = BERRY_POWER_BY_RANK[rank]
    for index, upper_level in enumerate(BERRY_POWER_LEVELS[1:], start=1):
        if level <= upper_level:
            lower_level = BERRY_POWER_LEVELS[index - 1]
            lower_power = Decimal(powers[index - 1])
            upper_power = Decimal(powers[index])
            fraction = Decimal(level - lower_level) / Decimal(
                upper_level - lower_level
            )
            return (lower_power + fraction * (upper_power - lower_power)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
    return Decimal(powers[-1])


def recommend_snorlax_team(
    inventory, island_key, favorite_berries, island_bonus, target_rank_index
):
    inventory = registered_inventory_entries(inventory)
    island = SNORLAX_ISLANDS[island_key]
    thresholds = island["thresholds"]
    favorites = {normalize_header(berry) for berry in favorite_berries}
    island_bonus = Decimal(str(island_bonus))
    candidates = []

    for raw_entry in inventory:
        entry = dict(raw_entry)
        try:
            level = int(
                Decimal(str(entry.get("level") or 1)).to_integral_value(
                    rounding=ROUND_DOWN
                )
            )
        except (InvalidOperation, TypeError, ValueError):
            level = 1
        level = max(1, min(70, level))

        frequency = parse_frequency_seconds(entry.get("current_frequency"))
        if frequency is None:
            frequency = parse_frequency_seconds(
                inventory_frequency_estimate(entry)
            )
        if frequency is None:
            frequency = parse_frequency_seconds(entry.get("frequency"))

        berry = str(entry.get("berry") or "").strip()
        berry_power = berry_power_at_level(berry, level)
        favorite = normalize_header(berry) in favorites
        berries_per_help = (
            2 if specialty_role(entry.get("specialty", "")) == "berries" else 1
        )
        if frequency and berry_power:
            berry_multiplier = Decimal(2) if favorite else Decimal(1)
            weekly_power = (
                Decimal(604800)
                / frequency
                * berries_per_help
                * berry_power
                * berry_multiplier
                * (Decimal(100) + island_bonus)
                / Decimal(100)
            ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        else:
            weekly_power = Decimal(0)

        reasons = []
        if favorite:
            reasons.append("Baya favorita de Snorlax: valor ×2")
        else:
            reasons.append("Baya no favorita: valor normal")
        if berries_per_help == 2:
            reasons.append("Especialidad Bayas: 2 bayas por ayuda")
        if berry_power:
            reasons.append(f"Poder de la baya a Nv. {level}: {int(berry_power)}")
        else:
            reasons.append("Falta una baya reconocida para estimar su aportación")
        if not frequency:
            reasons.append("Falta una frecuencia utilizable")
        elif not entry.get("current_frequency"):
            reasons.append("Se usa una frecuencia estimada con los datos registrados")

        entry["pokemon_image"] = pokemon_image_path(entry)
        entry["snorlax_berry_power"] = int(berry_power)
        entry["snorlax_weekly_power"] = int(weekly_power)
        entry["snorlax_frequency_display"] = (
            format_duration(frequency) if frequency else ""
        )
        entry["snorlax_reasons"] = reasons
        candidates.append(
            (
                int(weekly_power),
                frequency if frequency else Decimal("Infinity"),
                int(entry.get("id") or 0),
                entry,
            )
        )

    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1], candidate[2]))
    team = [candidate[3] for candidate in candidates[:5]]
    total_power = sum(entry["snorlax_weekly_power"] for entry in team)
    estimated_rank_index = max(
        index for index, threshold in enumerate(thresholds) if total_power >= threshold
    )
    target_rank_index = max(0, min(len(thresholds) - 1, int(target_rank_index)))
    target_threshold = thresholds[target_rank_index]
    target_progress = (
        min(100, int(total_power * 100 / target_threshold))
        if target_threshold
        else 100
    )
    return {
        "team": team,
        "collection_size": len(inventory),
        "island_name": island["name"],
        "favorite_berries": tuple(favorite_berries),
        "island_bonus": int(island_bonus),
        "estimated_power": total_power,
        "estimated_rank": SNORLAX_RANKS[estimated_rank_index],
        "target_rank": SNORLAX_RANKS[target_rank_index],
        "target_threshold": target_threshold,
        "target_progress": target_progress,
    }


def recommend_recipe_team(inventory, recipe):
    inventory = registered_inventory_entries(inventory)
    recipe_ingredients = recipe.get("ingredients", [])
    targets = {}
    for ingredient in recipe_ingredients:
        key = normalize_header(ingredient.get("name", ""))
        if not key:
            continue
        targets[key] = {
            "name": ingredient["name"],
            "quantity": ingredient.get(
                "needed_quantity", ingredient.get("quantity", 0)
            ),
        }
    total_quantity = sum(item["quantity"] for item in targets.values()) or 1
    candidates = []

    for raw_entry in inventory:
        entry = dict(raw_entry)
        try:
            level = int(
                Decimal(str(entry.get("level") or 0)).to_integral_value(
                    rounding=ROUND_DOWN
                )
            )
        except (InvalidOperation, TypeError, ValueError):
            level = 0

        available_ingredients = []
        for field, unlock_level in (
            ("ingredient_1", 1),
            ("ingredient_2", 30),
            ("ingredient_3", 60),
        ):
            name = str(entry.get(field) or "").strip()
            if name and (field == "ingredient_1" or level >= unlock_level):
                available_ingredients.append(name)

        matching_slots = defaultdict(int)
        for name in available_ingredients:
            key = normalize_header(name)
            if key in targets:
                matching_slots[key] += 1

        active_groups = {
            classify_subskill(entry.get(field, ""))
            for field in SUBSKILL_FIELDS
            if level >= int(field.split("_", 1)[1])
        }
        support = 0.25 if specialty_role(entry.get("specialty", "")) == "ingredients" else 0
        support += 0.16 * sum(
            group in active_groups
            for group in ("ingredient_finder_s", "ingredient_finder_m")
        )
        support += 0.06 * sum(
            group in active_groups
            for group in ("helping_speed_s", "helping_speed_m")
        )
        nature_effects = NATURE_EFFECTS.get(
            normalize_header(entry.get("nature", ""))
        )
        if (
            nature_effects
            and nature_effects[0] == "ingredients"
            and str(entry.get("nature_neutralized", "0")).lower()
            not in {"1", "true", "yes", "on"}
        ):
            support += 0.12

        estimated_frequency = inventory_frequency_estimate(entry)
        if not estimated_frequency:
            estimated_frequency = str(entry.get("current_frequency") or "")
        try:
            frequency_seconds = Decimal(estimated_frequency)
            frequency_bonus = float(
                min(Decimal("0.25"), Decimal("600") / frequency_seconds)
            ) if frequency_seconds > 0 else 0
        except (InvalidOperation, TypeError, ValueError):
            frequency_seconds = Decimal("Infinity")
            frequency_bonus = 0

        candidates.append(
            {
                **entry,
                "active_ingredients": available_ingredients,
                "matching_slots": dict(matching_slots),
                "estimated_frequency": estimated_frequency,
                "frequency_seconds": frequency_seconds,
                "support_score": support + frequency_bonus,
            }
        )

    chosen = []
    covered = set()
    remaining = list(candidates)
    while remaining and len(chosen) < 5:
        def candidate_score(candidate):
            score = candidate["support_score"]
            for key, slot_count in candidate["matching_slots"].items():
                demand_weight = targets[key]["quantity"] / total_quantity
                coverage_bonus = 1 if key not in covered else 0.35
                score += (
                    5
                    * demand_weight
                    * min(slot_count, 2)
                    * coverage_bonus
                )
            return score

        selected = max(
            remaining,
            key=lambda candidate: (
                candidate_score(candidate),
                -candidate["frequency_seconds"],
                -int(candidate.get("id") or 0),
            ),
        )
        remaining.remove(selected)
        chosen.append(selected)
        covered.update(selected["matching_slots"])

    team = []
    for entry in chosen:
        matches = [
            {
                "name": targets[key]["name"],
                "slots": count,
            }
            for key, count in entry["matching_slots"].items()
        ]
        entry["pokemon_image"] = pokemon_image_path(entry)
        entry["frequency_display"] = format_duration(
            entry["estimated_frequency"]
        )
        entry["matching_ingredients"] = matches
        team.append(entry)

    return {
        "team": team,
        "covered": [item for key, item in targets.items() if key in covered],
        "uncovered": [item for key, item in targets.items() if key not in covered],
        "collection_size": len(inventory),
        "available_team_slots": len(team),
    }


def recipe_level_multiplier(level):
    try:
        recipe_level = int(level)
    except (TypeError, ValueError):
        recipe_level = 1
    recipe_level = max(1, min(len(RECIPE_LEVEL_MULTIPLIERS), recipe_level))
    return RECIPE_LEVEL_MULTIPLIERS[recipe_level - 1]


def recommend_snorlax_recipe(
    recipes,
    inventory,
    stock,
    category,
    pot_capacity,
    meals,
    event_pot_bonus=0,
    event_meal_bonus_pct=0,
    event_ingredient_slug="",
    event_ingredient_bonus_pct=0,
):
    inventory = registered_inventory_entries(inventory)
    ingredient_sources = set()
    for entry in inventory:
        try:
            level = int(
                Decimal(str(entry.get("level") or 0)).to_integral_value(
                    rounding=ROUND_DOWN
                )
            )
        except (InvalidOperation, TypeError, ValueError):
            level = 0
        for field, unlock_level in (
            ("ingredient_1", 1),
            ("ingredient_2", 30),
            ("ingredient_3", 60),
        ):
            name = str(entry.get(field) or "").strip()
            if name and level >= unlock_level:
                ingredient_sources.add(normalize_header(name))

    max_pot_size = pot_capacity + event_pot_bonus
    eligible = []
    for raw_recipe in recipes:
        recipe = dict(raw_recipe)
        if category and recipe.get("category") != category:
            continue
        if int(recipe.get("pot_size") or 0) > max_pot_size:
            continue
        ingredients = recipe.get("ingredients", [])
        if isinstance(ingredients, str):
            ingredients = json.loads(ingredients)
        recipe_level = recipe.get("recipe_level", 1)
        multiplier = recipe_level_multiplier(recipe_level)
        base_power = Decimal(int(recipe.get("base_power") or 0)) * multiplier
        contains_event_ingredient = False
        ingredient_targets = []
        recipe_ingredients = []
        missing_ingredients = []
        for raw_ingredient in ingredients:
            ingredient = dict(raw_ingredient)
            slug = str(ingredient.get("slug") or "")
            quantity = int(ingredient.get("quantity") or 0)
            weekly_quantity = quantity * meals
            available = stock.get(slug)
            needed_quantity = (
                weekly_quantity
                if available is None
                else max(0, weekly_quantity - int(available))
            )
            ingredient.update(
                available=available,
                weekly_quantity=weekly_quantity,
                needed_quantity=needed_quantity,
                image=ingredient_image_path(ingredient.get("name", "")),
            )
            recipe_ingredients.append(ingredient)
            if needed_quantity:
                ingredient_targets.append(
                    {
                        **ingredient,
                        "needed_quantity": needed_quantity,
                    }
                )
                if normalize_header(ingredient.get("name")) not in ingredient_sources:
                    missing_ingredients.append(ingredient)
            if slug == event_ingredient_slug:
                contains_event_ingredient = True
        ingredient_event_bonus = (
            base_power * Decimal(event_ingredient_bonus_pct) / Decimal(100)
            if contains_event_ingredient
            else Decimal(0)
        )
        per_meal_power = (
            (base_power + ingredient_event_bonus)
            * (Decimal(100 + event_meal_bonus_pct) / Decimal(100))
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        recipe.update(
            recipe_level=int(recipe_level),
            level_multiplier=str(multiplier),
            image=image_asset_path("recipes", recipe.get("recipe_key", "")),
            ingredients=recipe_ingredients,
            ingredient_targets=ingredient_targets,
            missing_ingredients=missing_ingredients,
            contains_event_ingredient=contains_event_ingredient,
            event_ingredient_bonus=int(
                ingredient_event_bonus.quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            ),
            estimated_power_per_meal=int(per_meal_power),
            estimated_weekly_power=int(per_meal_power) * meals,
            team_ingredient_coverage=not missing_ingredients,
        )
        eligible.append(recipe)

    eligible.sort(
        key=lambda recipe: (
            bool(recipe["missing_ingredients"]),
            -recipe["estimated_weekly_power"],
            recipe["pot_size"],
            recipe["name"].casefold(),
        )
    )
    if not eligible:
        return None

    recommended = eligible[0]
    team_recommendation = recommend_recipe_team(
        inventory,
        {
            "ingredients": recommended["ingredient_targets"]
            or [
                {
                    **ingredient,
                    "needed_quantity": ingredient["weekly_quantity"],
                }
                for ingredient in recommended["ingredients"]
            ]
        },
    )
    recommended["team_recommendation"] = team_recommendation
    return {
        "recipe": recommended,
        "alternatives": eligible[1:3],
        "meals": meals,
        "pot_capacity": pot_capacity,
        "effective_pot_capacity": max_pot_size,
        "event_pot_bonus": event_pot_bonus,
        "event_meal_bonus_pct": event_meal_bonus_pct,
        "event_ingredient_slug": event_ingredient_slug,
        "event_ingredient_bonus_pct": event_ingredient_bonus_pct,
    }


def recommend_dream_shard_team(inventory):
    inventory = registered_inventory_entries(inventory)
    candidates = []
    for raw_entry in inventory:
        entry = dict(raw_entry)
        try:
            level = int(
                Decimal(str(entry.get("level") or 0)).to_integral_value(
                    rounding=ROUND_DOWN
                )
            )
        except (InvalidOperation, TypeError, ValueError):
            level = 0
        active_groups = {
            classify_subskill(entry.get(field, ""))
            for field in SUBSKILL_FIELDS
            if level >= int(field.split("_", 1)[1])
        }

        score = 0
        reasons = []
        main_skill = str(entry.get("main_skill") or "").strip()
        normalized_skill = normalize_header(main_skill)
        if (
            "imanfragmentos" in normalized_skill
            or "dreamshardmagnet" in normalized_skill
        ):
            score += 100
            reasons.append("Habilidad principal que otorga fragmentos")
            try:
                skill_level = int(entry.get("main_skill_level") or 0)
            except (TypeError, ValueError):
                skill_level = 0
            score += max(0, min(skill_level, 8)) * 4
        else:
            skill_level = 0

        if "dream_shard_bonus" in active_groups:
            score += 28
            reasons.append("Bonus Fragmentos de Sueño desbloqueado")
        if "skill_trigger_m" in active_groups:
            score += 14
            reasons.append("Activación de habilidad M")
        elif "skill_trigger_s" in active_groups:
            score += 8
            reasons.append("Activación de habilidad S")
        if "helping_speed_m" in active_groups:
            score += 6
            reasons.append("Velocidad de ayuda M")
        elif "helping_speed_s" in active_groups:
            score += 3
            reasons.append("Velocidad de ayuda S")
        if specialty_role(entry.get("specialty", "")) == "skills":
            score += 8
            reasons.append("Especialista en habilidades")

        frequency = inventory_frequency_estimate(entry)
        if not frequency:
            frequency = str(entry.get("current_frequency") or "")
        try:
            frequency_seconds = Decimal(frequency)
            if frequency_seconds > 0:
                score += float(
                    min(Decimal("3"), Decimal("600") / frequency_seconds)
                )
            else:
                frequency_seconds = Decimal("Infinity")
        except (InvalidOperation, TypeError, ValueError):
            frequency_seconds = Decimal("Infinity")

        entry["pokemon_image"] = pokemon_image_path(entry)
        entry["frequency_display"] = format_duration(frequency)
        entry["dream_shard_score"] = score
        entry["dream_shard_reasons"] = reasons
        entry["has_dream_shard_skill"] = (
            "imanfragmentos" in normalized_skill
            or "dreamshardmagnet" in normalized_skill
        )
        entry["has_dream_shard_bonus"] = (
            "dream_shard_bonus" in active_groups
        )
        candidates.append(
            (score, frequency_seconds, int(entry.get("id") or 0), entry)
        )

    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1], candidate[2]))
    team = [candidate[3] for candidate in candidates[:5]]
    return {
        "team": team,
        "collection_size": len(inventory),
        "has_direct_skill": any(entry["has_dream_shard_skill"] for entry in team),
        "has_bonus_skill": any(
            entry["has_dream_shard_bonus"] for entry in team
        ),
    }


def specialty_role(specialty):
    normalized = normalize_header(specialty)
    if normalized in {"bayas", "berry", "berries"}:
        return "berries"
    if normalized in {"ingrediente", "ingredientes", "ingredient", "ingredients"}:
        return "ingredients"
    if normalized in {"habilidad", "habilidades", "skill", "skills"}:
        return "skills"
    return "other"


def classify_subskill(value):
    normalized = normalize_header(value)
    for group, aliases in SUBSKILL_GROUPS.items():
        if normalized in aliases:
            return group
    return ""


def evaluate_pokemon(entry):
    role = specialty_role(entry.get("specialty", ""))
    score = 50
    strengths = []
    warnings = []
    factors = []

    def add_factor(status, title, detail):
        factors.append({"status": status, "title": title, "detail": detail})

    effects = NATURE_EFFECTS.get(normalize_header(entry.get("nature", "")))
    neutralized = str(entry.get("nature_neutralized", "0")).lower() in {
        "1",
        "true",
        "yes",
        "on",
    }

    nature_points = {
        "berries": {"speed": (12, -10)},
        "ingredients": {
            "ingredients": (14, -12),
            "speed": (6, -5),
        },
        "skills": {"skill": (14, -12), "speed": (6, -5)},
        "other": {"speed": (8, -7)},
    }[role]
    trait_names = {
        "speed": "velocidad de ayuda",
        "ingredients": "hallazgo de ingredientes",
        "skill": "activación de habilidad",
        "energy": "recuperación de energía",
        "experience": "EXP",
    }
    if effects and not neutralized:
        positive, negative = effects
        if positive in nature_points:
            points = nature_points[positive][0]
            score += points
            strengths.append(f"Naturaleza favorable para el rol (+{points})")
            add_factor(
                "good",
                f"Naturaleza {entry['nature']}",
                f"Aumenta {trait_names[positive]}, útil para el rol {role}; "
                f"suma {points} puntos.",
            )
        else:
            add_factor(
                "neutral",
                f"Naturaleza {entry['nature']}",
                f"Aumenta {trait_names[positive]}, pero ese atributo no suma "
                f"puntos directos al rol {role}.",
            )
        if negative in nature_points:
            points = nature_points[negative][1]
            score += points
            warnings.append(
                "La naturaleza reduce una característica útil para este rol; "
                "la Menta Neutra puede quitar ese efecto, pero también elimina "
                "la bonificación positiva y no se puede deshacer."
            )
            add_factor(
                "bad",
                f"Efecto negativo de {entry['nature']}",
                f"Reduce {trait_names[negative]}, útil para el rol {role}; "
                f"resta {abs(points)} puntos.",
            )
        else:
            add_factor(
                "neutral",
                f"Efecto negativo de {entry['nature']}",
                f"Reduce {trait_names[negative]}, pero no se puntúa para el "
                f"rol {role}.",
            )
    elif effects and neutralized:
        warnings.append(
            "La Menta Neutra está aplicada: la naturaleza no aporta efectos "
            "positivos ni negativos."
        )
        add_factor(
            "neutral",
            "Menta Neutra",
            "Anula los efectos positivos y negativos de la naturaleza; no suma "
            "ni resta puntos.",
        )
    elif entry.get("nature"):
        add_factor(
            "neutral",
            f"Naturaleza {entry['nature']}",
            "No modifica los atributos que esta valoración puntúa.",
        )
    else:
        add_factor(
            "missing",
            "Naturaleza sin registrar",
            "No se puede incluir su efecto en la puntuación.",
        )

    subskill_points = ROLE_SUBSKILL_POINTS[role]
    active_groups = []
    try:
        pokemon_level = int(Decimal(str(entry.get("level") or 0)))
    except (InvalidOperation, TypeError, ValueError):
        pokemon_level = 0
    for unlock_level, field in zip(SUBSKILL_UNLOCK_LEVELS, SUBSKILL_FIELDS):
        skill_name = entry.get(field, "")
        group = classify_subskill(skill_name)
        if not group:
            continue
        active_groups.append(group)
        points = subskill_points.get(group, 0)
        if points:
            score += points
            strengths.append(f"{skill_name} (+{points})")
            detail = f"Aporta {points} puntos potenciales al rol {role}."
            status = "good"
        else:
            detail = f"No aporta puntos directos a la valoración del rol {role}."
            status = "bad"
        if pokemon_level and pokemon_level < unlock_level:
            detail += (
                f" Se desbloquea en Nv. {unlock_level}; la puntuación la "
                "considera como potencial futuro."
            )
        add_factor(status, f"{skill_name} · Nv. {unlock_level}", detail)

    if not active_groups:
        add_factor(
            "missing",
            "Subhabilidades sin registrar",
            "La puntuación no puede valorar sus cinco espacios.",
        )

    if role == "ingredients":
        ingredients = [
            normalize_header(entry.get(field, ""))
            for field in ("ingredient_1", "ingredient_2", "ingredient_3")
            if entry.get(field)
        ]
        if len(ingredients) == 3:
            distinct_ingredients = len(set(ingredients))
            if distinct_ingredients == 1:
                score += 6
                profile = "AAA · enfoque en un ingrediente"
            elif distinct_ingredients == 2:
                score += 4
                profile = "Dos ingredientes · equilibrio entre enfoque y variedad"
            else:
                score += 4
                profile = "ABC · variedad para distintas recetas"
            strengths.append(f"Distribución {profile} (+{6 if distinct_ingredients == 1 else 4})")
            add_factor(
                "good",
                "Distribución de ingredientes",
                f"{profile}; suma {6 if distinct_ingredients == 1 else 4} "
                "puntos orientativos.",
            )
        else:
            profile = "Incompleta · confirma los tres ingredientes"
            warnings.append(
                "Faltan ingredientes para valorar la distribución; no se aplica "
                "ninguna penalización."
            )
            add_factor(
                "missing",
                "Distribución de ingredientes",
                "Faltan ingredientes; no suma ni resta puntos.",
            )
    else:
        profile = ""

    main_skill = normalize_header(entry.get("main_skill", ""))
    if main_skill:
        if any(term in main_skill for term in ("imaningredientes", "ingredientmagnet", "ingredientdraw")):
            skill_role = "ingredients"
            skill_effect = "otorga ingredientes"
        elif any(term in main_skill for term in ("imanbayas", "berrymagnet", "berryburst")):
            skill_role = "berries"
            skill_effect = "aporta bayas"
        elif any(term in main_skill for term in ("imanfragmentos", "dreamshardmagnet")):
            skill_role = "dream shards"
            skill_effect = "aporta fragmentos de sueño"
        else:
            skill_role = ""
            skill_effect = ""
        if skill_role and skill_role == role:
            skill_detail = f"Su efecto ({skill_effect}) coincide con su especialidad."
            skill_status = "good"
        elif skill_role:
            skill_detail = (
                f"Su efecto ({skill_effect}) favorece el rol {skill_role}, no "
                f"la especialidad {role}."
            )
            skill_status = "neutral"
        else:
            skill_detail = (
                "La habilidad principal depende de la especie y no se puntúa "
                "en esta valoración."
            )
            skill_status = "neutral"
        if entry.get("main_skill_level"):
            skill_detail += f" Nivel registrado: {entry['main_skill_level']}."
        if entry.get("main_skill_description"):
            skill_detail += f" Efecto anotado: {entry['main_skill_description']}"
        add_factor(skill_status, entry["main_skill"], skill_detail)

    try:
        carry_value = Decimal(str(entry.get("carry_limit") or ""))
        carry_limit = (
            int(carry_value)
            if carry_value.is_finite()
            and carry_value == carry_value.to_integral_value()
            else 0
        )
    except (InvalidOperation, TypeError, ValueError):
        carry_limit = 0
    if carry_limit > 0:
        capacity_points = min(6, carry_limit // 5)
        score += capacity_points
        strengths.append(f"Capacidad para llevar {carry_limit} (+{capacity_points})")
        add_factor(
            "good" if capacity_points else "neutral",
            f"Capacidad de carga: {carry_limit}",
            f"Añade {capacity_points} puntos orientativos (1 por cada 5 "
            "espacios, con un máximo de 6); ayuda a evitar que el inventario "
            "se llene, pero no mide la producción exacta.",
        )
    else:
        add_factor(
            "missing",
            "Capacidad de carga sin registrar",
            "No se incluye en la puntuación.",
        )

    if entry.get("pokemon_power"):
        add_factor(
            "neutral",
            f"Poder de ayuda: {entry['pokemon_power']}",
            "Dato actual de la ficha; puede cambiar al subir de nivel y no "
            "suma puntos por sí solo.",
        )
    if entry.get("energy"):
        add_factor(
            "neutral",
            f"Energía actual: {entry['energy']}%",
            "Afecta al rendimiento del momento, no a la calidad potencial "
            "permanente del Pokémon.",
        )

    score = max(0, min(100, score))
    if score >= 80:
        label = "Excelente"
    elif score >= 65:
        label = "Bueno"
    elif score >= 50:
        label = "Situacional"
    else:
        label = "Flojo para su rol"

    if not entry.get("nature") and not active_groups:
        warnings.append(
            "Faltan naturaleza y subhabilidades: la puntuación es provisional."
        )
    elif not entry.get("nature"):
        warnings.append("Añade la naturaleza para completar la valoración.")

    upgradeable_groups = {
        "helping_speed_s": "helping_speed_m",
        "ingredient_finder_s": "ingredient_finder_m",
        "skill_trigger_s": "skill_trigger_m",
        "skill_level_s": "skill_level_m",
        "inventory_s": "inventory_m",
        "inventory_m": "inventory_l",
        "energy_recovery_s": "energy_recovery_m",
    }
    if any(
        group in upgradeable_groups and upgradeable_groups[group] not in active_groups
        for group in active_groups
    ):
        warnings.append(
            "Alguna subhabilidad podría mejorar de categoría con una Semilla "
            "Habilidad Secundaria si es elegible; la mejora disponible se elige "
            "al azar."
        )

    return {
        "score": score,
        "label": label,
        "strengths": strengths[:4],
        "warnings": warnings,
        "factors": factors,
        "ingredient_profile": profile,
    }


def collection_key(entry):
    pokemon = normalize_header(entry.get("pokemon", ""))
    pokedex = re.sub(r"\D", "", str(entry.get("pokedex", ""))) or pokemon
    return (
        pokedex,
        pokemon,
        normalize_header(entry.get("variant", "")),
        normalize_header(entry.get("gender", "")) or "desconocido",
        str(entry.get("is_shiny", "0")).lower() in {"1", "true", "yes", "on"},
    )


def format_duration(seconds):
    try:
        total_seconds = int(
            Decimal(str(seconds)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    except (InvalidOperation, TypeError, ValueError):
        return ""
    if total_seconds < 0:
        return ""
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_number(value):
    return format(int(value), ",").replace(",", ".")


def duration_parts(seconds):
    formatted = format_duration(seconds)
    if not formatted:
        return {"hours": "", "minutes": "", "seconds": ""}
    hours, minutes, seconds = formatted.split(":")
    return {"hours": hours, "minutes": minutes, "seconds": seconds}


@contextmanager
def get_connection(database_path):
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def validate_database_backup(database_path):
    with closing(sqlite3.connect(database_path)) as connection:
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if integrity != "ok":
            raise ValueError("La copia de seguridad está dañada.")
        if not {"inventory", "pokemon_catalog"}.issubset(tables):
            raise ValueError(
                "El archivo no contiene una copia de seguridad de Pokémon Sleep."
            )
        inventory_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(inventory)")
        }
        if not {"id", "pokemon"}.issubset(inventory_columns):
            raise ValueError(
                "La tabla de inventario de la copia no tiene el formato esperado."
            )


def temporary_database_path():
    descriptor, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(descriptor)
    return Path(path)


def seed_recipe_catalog(connection):
    catalog_path = APP_DIR / "recipe_catalog.json"
    try:
        recipes = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"No se pudo cargar el catálogo de recetas incluido: {error}"
        ) from error

    for slug, name in INGREDIENTS.items():
        connection.execute(
            """
            INSERT OR IGNORE INTO ingredient_inventory (slug, name)
            VALUES (?, ?)
            """,
            (slug, name),
        )
    for recipe in recipes:
        connection.execute(
            """
            INSERT INTO recipe_catalog (
                recipe_key, name, category, pot_size, base_power,
                ingredients, source_url, image_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(recipe_key) DO UPDATE SET
                name = excluded.name,
                category = excluded.category,
                pot_size = excluded.pot_size,
                base_power = excluded.base_power,
                ingredients = excluded.ingredients,
                source_url = excluded.source_url,
                image_url = excluded.image_url
            """,
            (
                recipe["recipe_key"],
                recipe["name"],
                recipe["category"],
                recipe["pot_size"],
                recipe["base_power"],
                json.dumps(recipe["ingredients"], ensure_ascii=False),
                recipe["source_url"],
                recipe.get("recipe_image_url", ""),
            ),
        )


def initialize_database(database_path):
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with get_connection(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS catalog (
                pokemon TEXT PRIMARY KEY COLLATE NOCASE,
                pokedex TEXT NOT NULL DEFAULT '',
                pokemon_type TEXT NOT NULL DEFAULT '',
                sleep_type TEXT NOT NULL DEFAULT '',
                specialty TEXT NOT NULL DEFAULT '',
                frequency TEXT NOT NULL DEFAULT '',
                berry TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pokedex TEXT NOT NULL DEFAULT '',
                pokemon TEXT NOT NULL,
                variant TEXT NOT NULL DEFAULT '',
                is_shiny INTEGER NOT NULL DEFAULT 0,
                is_favorite INTEGER NOT NULL DEFAULT 0,
                level TEXT NOT NULL DEFAULT '',
                pokemon_type TEXT NOT NULL DEFAULT '',
                sleep_type TEXT NOT NULL DEFAULT '',
                specialty TEXT NOT NULL DEFAULT '',
                berry TEXT NOT NULL DEFAULT '',
                frequency TEXT NOT NULL DEFAULT '',
                current_frequency TEXT NOT NULL DEFAULT '',
                ingredient_1 TEXT NOT NULL DEFAULT '',
                ingredient_2 TEXT NOT NULL DEFAULT '',
                ingredient_3 TEXT NOT NULL DEFAULT '',
                ingredient_quantity_1 TEXT NOT NULL DEFAULT '',
                ingredient_quantity_2 TEXT NOT NULL DEFAULT '',
                ingredient_quantity_3 TEXT NOT NULL DEFAULT '',
                berry_quantity TEXT NOT NULL DEFAULT '',
                pokemon_power TEXT NOT NULL DEFAULT '',
                carry_limit TEXT NOT NULL DEFAULT '',
                candy_count TEXT NOT NULL DEFAULT '',
                experience_to_next TEXT NOT NULL DEFAULT '',
                encounter_date TEXT NOT NULL DEFAULT '',
                encounter_location TEXT NOT NULL DEFAULT '',
                shared_sleep_minutes TEXT NOT NULL DEFAULT '',
                nature TEXT NOT NULL DEFAULT '',
                nature_neutralized INTEGER NOT NULL DEFAULT 0,
                keep_preference INTEGER NOT NULL DEFAULT 0,
                gender TEXT NOT NULL DEFAULT '',
                main_skill TEXT NOT NULL DEFAULT '',
                main_skill_level TEXT NOT NULL DEFAULT '',
                main_skill_description TEXT NOT NULL DEFAULT '',
                ribbon_level TEXT NOT NULL DEFAULT '0',
                evolutions_remaining TEXT NOT NULL DEFAULT '',
                energy TEXT NOT NULL DEFAULT '100',
                obtained_as TEXT NOT NULL DEFAULT 'unknown',
                evolution_count TEXT NOT NULL DEFAULT '0',
                subskill_10 TEXT NOT NULL DEFAULT '',
                subskill_25 TEXT NOT NULL DEFAULT '',
                subskill_50 TEXT NOT NULL DEFAULT '',
                subskill_70 TEXT NOT NULL DEFAULT '',
                subskill_80 TEXT NOT NULL DEFAULT '',
                source_key TEXT UNIQUE
            )
            """
        )
        inventory_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(inventory)")
        }
        for old_field, new_field in (
            ("subskill_75", "subskill_70"),
            ("subskill_100", "subskill_80"),
        ):
            if old_field in inventory_columns and new_field not in inventory_columns:
                connection.execute(
                    f"ALTER TABLE inventory RENAME COLUMN {old_field} TO {new_field}"
                )
            elif old_field in inventory_columns and new_field in inventory_columns:
                connection.execute(
                    f"UPDATE inventory SET {new_field} = {old_field} "
                    f"WHERE ({new_field} IS NULL OR {new_field} = '') "
                    f"AND {old_field} IS NOT NULL AND {old_field} != ''"
                )
                connection.execute(
                    f"ALTER TABLE inventory DROP COLUMN {old_field}"
                )
        inventory_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(inventory)")
        }
        for column, default in (
            ("current_frequency", ""),
            ("gender", ""),
            ("ribbon_level", "0"),
            ("evolutions_remaining", ""),
            ("energy", "100"),
            ("obtained_as", "unknown"),
            ("evolution_count", "0"),
            ("ingredient_quantity_1", ""),
            ("ingredient_quantity_2", ""),
            ("ingredient_quantity_3", ""),
            ("berry_quantity", ""),
            ("pokemon_power", ""),
            ("carry_limit", ""),
            ("candy_count", ""),
            ("experience_to_next", ""),
            ("encounter_date", ""),
            ("encounter_location", ""),
            ("shared_sleep_minutes", ""),
            ("main_skill_description", ""),
        ):
            if column not in inventory_columns:
                connection.execute(
                    f"ALTER TABLE inventory ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'"
                )
        if "nature_neutralized" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory ADD COLUMN nature_neutralized "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "keep_preference" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory ADD COLUMN keep_preference "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "is_shiny" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory ADD COLUMN is_shiny INTEGER NOT NULL DEFAULT 0"
            )
        if "is_favorite" not in inventory_columns:
            connection.execute(
                "ALTER TABLE inventory ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS pokemon_catalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pokedex TEXT NOT NULL DEFAULT '',
                pokemon TEXT NOT NULL COLLATE NOCASE,
                variant TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
                pokemon_type TEXT NOT NULL DEFAULT '',
                sleep_type TEXT NOT NULL DEFAULT '',
                specialty TEXT NOT NULL DEFAULT '',
                base_frequency TEXT NOT NULL DEFAULT '',
                berry TEXT NOT NULL DEFAULT '',
                possible_ingredients TEXT NOT NULL DEFAULT '[]',
                main_skill TEXT NOT NULL DEFAULT '',
                gender_ratio TEXT NOT NULL DEFAULT '',
                has_prevolution INTEGER NOT NULL DEFAULT -1,
                evolutions_remaining TEXT NOT NULL DEFAULT '',
                evolves_to TEXT NOT NULL DEFAULT '[]',
                evolution_options_checked INTEGER NOT NULL DEFAULT 0,
                source_url TEXT NOT NULL DEFAULT '',
                details_checked INTEGER NOT NULL DEFAULT 0,
                shiny_image_url TEXT NOT NULL DEFAULT '',
                shiny_image_checked INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT '',
                UNIQUE(pokemon COLLATE NOCASE, variant COLLATE NOCASE)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS recipe_catalog (
                recipe_key TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                pot_size INTEGER NOT NULL,
                base_power INTEGER NOT NULL,
                ingredients TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                image_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        recipe_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(recipe_catalog)")
        }
        if "image_url" not in recipe_columns:
            connection.execute(
                "ALTER TABLE recipe_catalog ADD COLUMN image_url "
                "TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS recipe_progress (
                recipe_key TEXT PRIMARY KEY
                    REFERENCES recipe_catalog(recipe_key) ON DELETE CASCADE,
                discovered INTEGER NOT NULL DEFAULT 0
                    CHECK(discovered IN (0, 1)),
                level INTEGER NOT NULL DEFAULT 1
                    CHECK(level BETWEEN 1 AND 70)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS event_calendar (
                event_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT '',
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO event_calendar (
                event_id, name, category, start_date, end_date, source_url
            ) VALUES (
                'g74', 'Semana de la comilona copiosa Vol. 1',
                'Evento Menor', '2026-11-16', '2026-11-23',
                'https://www.pokexperto.net/index2.php?seccion=pokemonsleep/evento&id=g74'
            )
            """
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO event_calendar (
                event_id, name, category, start_date, end_date, source_url
            ) VALUES (
                'g76', 'Semana de las habilidades Vol. 4',
                'Evento Menor', '2026-12-07', '2026-12-14',
                'https://www.pokexperto.net/index2.php?seccion=pokemonsleep/evento&id=g76'
            )
            """
        )
        recipe_progress_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(recipe_progress)")
        }
        if "level" not in recipe_progress_columns:
            connection.execute(
                "ALTER TABLE recipe_progress ADD COLUMN level "
                "INTEGER NOT NULL DEFAULT 1 CHECK(level BETWEEN 1 AND 70)"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ingredient_inventory (
                slug TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                quantity INTEGER CHECK(quantity IS NULL OR quantity >= 0)
            )
            """
        )
        catalog_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(pokemon_catalog)")
        }
        if "evolutions_remaining" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN evolutions_remaining "
                "TEXT NOT NULL DEFAULT ''"
            )
        if "has_prevolution" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN has_prevolution "
                "INTEGER NOT NULL DEFAULT -1"
            )
        if "evolves_to" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN evolves_to "
                "TEXT NOT NULL DEFAULT '[]'"
            )
        if "evolution_options_checked" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN evolution_options_checked "
                "INTEGER NOT NULL DEFAULT 0"
            )
        if "shiny_image_url" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN shiny_image_url "
                "TEXT NOT NULL DEFAULT ''"
            )
        if "shiny_image_checked" not in catalog_columns:
            connection.execute(
                "ALTER TABLE pokemon_catalog ADD COLUMN shiny_image_checked "
                "INTEGER NOT NULL DEFAULT 0"
            )
        connection.execute(
            """
            INSERT OR IGNORE INTO pokemon_catalog (
                pokedex, pokemon, variant, pokemon_type, sleep_type, specialty,
                base_frequency, berry, possible_ingredients
            )
            SELECT pokedex, pokemon, '', pokemon_type, sleep_type, specialty,
                   frequency, berry, '[]'
            FROM catalog
            """
        )
        subskill_columns = ", ".join(SUBSKILL_FIELDS)
        for inventory_entry in connection.execute(
            f"SELECT id, {subskill_columns} FROM inventory"
        ).fetchall():
            for field in SUBSKILL_FIELDS:
                translated = normalize_subskill(inventory_entry[field])
                if translated != inventory_entry[field]:
                    connection.execute(
                        f"UPDATE inventory SET {field} = ? WHERE id = ?",
                        (translated, inventory_entry["id"]),
                    )
        seed_recipe_catalog(connection)


def import_workbook(database_path, uploaded_file, filename):
    workbook_bytes = uploaded_file.read()
    if not workbook_bytes:
        raise ValueError("El archivo está vacío.")

    try:
        workbook = load_workbook(
            filename=BytesIO(workbook_bytes),
            read_only=True,
            data_only=True,
        )
    except (BadZipFile, InvalidFileException, OSError, ValueError, EOFError) as error:
        raise ValueError("No se pudo leer el archivo. Asegúrate de subir un XLSX válido.") from error

    if "BaseData" not in workbook.sheetnames and "MiEquipo" not in workbook.sheetnames:
        raise ValueError("El archivo no contiene una pestaña «BaseData» ni «MiEquipo».")

    catalog_rows = (
        worksheet_rows(workbook["BaseData"]) if "BaseData" in workbook.sheetnames else []
    )
    inventory_rows = (
        worksheet_rows(workbook["MiEquipo"]) if "MiEquipo" in workbook.sheetnames else []
    )

    if not catalog_rows and not inventory_rows:
        raise ValueError("No se encontraron Pokémon en «BaseData» ni «MiEquipo».")

    source_name = Path(filename or "inventario.xlsx").name
    catalog_count = 0
    inventory_count = 0
    with get_connection(database_path) as connection:
        for raw_record in catalog_rows:
            pokemon = raw_record["pokemon"]
            values = [raw_record.get(field, "") for field in CATALOG_FIELDS]
            connection.execute(
                """
                INSERT INTO catalog (
                    pokedex, pokemon, pokemon_type, sleep_type, specialty, frequency, berry
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pokemon) DO UPDATE SET
                    pokedex = excluded.pokedex,
                    pokemon_type = excluded.pokemon_type,
                    sleep_type = excluded.sleep_type,
                    specialty = excluded.specialty,
                    frequency = excluded.frequency,
                    berry = excluded.berry
                """,
                values,
            )
            normalized_record = split_variant(dict(raw_record))
            if not normalized_record.get("variant"):
                connection.execute(
                    """
                    INSERT INTO pokemon_catalog (
                        pokedex, pokemon, variant, pokemon_type, sleep_type, specialty,
                        base_frequency, berry, possible_ingredients
                    ) VALUES (?, ?, '', ?, ?, ?, ?, ?, '[]')
                    ON CONFLICT(pokemon, variant) DO UPDATE SET
                        pokedex = excluded.pokedex,
                        pokemon_type = excluded.pokemon_type,
                        sleep_type = excluded.sleep_type,
                        specialty = excluded.specialty,
                        base_frequency = excluded.base_frequency,
                        berry = excluded.berry
                    """,
                    [
                        normalized_record.get("pokedex", ""),
                        normalized_record["pokemon"],
                        normalized_record.get("pokemon_type", ""),
                        normalized_record.get("sleep_type", ""),
                        normalized_record.get("specialty", ""),
                        normalized_record.get("frequency", ""),
                        normalized_record.get("berry", ""),
                    ],
                )
            catalog_count += 1

        catalog_entries = [
            dict(row)
            for row in connection.execute(
                "SELECT pokedex, pokemon, variant, base_frequency FROM pokemon_catalog"
            ).fetchall()
        ]
        for row_number, raw_record in enumerate(inventory_rows, start=2):
            if not has_inventory_instance_details(raw_record):
                continue
            record = split_variant(raw_record)
            if not record.get("frequency"):
                catalog_entry = find_catalog_match(
                    record.get("pokedex", ""),
                    record.get("pokemon", ""),
                    record.get("variant", ""),
                    catalog_entries,
                )
                if catalog_entry:
                    record["frequency"] = catalog_entry["base_frequency"]
            for field in ("is_shiny", "is_favorite", "nature_neutralized"):
                if field in record:
                    record[field] = int(
                        normalize_header(record[field])
                        in {"1", "true", "yes", "si", "on", "shiny", "variocolor", "favorito", "favorita"}
                    )
            values = [
                record.get(
                    field,
                    "0"
                    if field in {"is_shiny", "is_favorite", "nature_neutralized"}
                    else "",
                )
                for field in POKEMON_FIELDS
            ]
            source_key = f"{source_name}:{row_number}"
            placeholders = ", ".join("?" for _ in range(len(POKEMON_FIELDS) + 1))
            columns = ", ".join(POKEMON_FIELDS) + ", source_key"
            updates = ", ".join(
                f"{field} = excluded.{field}" for field in POKEMON_FIELDS
            )
            connection.execute(
                f"""
                INSERT INTO inventory ({columns}) VALUES ({placeholders})
                ON CONFLICT(source_key) DO UPDATE SET {updates}
                """,
                values + [source_key],
            )
            inventory_count += 1

    workbook.close()
    return catalog_count, inventory_count


def create_app(database_path=DATABASE_PATH):
    database_path = Path(database_path)
    initialize_database(database_path)
    with get_connection(database_path) as connection:
        canonical_entries = connection.execute(
            "SELECT * FROM pokemon_catalog WHERE source_url != ''"
        ).fetchall()
        if canonical_entries:
            reconcile_catalog_variants(connection, canonical_entries)
    app = Flask(__name__)
    app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.urandom(32)
    app.config["DATABASE_PATH"] = database_path
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024
    app.jinja_env.globals["asset_path"] = image_asset_path
    app.extensions["event_calendar_sync_attempted_at"] = None
    event_calendar_sync_lock = Lock()

    def refresh_event_calendar(force=False):
        if app.config.get("TESTING") and not force:
            return ""

        with event_calendar_sync_lock:
            now = datetime.now(timezone.utc)
            last_attempt = app.extensions["event_calendar_sync_attempted_at"]
            if (
                not force
                and last_attempt is not None
                and now - last_attempt < timedelta(hours=24)
            ):
                return ""
            app.extensions["event_calendar_sync_attempted_at"] = now

            try:
                events = fetch_event_calendar_from_pokexperto()
            except EventCalendarSyncError as error:
                app.logger.warning(
                    "Pokéxperto event calendar sync failed: %s", error
                )
                return str(error)

            updated_at = now.isoformat()
            with get_connection(app.config["DATABASE_PATH"]) as connection:
                connection.execute("DELETE FROM event_calendar")
                connection.executemany(
                    """
                    INSERT INTO event_calendar (
                        event_id, name, category, start_date, end_date,
                        source_url, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            event["event_id"],
                            event["name"],
                            event["category"],
                            event["start_date"],
                            event["end_date"],
                            event["source_url"],
                            updated_at,
                        )
                        for event in events
                    ],
                )
            return ""

    @app.get("/")
    def index():
        search = request.args.get("q", "").strip()
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            inventory_rows = connection.execute(
                """
                SELECT * FROM inventory
                ORDER BY
                    CASE WHEN pokedex GLOB '[0-9]*' THEN 0 ELSE 1 END,
                    CAST(pokedex AS INTEGER),
                    pokemon COLLATE NOCASE,
                    variant COLLATE NOCASE,
                    id
                """
            ).fetchall()
            catalog_count = connection.execute(
                "SELECT COUNT(*) FROM pokemon_catalog"
            ).fetchone()[0]
        all_inventory = registered_inventory_entries(inventory_rows)
        if search:
            search_key = search.casefold()
            pokemon = [
                entry
                for entry in all_inventory
                if any(
                    search_key in str(entry.get(field) or "").casefold()
                    for field in ("pokemon", "variant", "specialty")
                )
            ]
        else:
            pokemon = all_inventory

        collection_groups = defaultdict(list)
        for entry in all_inventory:
            assessment = evaluate_pokemon(entry)
            entry["value_score"] = assessment["score"]
            collection_groups[collection_key(entry)].append(entry)

        pokemon = [dict(entry) for entry in pokemon]
        for entry in pokemon:
            entry["estimated_frequency"] = inventory_frequency_estimate(entry)
            assessment = evaluate_pokemon(entry)
            entry["value_score"] = assessment["score"]
            entry["value_label"] = assessment["label"]
            entry["value_strengths"] = assessment["strengths"]
            entry["value_warnings"] = assessment["warnings"]
            entry["value_factors"] = assessment["factors"]
            entry["ingredient_profile"] = assessment["ingredient_profile"]
            siblings = collection_groups[collection_key(entry)]
            if entry["keep_preference"]:
                entry["recommendation"] = "Conservar · preferencia marcada"
                entry["recommendation_reason"] = (
                    "Has indicado que quieres conservar este ejemplar."
                )
                entry["recommendation_class"] = "keep"
            elif len(siblings) == 1:
                entry["recommendation"] = "Conservar · ejemplar único"
                entry["recommendation_reason"] = (
                    "Protegido: no hay otro de esta variante, sexo y condición shiny."
                )
                entry["recommendation_class"] = "keep"
            else:
                best_score = max(sibling["value_score"] for sibling in siblings)
                if entry["value_score"] < 55 and best_score - entry["value_score"] >= 12:
                    entry["recommendation"] = "Candidato a enviar al profesor"
                    entry["recommendation_reason"] = (
                        "Su valoración es claramente inferior a otro ejemplar "
                        "del mismo grupo. Revísalo antes de decidir."
                    )
                    entry["recommendation_class"] = "candidate"
                else:
                    entry["recommendation"] = "Conservar o comparar"
                    entry["recommendation_reason"] = (
                        "Hay duplicados de esta variante, sexo y condición shiny; "
                        "compáralos antes de decidir."
                    )
                    entry["recommendation_class"] = "keep"
            decorate_inventory_entry(entry)
        return render_template(
            "index.html",
            pokemon=pokemon,
            search=search,
            catalog_count=catalog_count,
        )

    @app.get("/recipes")
    def recipes():
        selected_category = request.args.get("category", "").strip()
        if selected_category not in RECIPE_CATEGORIES.values():
            selected_category = ""
        selected_status = request.args.get("status", "all").strip()
        if selected_status not in {"all", "missing", "discovered", "cookable"}:
            selected_status = "all"

        with get_connection(app.config["DATABASE_PATH"]) as connection:
            recipe_rows = connection.execute(
                """
                SELECT recipe_catalog.*, COALESCE(recipe_progress.discovered, 0)
                    AS discovered, COALESCE(recipe_progress.level, 1)
                    AS recipe_level
                FROM recipe_catalog
                LEFT JOIN recipe_progress USING (recipe_key)
                ORDER BY
                    CASE recipe_catalog.category
                        WHEN 'Curris' THEN 0
                        WHEN 'Ensaladas' THEN 1
                        ELSE 2
                    END,
                    recipe_catalog.pot_size,
                    recipe_catalog.name COLLATE NOCASE
                """
            ).fetchall()
            stock_rows = connection.execute(
                "SELECT slug, name, quantity FROM ingredient_inventory ORDER BY name"
            ).fetchall()
            last_updated = connection.execute(
                "SELECT MAX(updated_at) FROM recipe_catalog"
            ).fetchone()[0]

        stock = {row["slug"]: row["quantity"] for row in stock_rows}
        ingredients = [
            {
                "slug": row["slug"],
                "name": row["name"],
                "quantity": row["quantity"],
                "image": ingredient_image_path(row["name"]),
            }
            for row in stock_rows
        ]
        recipe_entries = []
        for row in recipe_rows:
            entry = dict(row)
            entry["ingredients"] = json.loads(entry["ingredients"])
            entry["image"] = image_asset_path("recipes", entry["recipe_key"])
            shortages = []
            has_unknown_stock = False
            for ingredient in entry["ingredients"]:
                ingredient["image"] = ingredient_image_path(
                    ingredient["name"]
                )
                available = stock.get(ingredient["slug"])
                ingredient["available"] = available
                ingredient["shortage"] = (
                    max(0, ingredient["quantity"] - available)
                    if available is not None
                    else None
                )
                if available is None:
                    has_unknown_stock = True
                elif ingredient["shortage"]:
                    shortages.append(ingredient)
            entry["availability"] = (
                "unknown"
                if has_unknown_stock
                else "shortage"
                if shortages
                else "ready"
            )
            entry["shortages"] = shortages
            if selected_category and entry["category"] != selected_category:
                continue
            if selected_status == "missing" and entry["discovered"]:
                continue
            if selected_status == "discovered" and not entry["discovered"]:
                continue
            if selected_status == "cookable" and entry["availability"] != "ready":
                continue
            recipe_entries.append(entry)

        return render_template(
            "recipes.html",
            recipes=recipe_entries,
            ingredients=ingredients,
            categories=list(RECIPE_CATEGORIES.values()),
            selected_category=selected_category,
            selected_status=selected_status,
            last_updated=last_updated,
        )

    @app.get("/recipes/<recipe_key>/team")
    def recipe_team(recipe_key):
        try:
            meals = int(request.args.get("meals", "21"))
        except ValueError:
            flash("Escribe cuántas comidas quieres preparar esta semana.", "error")
            return redirect(url_for("recipes"))
        if not 1 <= meals <= 21:
            flash("El número de comidas debe estar entre 1 y 21.", "error")
            return redirect(url_for("recipes"))

        with get_connection(app.config["DATABASE_PATH"]) as connection:
            recipe_row = connection.execute(
                "SELECT * FROM recipe_catalog WHERE recipe_key = ?",
                (recipe_key,),
            ).fetchone()
            inventory_rows = connection.execute(
                "SELECT * FROM inventory ORDER BY id"
            ).fetchall()
            stock_rows = connection.execute(
                "SELECT slug, quantity FROM ingredient_inventory"
            ).fetchall()

        if recipe_row is None:
            flash("No se encontró esa receta en el catálogo.", "error")
            return redirect(url_for("recipes"))

        recipe = dict(recipe_row)
        recipe["ingredients"] = json.loads(recipe["ingredients"])
        recipe["image"] = image_asset_path("recipes", recipe["recipe_key"])
        stock = {row["slug"]: row["quantity"] for row in stock_rows}
        for ingredient in recipe["ingredients"]:
            ingredient["image"] = ingredient_image_path(ingredient["name"])
            available = stock.get(ingredient["slug"])
            ingredient["weekly_quantity"] = ingredient["quantity"] * meals
            ingredient["available"] = available
            ingredient["needed_quantity"] = (
                ingredient["weekly_quantity"]
                if available is None
                else max(0, ingredient["weekly_quantity"] - available)
            )

        target_ingredients = [
            ingredient
            for ingredient in recipe["ingredients"]
            if ingredient["needed_quantity"] > 0
        ]
        if not target_ingredients:
            target_ingredients = [
                {
                    **ingredient,
                    "needed_quantity": ingredient["weekly_quantity"],
                }
                for ingredient in recipe["ingredients"]
            ]
        recommendation = recommend_recipe_team(
            inventory_rows, {"ingredients": target_ingredients}
        )
        return render_template(
            "recipe_team.html",
            recipe=recipe,
            meals=meals,
            recommendation=recommendation,
        )

    @app.get("/teams/dream-shards")
    def dream_shard_team():
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            inventory_rows = connection.execute(
                "SELECT * FROM inventory ORDER BY id"
            ).fetchall()
        recommendation = recommend_dream_shard_team(inventory_rows)
        return render_template(
            "dream_shard_team.html",
            recommendation=recommendation,
        )

    @app.get("/teams/snorlax")
    def snorlax_team():
        island_key = request.args.get("island", "verdegal").strip()
        if island_key not in SNORLAX_ISLANDS:
            flash("Elige una isla válida.", "error")
            return redirect(url_for("snorlax_team"))
        calendar_sync_error = refresh_event_calendar()

        bonus_text = request.args.get("island_bonus", "0").strip()
        if not bonus_text.isdecimal() or not 0 <= int(bonus_text) <= 100:
            flash("El bonus de zona debe ser un número entre 0 y 100.", "error")
            return redirect(url_for("snorlax_team", island=island_key))
        island_bonus = int(bonus_text)

        rank_text = request.args.get("target_rank", "")
        default_rank_index = SNORLAX_RANKS.index("Máster 18")
        try:
            target_rank_index = (
                default_rank_index if not rank_text else int(rank_text)
            )
        except ValueError:
            flash("Elige un rango objetivo válido.", "error")
            return redirect(url_for("snorlax_team", island=island_key))
        if not 0 <= target_rank_index < len(SNORLAX_RANKS):
            flash("Elige un rango objetivo válido.", "error")
            return redirect(url_for("snorlax_team", island=island_key))

        selected_category = request.args.get("dish_category", "").strip()
        if selected_category not in ("", *RECIPE_CATEGORIES.values()):
            selected_category = ""
            selection_error = "Elige una categoría de platos válida."
        else:
            selection_error = ""

        today = datetime.now().date()
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            calendar_entries = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT event_id, name, category, start_date, end_date,
                           source_url, updated_at
                    FROM event_calendar
                    WHERE end_date >= ?
                    ORDER BY start_date, name COLLATE NOCASE
                    """,
                    (today.isoformat(),),
                )
            ]
        active_events = active_events_on(calendar_entries, today)
        active_cooking_event = next(
            (
                event
                for event in active_events
                if event["event_id"] == "g74"
                or "comilonacopiosa" in normalize_header(event["name"])
            ),
            None,
        )
        active_event = (
            "bountiful_2026" if active_cooking_event else "none"
        )
        calendar_last_updated = max(
            (event["updated_at"] for event in calendar_entries),
            default="",
        )
        upcoming_events = [
            event for event in calendar_entries if event not in active_events
        ][:5]
        event_profile = request.args.get("event", active_event).strip()
        if event_profile not in {"none", "bountiful_2026", "custom"}:
            event_profile = "none"
            selection_error = "Elige un evento válido."

        def bounded_event_value(field, label, default, minimum, maximum):
            text = request.args.get(field, str(default)).strip()
            if (
                not text.isdecimal()
                or not minimum <= int(text) <= maximum
            ):
                return default, f"{label} debe estar entre {minimum} y {maximum}."
            return int(text), ""

        pot_text = request.args.get("pot_capacity", "121").strip()
        if not pot_text.isdecimal() or not 15 <= int(pot_text) <= 200:
            pot_capacity = 121
            selection_error = "La capacidad base del puchero debe estar entre 15 y 200."
        else:
            pot_capacity = int(pot_text)

        meals, event_value_error = bounded_event_value(
            "meals", "El número de comidas", 21, 1, 21
        )
        if event_value_error:
            selection_error = event_value_error

        custom_pot_bonus, event_value_error = bounded_event_value(
            "event_pot_bonus", "El bonus del puchero", 0, 0, 200
        )
        if event_value_error:
            selection_error = event_value_error
        custom_meal_bonus, event_value_error = bounded_event_value(
            "meal_bonus_pct", "El bonus general de platos", 0, 0, 1000
        )
        if event_value_error:
            selection_error = event_value_error
        custom_ingredient_bonus, event_value_error = bounded_event_value(
            "ingredient_bonus_pct", "El bonus del ingrediente", 0, 0, 1000
        )
        if event_value_error:
            selection_error = event_value_error
        custom_ingredient_slug = request.args.get(
            "event_ingredient", ""
        ).strip()
        if custom_ingredient_slug not in ("", *INGREDIENTS):
            custom_ingredient_slug = ""
            selection_error = "Elige un ingrediente válido para el bonus del evento."

        if event_profile == "bountiful_2026":
            event_pot_bonus = 30
            meal_bonus_pct = 0
            event_ingredient_slug = "frutos"
            ingredient_bonus_pct = 50
        elif event_profile == "custom":
            event_pot_bonus = custom_pot_bonus
            meal_bonus_pct = custom_meal_bonus
            event_ingredient_slug = custom_ingredient_slug
            ingredient_bonus_pct = custom_ingredient_bonus
        else:
            event_pot_bonus = 0
            meal_bonus_pct = 0
            event_ingredient_slug = ""
            ingredient_bonus_pct = 0

        selected_berries = request.args.getlist("berry")
        favorite_berries = SNORLAX_ISLANDS[island_key]["favorite_berries"]
        if island_key == "verdegal":
            selected_berries = list(dict.fromkeys(selected_berries))
            if (
                len(selected_berries) != 3
                or any(berry not in BERRY_NAMES for berry in selected_berries)
            ):
                selection_error = (
                    "En Isla Verdegal, marca las tres bayas favoritas de esta semana."
                )
            else:
                favorite_berries = tuple(selected_berries)

        rank_options = [
            {
                "index": index,
                "name": name,
                "threshold": format_number(
                    SNORLAX_ISLANDS[island_key]["thresholds"][index]
                ),
            }
            for index, name in enumerate(SNORLAX_RANKS)
        ]
        recommendation = None
        if not selection_error:
            with get_connection(app.config["DATABASE_PATH"]) as connection:
                inventory_rows = connection.execute(
                    "SELECT * FROM inventory ORDER BY id"
                ).fetchall()
                recipe_rows = connection.execute(
                    """
                    SELECT recipe_catalog.*, COALESCE(recipe_progress.level, 1)
                        AS recipe_level
                    FROM recipe_catalog
                    LEFT JOIN recipe_progress USING (recipe_key)
                    """
                ).fetchall()
                stock_rows = connection.execute(
                    "SELECT slug, quantity FROM ingredient_inventory"
                ).fetchall()
                ideal_catalog_rows = connection.execute(
                    """
                    SELECT * FROM pokemon_catalog
                    WHERE source_url != '' AND berry != '' AND base_frequency != ''
                    ORDER BY
                        CASE WHEN pokedex GLOB '[0-9]*' THEN 0 ELSE 1 END,
                        CAST(pokedex AS INTEGER),
                        pokemon COLLATE NOCASE,
                        variant COLLATE NOCASE
                    """
                ).fetchall()
            recommendation = recommend_snorlax_team(
                inventory_rows,
                island_key,
                favorite_berries,
                island_bonus,
                target_rank_index,
            )
            theoretical_entries = []
            for catalog_row in ideal_catalog_rows:
                entry = dict(catalog_row)
                possible_ingredients = json.loads(
                    entry.get("possible_ingredients") or "[]"
                )
                entry.update(
                    {
                        "frequency": entry["base_frequency"],
                        "current_frequency": "",
                        "level": "60",
                        "energy": "100",
                        "nature": "",
                        "nature_neutralized": 1,
                        "ribbon_level": "0",
                        "evolutions_remaining": "0",
                        "is_shiny": 0,
                        "source_key": "",
                        "ideal_ingredients": [
                            {
                                "name": ingredient,
                                "image": ingredient_image_path(ingredient),
                            }
                            for ingredient in dict.fromkeys(possible_ingredients)
                        ],
                    }
                )
                for slot, ingredient in enumerate(possible_ingredients[:3], start=1):
                    entry[f"ingredient_{slot}"] = ingredient
                for unlock_level in SUBSKILL_UNLOCK_LEVELS:
                    entry[f"subskill_{unlock_level}"] = ""
                theoretical_entries.append(entry)
            theoretical_recommendation = recommend_snorlax_team(
                theoretical_entries,
                island_key,
                favorite_berries,
                island_bonus,
                target_rank_index,
            )
            theoretical_cooking_plan = None
            if theoretical_recommendation["team"]:
                theoretical_cooking_plan = recommend_snorlax_recipe(
                    recipe_rows,
                    theoretical_recommendation["team"],
                    {},
                    selected_category,
                    pot_capacity,
                    meals,
                    event_pot_bonus,
                    meal_bonus_pct,
                    event_ingredient_slug,
                    ingredient_bonus_pct,
                )
                if theoretical_cooking_plan:
                    ideal_recipe = theoretical_cooking_plan["recipe"]
                    ideal_recipe["estimated_power_per_meal_display"] = (
                        format_number(ideal_recipe["estimated_power_per_meal"])
                    )
                    ideal_recipe["estimated_weekly_power_display"] = format_number(
                        ideal_recipe["estimated_weekly_power"]
                    )
                    theoretical_cooking_plan["event_ingredient_name"] = (
                        INGREDIENTS.get(event_ingredient_slug, "")
                    )
                    if ideal_recipe["team_ingredient_coverage"]:
                        combined_power = (
                            theoretical_recommendation["estimated_power"]
                            + ideal_recipe["estimated_weekly_power"]
                        )
                        thresholds = SNORLAX_ISLANDS[island_key]["thresholds"]
                        combined_ranks = [
                            index
                            for index, threshold in enumerate(thresholds)
                            if combined_power >= threshold
                        ]
                        if combined_ranks:
                            theoretical_recommendation["combined_power_display"] = (
                                format_number(combined_power)
                            )
                            theoretical_recommendation["combined_rank"] = (
                                SNORLAX_RANKS[combined_ranks[-1]]
                            )
            cooking_plan = recommend_snorlax_recipe(
                recipe_rows,
                inventory_rows,
                {row["slug"]: row["quantity"] for row in stock_rows},
                selected_category,
                pot_capacity,
                meals,
                event_pot_bonus,
                meal_bonus_pct,
                event_ingredient_slug,
                ingredient_bonus_pct,
            )
            recommendation["estimated_power_display"] = format_number(
                recommendation["estimated_power"]
            )
            theoretical_recommendation["estimated_power_display"] = format_number(
                theoretical_recommendation["estimated_power"]
            )
            for entry in theoretical_recommendation["team"]:
                entry["snorlax_weekly_power_display"] = format_number(
                    entry["snorlax_weekly_power"]
                )
            recommendation["target_threshold_display"] = format_number(
                recommendation["target_threshold"]
            )
            for entry in recommendation["team"]:
                entry["snorlax_weekly_power_display"] = format_number(
                    entry["snorlax_weekly_power"]
                )
            if cooking_plan:
                recipe = cooking_plan["recipe"]
                recipe["estimated_power_per_meal_display"] = format_number(
                    recipe["estimated_power_per_meal"]
                )
                recipe["estimated_weekly_power_display"] = format_number(
                    recipe["estimated_weekly_power"]
                )
                cooking_plan["event_ingredient_name"] = INGREDIENTS.get(
                    event_ingredient_slug, ""
                )
                for alternative in cooking_plan["alternatives"]:
                    alternative["estimated_weekly_power_display"] = format_number(
                        alternative["estimated_weekly_power"]
                    )

                if recipe["team_ingredient_coverage"]:
                    combined_power = (
                        recommendation["estimated_power"]
                        + recipe["estimated_weekly_power"]
                    )
                    thresholds = SNORLAX_ISLANDS[island_key]["thresholds"]
                    combined_rank_index = max(
                        index
                        for index, threshold in enumerate(thresholds)
                        if combined_power >= threshold
                    )
                    recommendation["combined_power_display"] = format_number(
                        combined_power
                    )
                    recommendation["combined_rank"] = SNORLAX_RANKS[
                        combined_rank_index
                    ]
                    recommendation["combined_progress"] = min(
                        100,
                        int(
                            combined_power
                            * 100
                            / recommendation["target_threshold"]
                        ),
                    )
                recommendation["cooking_plan"] = cooking_plan

        return render_template(
            "snorlax_team.html",
            islands=SNORLAX_ISLANDS,
            island_key=island_key,
            island=SNORLAX_ISLANDS[island_key],
            island_bonus=island_bonus,
            berry_options=BERRY_NAMES,
            categories=list(RECIPE_CATEGORIES.values()),
            selected_berries=selected_berries,
            favorite_berries=favorite_berries,
            selection_error=selection_error,
            rank_options=rank_options,
            target_rank_index=target_rank_index,
            selected_category=selected_category,
            event_profile=event_profile,
            active_events=active_events,
            upcoming_events=upcoming_events,
            calendar_last_updated=calendar_last_updated,
            calendar_sync_error=calendar_sync_error,
            pot_capacity=pot_capacity,
            meals=meals,
            event_pot_bonus=event_pot_bonus,
            meal_bonus_pct=meal_bonus_pct,
            event_ingredient_slug=event_ingredient_slug,
            ingredient_bonus_pct=ingredient_bonus_pct,
            custom_pot_bonus=custom_pot_bonus,
            custom_meal_bonus=custom_meal_bonus,
            custom_ingredient_slug=custom_ingredient_slug,
            custom_ingredient_bonus=custom_ingredient_bonus,
            ingredient_options=INGREDIENTS,
            recommendation=recommendation,
            theoretical_recommendation=(
                theoretical_recommendation if recommendation else None
            ),
            theoretical_cooking_plan=(
                theoretical_cooking_plan if recommendation else None
            ),
        )

    @app.post("/recipes/progress")
    def update_recipe_progress():
        recipe_key = request.form.get("recipe_key", "").strip()
        discovered = 1 if request.form.get("discovered") == "1" else 0
        level_text = request.form.get("recipe_level", "1").strip()
        if not level_text.isdecimal() or not 1 <= int(level_text) <= 70:
            flash("El nivel de la receta debe ser un número entre 1 y 70.", "error")
            return redirect(url_for("recipes"))
        recipe_level = int(level_text)
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            exists = connection.execute(
                "SELECT 1 FROM recipe_catalog WHERE recipe_key = ?",
                (recipe_key,),
            ).fetchone()
            if exists is None:
                flash("No se encontró esa receta en el catálogo.", "error")
                return redirect(url_for("recipes"))
            connection.execute(
                """
                INSERT INTO recipe_progress (recipe_key, discovered, level)
                VALUES (?, ?, ?)
                ON CONFLICT(recipe_key) DO UPDATE SET
                    discovered = excluded.discovered,
                    level = excluded.level
                """,
                (recipe_key, discovered, recipe_level),
            )
        flash("Se guardó el estado de la receta.", "success")
        return redirect(url_for("recipes"))

    @app.post("/ingredients")
    def update_ingredient_stock():
        updates = []
        for slug, name in INGREDIENTS.items():
            raw_quantity = request.form.get(f"stock_{slug}", "").strip()
            if not raw_quantity:
                quantity = None
            elif raw_quantity.isdecimal():
                quantity = int(raw_quantity)
                if quantity > 2147483647:
                    flash(
                        f"La cantidad de {name} es demasiado grande.",
                        "error",
                    )
                    return redirect(url_for("recipes"))
            else:
                flash(
                    f"Escribe una cantidad entera de {name}, o deja el campo vacío.",
                    "error",
                )
                return redirect(url_for("recipes"))
            updates.append((slug, name, quantity))

        with get_connection(app.config["DATABASE_PATH"]) as connection:
            connection.executemany(
                """
                INSERT INTO ingredient_inventory (slug, name, quantity)
                VALUES (?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    name = excluded.name,
                    quantity = excluded.quantity
                """,
                updates,
            )
        flash(
            "Se guardó tu inventario de ingredientes. Un campo vacío significa "
            "que todavía no conoces la cantidad.",
            "success",
        )
        return redirect(url_for("recipes"))

    @app.post("/sync-recipes")
    def sync_recipes():
        try:
            recipe_entries = fetch_recipe_catalog_from_pokexperto()
        except RecipeCatalogSyncError as error:
            app.logger.warning("Pokéxperto recipe sync failed: %s", error)
            flash(str(error), "error")
            return redirect(url_for("recipes"))

        updated_at = datetime.now(timezone.utc).isoformat()
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            for entry in recipe_entries:
                connection.execute(
                    """
                    INSERT INTO recipe_catalog (
                        recipe_key, name, category, pot_size, base_power,
                        ingredients, source_url, image_url, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(recipe_key) DO UPDATE SET
                        name = excluded.name,
                        category = excluded.category,
                        pot_size = excluded.pot_size,
                        base_power = excluded.base_power,
                        ingredients = excluded.ingredients,
                        source_url = excluded.source_url,
                        image_url = excluded.image_url,
                        updated_at = excluded.updated_at
                    """,
                    (
                        entry["recipe_key"],
                        entry["name"],
                        entry["category"],
                        entry["pot_size"],
                        entry["base_power"],
                        json.dumps(entry["ingredients"], ensure_ascii=False),
                        entry["source_url"],
                        entry.get("recipe_image_url", ""),
                        updated_at,
                    ),
                )
        downloaded_images, image_failures = download_catalog_images(
            recipe_entries, include_ribbons=False
        )
        for error in image_failures[:3]:
            app.logger.warning("Pokéxperto recipe image download failed: %s", error)
        message = (
            f"Catálogo de recetas actualizado: {len(recipe_entries)} recetas. "
            f"Se guardaron {downloaded_images} imágenes nuevas. "
            "Tu progreso y las cantidades de ingredientes se conservaron."
        )
        if image_failures:
            message += f" No se pudieron descargar {len(image_failures)} imágenes."
        flash(message, "success" if not image_failures else "error")
        return redirect(url_for("recipes"))

    @app.post("/api/pokemon/parse-screenshot-text")
    def parse_pokemon_screenshot_text():
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify(error="No se recibió el texto de las capturas."), 400
        recognized_lines = payload.get("recognized_text")
        if (
            not isinstance(recognized_lines, list)
            or not recognized_lines
            or len(recognized_lines) > 400
            or any(not isinstance(line, str) or len(line) > 300 for line in recognized_lines)
        ):
            return jsonify(error="El texto reconocido no tiene un formato válido."), 400
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            catalog_entries = connection.execute(
                """
                SELECT id, pokedex, pokemon, variant, main_skill
                FROM pokemon_catalog
                ORDER BY pokedex, pokemon COLLATE NOCASE, variant COLLATE NOCASE
                """
            ).fetchall()
        fields = parse_screenshot_text(
            recognized_lines, catalog_entries, INGREDIENTS.values()
        )
        return jsonify(fields=fields)

    @app.get("/pokemon/new")
    def new_pokemon():
        entry = {field: "" for field in POKEMON_FIELDS}
        entry.update(
            {
                "is_shiny": 0,
                "energy": "100",
                "obtained_as": "captured",
                "evolution_count": "0",
            }
        )
        return render_template(
            "form.html",
            entry=prepare_form_entry(entry),
            catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
            is_new=True,
            selected_catalog_id="",
            selected_catalog_label="",
        )

    @app.post("/pokemon")
    def create_pokemon():
        try:
            data = form_data(request.form)
        except ValueError as error:
            flash(str(error), "error")
            return render_template(
                "form.html",
                entry=submitted_form_entry(request.form),
                catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
                is_new=True,
                selected_catalog_id=request.form.get("catalog_entry_id", ""),
                selected_catalog_label=catalog_entry_label(
                    get_catalog_entry(
                        app.config["DATABASE_PATH"],
                        request.form.get("catalog_entry_id", ""),
                    )
                ),
            ), 400
        catalog_entry = get_catalog_entry(
            app.config["DATABASE_PATH"], request.form.get("catalog_entry_id", "")
        )
        if catalog_entry is None:
            flash("Elige un Pokémon de la lista del catálogo.", "error")
            return render_template(
                "form.html",
                entry=prepare_form_entry(data),
                catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
                is_new=True,
                selected_catalog_id="",
                selected_catalog_label="",
            ), 400
        apply_catalog_defaults(data, catalog_entry)
        insert_pokemon(app.config["DATABASE_PATH"], data)
        flash("Pokémon añadido al inventario.", "success")
        return redirect(url_for("index"))

    @app.get("/pokemon/<int:pokemon_id>/edit")
    def edit_pokemon(pokemon_id):
        entry = get_pokemon(app.config["DATABASE_PATH"], pokemon_id)
        if entry is None:
            return "Pokémon no encontrado.", 404
        selected_catalog_id = find_catalog_entry_id(
            app.config["DATABASE_PATH"], entry["pokemon"], entry["variant"]
        )
        selected_catalog = get_catalog_entry(
            app.config["DATABASE_PATH"], selected_catalog_id
        )
        return render_template(
            "form.html",
            entry=prepare_form_entry(entry),
            catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
            is_new=False,
            selected_catalog_id=selected_catalog_id,
            selected_catalog_label=catalog_entry_label(selected_catalog),
        )

    @app.post("/pokemon/<int:pokemon_id>")
    def update_pokemon(pokemon_id):
        try:
            data = form_data(request.form)
        except ValueError as error:
            flash(str(error), "error")
            return render_template(
                "form.html",
                entry=submitted_form_entry(request.form),
                catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
                is_new=False,
                pokemon_id=pokemon_id,
                selected_catalog_id=request.form.get("catalog_entry_id", ""),
                selected_catalog_label=catalog_entry_label(
                    get_catalog_entry(
                        app.config["DATABASE_PATH"],
                        request.form.get("catalog_entry_id", ""),
                    )
                ),
            ), 400
        catalog_entry = get_catalog_entry(
            app.config["DATABASE_PATH"], request.form.get("catalog_entry_id", "")
        )
        if catalog_entry is None:
            flash("Elige un Pokémon de la lista del catálogo.", "error")
            return render_template(
                "form.html",
                entry=prepare_form_entry(data),
                catalog_entries=get_catalog_entries(app.config["DATABASE_PATH"]),
                is_new=False,
                pokemon_id=pokemon_id,
                selected_catalog_id="",
                selected_catalog_label="",
            ), 400
        apply_catalog_defaults(data, catalog_entry)
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            cursor = connection.execute(
                f"UPDATE inventory SET {', '.join(field + ' = ?' for field in POKEMON_FIELDS)} "
                "WHERE id = ?",
                [data[field] for field in POKEMON_FIELDS] + [pokemon_id],
            )
            if cursor.rowcount == 0:
                return "Pokémon no encontrado.", 404
        flash("Cambios guardados.", "success")
        return redirect(url_for("index"))

    @app.post("/pokemon/<int:pokemon_id>/keep-preference")
    def toggle_keep_preference(pokemon_id):
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            cursor = connection.execute(
                """
                UPDATE inventory
                SET keep_preference = CASE WHEN keep_preference = 1 THEN 0 ELSE 1 END
                WHERE id = ?
                """,
                (pokemon_id,),
            )
            if cursor.rowcount == 0:
                return "Pokémon no encontrado.", 404
        flash("Preferencia de conservación actualizada.", "success")
        return redirect(url_for("index"))

    @app.get("/pokemon/<int:pokemon_id>/evolve")
    def evolve_pokemon_page(pokemon_id):
        entry = get_pokemon(app.config["DATABASE_PATH"], pokemon_id)
        if entry is None:
            return "Pokémon no encontrado.", 404
        catalog_id = find_catalog_entry_id(
            app.config["DATABASE_PATH"], entry["pokemon"], entry["variant"]
        )
        catalog_entry = get_catalog_entry(app.config["DATABASE_PATH"], catalog_id)
        if catalog_entry is None:
            flash(
                "Primero actualiza el catálogo para encontrar la evolución de este Pokémon.",
                "error",
            )
            return redirect(url_for("index"))

        catalog_entry = enrich_catalog_entry(
            app.config["DATABASE_PATH"], catalog_entry, app.logger
        )
        allowed_pokedex = {str(number) for number in catalog_entry["evolves_to"]}
        targets = [
            dict(candidate)
            for candidate in get_catalog_entries(app.config["DATABASE_PATH"])
            if not candidate["variant"]
            and re.sub(r"\D", "", candidate["pokedex"]) in allowed_pokedex
        ]
        if catalog_entry.get("enrichment_warning"):
            flash(catalog_entry["enrichment_warning"], "error")
        return render_template(
            "evolve.html",
            entry=entry,
            targets=targets,
            has_evolution_data=bool(catalog_entry["evolution_options_checked"]),
            evolutions_remaining=catalog_entry["evolutions_remaining"],
        )

    @app.post("/pokemon/<int:pokemon_id>/evolve")
    def evolve_pokemon(pokemon_id):
        entry = get_pokemon(app.config["DATABASE_PATH"], pokemon_id)
        if entry is None:
            return "Pokémon no encontrado.", 404
        catalog_id = find_catalog_entry_id(
            app.config["DATABASE_PATH"], entry["pokemon"], entry["variant"]
        )
        catalog_entry = get_catalog_entry(app.config["DATABASE_PATH"], catalog_id)
        if catalog_entry is None:
            flash("No se encontró la ficha actual en el catálogo.", "error")
            return redirect(url_for("index"))

        catalog_entry = enrich_catalog_entry(
            app.config["DATABASE_PATH"], catalog_entry, app.logger
        )
        target = get_catalog_entry(
            app.config["DATABASE_PATH"], request.form.get("target_catalog_id", "")
        )
        allowed_pokedex = {
            str(number) for number in catalog_entry.get("evolves_to", [])
        }
        target_pokedex = (
            re.sub(r"\D", "", target["pokedex"]) if target is not None else ""
        )
        if (
            target is None
            or target["variant"]
            or target_pokedex not in allowed_pokedex
        ):
            flash("Elige una evolución válida para este Pokémon.", "error")
            return redirect(url_for("evolve_pokemon_page", pokemon_id=pokemon_id))

        target = enrich_catalog_entry(
            app.config["DATABASE_PATH"], target, app.logger
        )
        data = {field: entry[field] for field in POKEMON_FIELDS}
        data.update(
            {
                "pokedex": target["pokedex"],
                "pokemon": target["pokemon"],
                "variant": target["variant"],
                "pokemon_type": target["pokemon_type"],
                "sleep_type": target["sleep_type"],
                "specialty": target["specialty"],
                "berry": target["berry"],
                "frequency": target["base_frequency"],
                "evolutions_remaining": target["evolutions_remaining"],
                "main_skill_description": "",
            }
        )
        data["main_skill"] = target["main_skill"]
        try:
            data["main_skill_level"] = str(int(data["main_skill_level"]) + 1)
            skill_level_updated = True
        except (TypeError, ValueError):
            skill_level_updated = False
        try:
            data["evolution_count"] = str(
                min(2, int(data["evolution_count"] or 0) + 1)
            )
        except (TypeError, ValueError):
            data["evolution_count"] = "1"
        data["obtained_as"] = "evolved"
        data["current_frequency"] = ""

        with get_connection(app.config["DATABASE_PATH"]) as connection:
            connection.execute(
                f"UPDATE inventory SET {', '.join(field + ' = ?' for field in POKEMON_FIELDS)} "
                "WHERE id = ?",
                [data[field] for field in POKEMON_FIELDS] + [pokemon_id],
            )
        message = (
            f"{entry['pokemon']} evolucionó a {target['pokemon']}. "
            "Se conservó el mismo registro y sus ingredientes."
        )
        if not skill_level_updated:
            message += (
                " No se pudo subir el nivel de habilidad porque aún no estaba "
                "registrado; puedes anotarlo al editar."
            )
        flash(message, "success")
        return redirect(url_for("index"))

    @app.post("/pokemon/<int:pokemon_id>/delete")
    def delete_pokemon(pokemon_id):
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            connection.execute("DELETE FROM inventory WHERE id = ?", (pokemon_id,))
        flash("Pokémon eliminado del inventario.", "success")
        return redirect(url_for("index"))

    @app.post("/import")
    def import_data():
        uploaded_file = request.files.get("workbook")
        if not uploaded_file or not uploaded_file.filename:
            flash("Selecciona el archivo XLSX que quieres importar.", "error")
            return redirect(url_for("index"))
        try:
            catalog_count, inventory_count = import_workbook(
                app.config["DATABASE_PATH"], uploaded_file, uploaded_file.filename
            )
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("index"))
        flash(
            f"Importación completada: {catalog_count} datos base y "
            f"{inventory_count} filas de inventario.",
            "success",
        )
        return redirect(url_for("index"))

    @app.get("/backup")
    def export_backup():
        backup_path = temporary_database_path()
        try:
            with closing(sqlite3.connect(app.config["DATABASE_PATH"])) as source:
                with closing(sqlite3.connect(backup_path)) as destination:
                    source.backup(destination)
        except sqlite3.Error:
            backup_path.unlink(missing_ok=True)
            app.logger.exception("Could not create inventory database backup")
            flash("No se pudo crear la copia de seguridad.", "error")
            return redirect(url_for("index"))

        response = send_file(
            backup_path,
            mimetype="application/vnd.sqlite3",
            as_attachment=True,
            download_name="pokemon-sleep-backup.sqlite3",
        )

        def remove_temporary_backup():
            try:
                backup_path.unlink()
            except FileNotFoundError:
                pass

        response.call_on_close(remove_temporary_backup)
        return response

    @app.post("/backup/restore")
    def restore_backup():
        uploaded_file = request.files.get("backup")
        if not uploaded_file or not uploaded_file.filename:
            flash("Selecciona una copia de seguridad SQLite.", "error")
            return redirect(url_for("index"))
        if Path(uploaded_file.filename).suffix.lower() not in {".sqlite3", ".db"}:
            flash("La copia debe tener extensión .sqlite3 o .db.", "error")
            return redirect(url_for("index"))

        backup_path = temporary_database_path()
        staged_path = temporary_database_path()
        try:
            uploaded_file.save(backup_path)
            validate_database_backup(backup_path)
            with closing(sqlite3.connect(backup_path)) as source:
                with closing(sqlite3.connect(staged_path)) as staged:
                    source.backup(staged)
            initialize_database(staged_path)
            validate_database_backup(staged_path)
            with closing(sqlite3.connect(staged_path)) as source:
                with closing(
                    sqlite3.connect(app.config["DATABASE_PATH"])
                ) as destination:
                    source.backup(destination)
        except (ValueError, sqlite3.Error, OSError) as error:
            app.logger.warning("Could not restore inventory backup: %s", error)
            flash(f"No se pudo restaurar la copia: {error}", "error")
            return redirect(url_for("index"))
        finally:
            for path in (backup_path, staged_path):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass

        flash(
            "Copia restaurada. El inventario y los datos guardados se "
            "reemplazaron por los de la copia.",
            "success",
        )
        return redirect(url_for("index"))

    @app.post("/sync-events")
    def sync_event_calendar():
        error = refresh_event_calendar(force=True)
        if error:
            flash(error, "error")
            return redirect(url_for("snorlax_team"))
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            event_count = connection.execute(
                "SELECT COUNT(*) FROM event_calendar"
            ).fetchone()[0]
        flash(
            f"Calendario actualizado desde Pokéxperto: {event_count} eventos "
            "guardados para consultar sin conexión.",
            "success",
        )
        return redirect(url_for("snorlax_team"))

    @app.post("/sync-catalog")
    def sync_catalog():
        try:
            entries, failures = fetch_catalog_from_pokexperto()
        except CatalogSyncError as error:
            app.logger.warning("Pokéxperto catalog sync failed: %s", error)
            flash(str(error), "error")
            return redirect(url_for("index"))

        updated_at = datetime.now(timezone.utc).isoformat()
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            for entry in entries:
                connection.execute(
                    """
                    INSERT INTO pokemon_catalog (
                        pokedex, pokemon, variant, pokemon_type, sleep_type,
                        specialty, base_frequency, berry, possible_ingredients,
                        source_url, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pokemon, variant) DO UPDATE SET
                        pokedex = excluded.pokedex,
                        pokemon_type = excluded.pokemon_type,
                        sleep_type = excluded.sleep_type,
                        specialty = excluded.specialty,
                        base_frequency = excluded.base_frequency,
                        berry = excluded.berry,
                        possible_ingredients = excluded.possible_ingredients,
                        source_url = excluded.source_url,
                        updated_at = excluded.updated_at
                    """,
                    (
                        entry["pokedex"],
                        entry["pokemon"],
                        entry["variant"],
                        entry["pokemon_type"],
                        entry["sleep_type"],
                        entry["specialty"],
                        entry["base_frequency"],
                        entry["berry"],
                        json.dumps(entry["possible_ingredients"], ensure_ascii=False),
                        entry["source_url"],
                        updated_at,
                    ),
                )
            reconcile_catalog_variants(connection, entries)
        downloaded_images, image_failures = download_catalog_images(entries)
        for error in image_failures[:3]:
            app.logger.warning("Pokéxperto image download failed: %s", error)
        message = f"Catálogo actualizado: {len(entries)} Pokémon y variantes."
        message += f" Se guardaron {downloaded_images} imágenes nuevas."
        if failures:
            message += f" No se pudieron consultar {len(failures)} páginas."
        if image_failures:
            message += f" No se pudieron descargar {len(image_failures)} imágenes."
        flash(
            message,
            "success" if not failures and not image_failures else "error",
        )
        return redirect(url_for("index"))

    @app.get("/api/catalog-entry/<int:entry_id>")
    def catalog_entry_details(entry_id):
        catalog_entry = get_catalog_entry(
            app.config["DATABASE_PATH"], entry_id
        )
        if catalog_entry is None:
            return jsonify({"error": "No se encontró esa ficha del catálogo."}), 404
        result = enrich_catalog_entry(
            app.config["DATABASE_PATH"], catalog_entry, app.logger
        )
        if request.args.get("shiny") == "1":
            if not result.get("shiny_image_checked"):
                try:
                    metadata = fetch_individual_metadata(result)
                except requests.RequestException as error:
                    app.logger.warning(
                        "Could not load shiny image for Pokéxperto entry %s: %s",
                        result["id"],
                        error,
                    )
                    result["shiny_image_error"] = (
                        "No se pudo consultar la imagen shiny. "
                        "Comprueba la conexión e inténtalo de nuevo."
                    )
                else:
                    result["shiny_image_url"] = metadata.get(
                        "shiny_image_url", ""
                    )
                    result["shiny_image_checked"] = 1
                    with get_connection(app.config["DATABASE_PATH"]) as connection:
                        connection.execute(
                            """
                            UPDATE pokemon_catalog
                            SET shiny_image_url = ?, shiny_image_checked = 1
                            WHERE id = ?
                            """,
                            (result["shiny_image_url"], result["id"]),
                        )
            if result.get("shiny_image_url"):
                _, failures = download_catalog_images(
                    [result], include_ribbons=False
                )
                if failures:
                    app.logger.warning(
                        "Could not cache shiny image for Pokéxperto entry %s: %s",
                        result["id"],
                        "; ".join(failures),
                    )
                    result["shiny_image_error"] = (
                        "No se pudo guardar la imagen shiny localmente. "
                        "Comprueba la conexión e inténtalo de nuevo."
                    )
            elif result.get("shiny_image_checked"):
                result["shiny_image_error"] = (
                    "Pokéxperto no ofrece una imagen shiny para esta variante."
                )
        if result.get("pokemon_image"):
            result["pokemon_image_url"] = url_for(
                "static", filename=result["pokemon_image"]
            )
        else:
            result["pokemon_image_url"] = ""
        shiny_image = pokemon_image_path(result, shiny=True)
        result["shiny_image_url"] = (
            url_for("static", filename=shiny_image) if shiny_image else ""
        )
        result["ingredient_image_urls"] = {
            name: url_for("static", filename=path) if path else ""
            for name, path in result["ingredient_image_paths"].items()
        }
        return jsonify(result)

    @app.get("/api/catalog")
    def catalog_entry():
        name = request.args.get("pokemon", "").strip()
        with get_connection(app.config["DATABASE_PATH"]) as connection:
            row = connection.execute(
                "SELECT * FROM catalog WHERE pokemon = ? COLLATE NOCASE", (name,)
            ).fetchone()
        return jsonify(dict(row) if row else {})

    return app


def get_catalog_entries(database_path):
    with get_connection(database_path) as connection:
        return connection.execute(
            """
            SELECT * FROM pokemon_catalog
            ORDER BY
                CASE WHEN pokedex GLOB '[0-9]*' THEN 0 ELSE 1 END,
                CAST(pokedex AS INTEGER),
                pokemon COLLATE NOCASE,
                variant COLLATE NOCASE
            """
        ).fetchall()


def catalog_entry_label(entry):
    if entry is None:
        return ""
    label = entry["pokemon"]
    if entry["variant"]:
        label += f" — {entry['variant']}"
    pokedex = re.sub(r"\D", "", entry["pokedex"] or "")
    if pokedex:
        label += f" · N.º {int(pokedex):04d}"
    return label


def reconcile_catalog_variants(connection, canonical_entries):
    canonical_entries = [dict(entry) for entry in canonical_entries]
    stale_entries = connection.execute(
        "SELECT id, pokedex, pokemon, variant, main_skill, gender_ratio, "
        "has_prevolution, details_checked, shiny_image_url, shiny_image_checked "
        "FROM pokemon_catalog"
    ).fetchall()
    for stale in stale_entries:
        canonical = find_catalog_match(
            stale["pokedex"],
            stale["pokemon"],
            stale["variant"],
            canonical_entries,
        )
        if canonical is None:
            continue
        target = connection.execute(
            """
            SELECT id FROM pokemon_catalog
            WHERE pokemon = ? COLLATE NOCASE AND variant = ? COLLATE NOCASE
            """,
            (canonical["pokemon"], canonical["variant"]),
        ).fetchone()
        if target is None or target["id"] == stale["id"]:
            continue

        connection.execute(
            """
            UPDATE pokemon_catalog
            SET main_skill = CASE WHEN main_skill = '' THEN ? ELSE main_skill END,
                gender_ratio = CASE WHEN gender_ratio = '' THEN ? ELSE gender_ratio END,
                has_prevolution = CASE WHEN has_prevolution = -1 THEN ?
                    ELSE has_prevolution END,
                details_checked = MAX(details_checked, ?),
                shiny_image_url = CASE WHEN shiny_image_url = '' THEN ?
                    ELSE shiny_image_url END,
                shiny_image_checked = MAX(shiny_image_checked, ?)
            WHERE id = ?
            """,
            (
                stale["main_skill"],
                stale["gender_ratio"],
                stale["has_prevolution"],
                stale["details_checked"],
                stale["shiny_image_url"],
                stale["shiny_image_checked"],
                target["id"],
            ),
        )
        connection.execute("DELETE FROM pokemon_catalog WHERE id = ?", (stale["id"],))

    inventory_entries = connection.execute(
        "SELECT id, pokedex, pokemon, variant FROM inventory"
    ).fetchall()
    for inventory_entry in inventory_entries:
        canonical = find_catalog_match(
            inventory_entry["pokedex"],
            inventory_entry["pokemon"],
            inventory_entry["variant"],
            canonical_entries,
        )
        if canonical is None:
            continue
        if (
            inventory_entry["pokemon"] != canonical["pokemon"]
            or inventory_entry["variant"] != canonical["variant"]
        ):
            connection.execute(
                "UPDATE inventory SET pokemon = ?, variant = ? WHERE id = ?",
                (
                    canonical["pokemon"],
                    canonical["variant"],
                    inventory_entry["id"],
                ),
            )


def get_catalog_entry(database_path, entry_id):
    try:
        entry_id = int(entry_id)
    except (TypeError, ValueError):
        return None
    with get_connection(database_path) as connection:
        return connection.execute(
            "SELECT * FROM pokemon_catalog WHERE id = ?", (entry_id,)
        ).fetchone()


def enrich_catalog_entry(database_path, catalog_entry, logger=None):
    result = dict(catalog_entry)
    if (
        not result["details_checked"]
        or result["evolutions_remaining"] == ""
        or not result["evolution_options_checked"]
        or result.get("has_prevolution", -1) == -1
    ):
        try:
            metadata = fetch_individual_metadata(result)
        except requests.RequestException as error:
            if logger:
                logger.warning(
                    "Could not enrich Pokéxperto entry %s: %s",
                    result["id"],
                    error,
                )
            result["enrichment_warning"] = (
                "No se pudo consultar la ficha individual. "
                "Puedes seguir y completar los datos más tarde."
            )
        else:
            result["main_skill"] = metadata["main_skill"] or result["main_skill"]
            result["gender_ratio"] = metadata["gender_ratio"] or result["gender_ratio"]
            result["has_prevolution"] = (
                -1
                if metadata.get("has_prevolution") is None
                else int(metadata["has_prevolution"])
            )
            result["shiny_image_url"] = metadata.get("shiny_image_url", "")
            result["shiny_image_checked"] = 1
            result["evolutions_remaining"] = (
                ""
                if metadata["evolutions_remaining"] is None
                else str(metadata["evolutions_remaining"])
            )
            result["evolves_to"] = json.dumps(
                metadata.get("evolves_to", []), ensure_ascii=False
            )
            result["evolution_options_checked"] = 1
            with get_connection(database_path) as connection:
                connection.execute(
                    """
                    UPDATE pokemon_catalog
                    SET main_skill = ?, gender_ratio = ?,
                        has_prevolution = ?, evolutions_remaining = ?, evolves_to = ?,
                        evolution_options_checked = 1, details_checked = 1,
                        shiny_image_url = ?, shiny_image_checked = 1
                    WHERE id = ?
                    """,
                    (
                        result["main_skill"],
                        result["gender_ratio"],
                        result["has_prevolution"],
                        result["evolutions_remaining"],
                        result["evolves_to"],
                        result["shiny_image_url"],
                        result["id"],
                    ),
                )
                if result["gender_ratio"]:
                    connection.execute(
                        """
                        UPDATE pokemon_catalog SET gender_ratio = ?
                        WHERE pokemon = ? COLLATE NOCASE
                        """,
                        (result["gender_ratio"], result["pokemon"]),
                    )

    result["possible_ingredients"] = json.loads(
        result["possible_ingredients"]
    )
    result["evolves_to"] = json.loads(result["evolves_to"] or "[]")
    result["pokemon_image"] = pokemon_image_path(result)
    result["ingredient_image_paths"] = {
        name: ingredient_image_path(name)
        for name in result["possible_ingredients"]
    }
    return result


def find_catalog_entry_id(database_path, pokemon, variant):
    with get_connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT id FROM pokemon_catalog
            WHERE pokemon = ? COLLATE NOCASE AND variant = ? COLLATE NOCASE
            """,
            (pokemon, variant),
        ).fetchone()
    return row["id"] if row else ""


def apply_catalog_defaults(data, catalog_entry):
    data["pokemon"] = catalog_entry["pokemon"]
    data["variant"] = catalog_entry["variant"]
    if (
        catalog_entry["main_skill"]
        and catalog_entry["main_skill"] != data["main_skill"]
    ):
        data["main_skill_description"] = ""
    fields = {
        "pokedex": "pokedex",
        "pokemon_type": "pokemon_type",
        "sleep_type": "sleep_type",
        "specialty": "specialty",
        "berry": "berry",
        "frequency": "base_frequency",
        "main_skill": "main_skill",
        "evolutions_remaining": "evolutions_remaining",
    }
    for field, catalog_field in fields.items():
        if catalog_entry[catalog_field]:
            data[field] = catalog_entry[catalog_field]
    if not data["ingredient_1"]:
        possible_ingredients = json.loads(catalog_entry["possible_ingredients"])
        if possible_ingredients:
            data["ingredient_1"] = possible_ingredients[0]


def form_data(form):
    data = {field: form.get(field, "").strip() for field in POKEMON_FIELDS}
    data["is_shiny"] = 1 if form.get("is_shiny") else 0
    data["is_favorite"] = 1 if form.get("is_favorite") else 0
    data["nature_neutralized"] = 1 if form.get("nature_neutralized") else 0
    for field, label, maximum in (
        ("pokemon_power", "El poder de ayuda", 1_000_000),
        ("carry_limit", "La capacidad de carga", 200),
        ("berry_quantity", "La cantidad de bayas", 999),
        ("ingredient_quantity_1", "La cantidad del ingrediente 1", 999),
        ("ingredient_quantity_2", "La cantidad del ingrediente 2", 999),
        ("ingredient_quantity_3", "La cantidad del ingrediente 3", 999),
        ("candy_count", "Los caramelos", 1_000_000),
        ("experience_to_next", "La EXP pendiente", 1_000_000),
        ("shared_sleep_minutes", "El sueño compartido", 1_000_000),
    ):
        if not data[field]:
            continue
        try:
            numeric_value = Decimal(data[field])
            if not numeric_value.is_finite() or numeric_value != numeric_value.to_integral_value():
                raise ValueError
            value = int(numeric_value)
        except (InvalidOperation, ValueError) as error:
            raise ValueError(f"{label} debe ser un número entero.") from error
        if not 0 <= value <= maximum:
            raise ValueError(f"{label} debe estar entre 0 y {maximum}.")
        data[field] = str(value)
    if data["encounter_date"]:
        try:
            data["encounter_date"] = date.fromisoformat(data["encounter_date"]).isoformat()
        except ValueError as error:
            raise ValueError("La fecha de encuentro no es válida.") from error
    data["encounter_location"] = data["encounter_location"][:100]
    if len(data["main_skill_description"]) > 1000:
        raise ValueError("La descripción de la habilidad principal es demasiado larga.")
    duration_fields = (
        "current_frequency_hours",
        "current_frequency_minutes",
        "current_frequency_seconds",
    )
    if any(field in form for field in duration_fields):
        parts = [form.get(field, "").strip() for field in duration_fields]
        if not any(parts):
            data["current_frequency"] = ""
        else:
            try:
                hours, minutes, seconds = [
                    int(value or 0) for value in parts
                ]
            except ValueError as error:
                raise ValueError("La frecuencia debe contener solo números.") from error
            if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
                raise ValueError(
                    "Usa horas no negativas y minutos/segundos entre 0 y 59."
                )
            total_seconds = hours * 3600 + minutes * 60 + seconds
            data["current_frequency"] = str(total_seconds) if total_seconds else ""
    elif data["current_frequency"]:
        try:
            seconds = int(data["current_frequency"])
        except ValueError as error:
            raise ValueError("La frecuencia actual debe expresarse en segundos.") from error
        if seconds < 0:
            raise ValueError("La frecuencia actual no puede ser negativa.")
        data["current_frequency"] = str(seconds) if seconds else ""

    data["energy"] = data["energy"] or "100"
    try:
        energy = int(data["energy"])
    except ValueError as error:
        raise ValueError("La energía debe ser un porcentaje entre 0 y 100.") from error
    if not 0 <= energy <= 100:
        raise ValueError("La energía debe ser un porcentaje entre 0 y 100.")
    data["energy"] = str(energy)

    data["obtained_as"] = data["obtained_as"] or "captured"
    if data["obtained_as"] not in {"captured", "evolved", "unknown"}:
        raise ValueError("Elige si fue capturado en esa forma o evolucionado.")
    data["evolution_count"] = data["evolution_count"] or "0"
    try:
        evolution_count = int(data["evolution_count"])
    except ValueError as error:
        raise ValueError("Las evoluciones deben ser un número entre 0 y 2.") from error
    if not 0 <= evolution_count <= 2:
        raise ValueError("Las evoluciones deben ser un número entre 0 y 2.")
    data["evolution_count"] = str(evolution_count)
    if data["obtained_as"] == "captured" and evolution_count:
        raise ValueError(
            "Un Pokémon capturado en esta forma debe tener 0 evoluciones registradas."
        )
    if data["obtained_as"] == "evolved" and not evolution_count:
        raise ValueError(
            "Indica cuántas veces evolucionó este Pokémon, o marca que fue capturado así."
        )
    for field in SUBSKILL_FIELDS:
        data[field] = normalize_subskill(data[field])
    return data


def submitted_form_entry(form):
    entry = {
        field: form.get(field, "").strip() for field in POKEMON_FIELDS
    }
    entry["is_shiny"] = 1 if form.get("is_shiny") else 0
    entry["is_favorite"] = 1 if form.get("is_favorite") else 0
    entry["nature_neutralized"] = 1 if form.get("nature_neutralized") else 0
    entry = prepare_form_entry(entry)
    entry["current_frequency_parts"] = {
        "hours": form.get("current_frequency_hours", "").strip(),
        "minutes": form.get("current_frequency_minutes", "").strip(),
        "seconds": form.get("current_frequency_seconds", "").strip(),
    }
    return entry


def image_asset_path(folder, name, suffix=""):
    slug = image_asset_slug(name)
    if not slug:
        return ""
    stem = f"{slug}{suffix}"
    for extension in (".png", ".webp", ".jpg", ".jpeg"):
        relative_path = f"images/{folder}/{stem}{extension}"
        if (APP_DIR / "static" / relative_path).is_file():
            return relative_path
    return ""


def image_asset_slug(name):
    return re.sub(
        r"[^a-z0-9]+",
        "-",
        "".join(
            char
            for char in unicodedata.normalize("NFD", str(name or "").lower())
            if unicodedata.category(char) != "Mn"
        ),
    ).strip("-")


def _is_pokexperto_image_url(url):
    parsed = urlparse(str(url or ""))
    return (
        parsed.scheme == "https"
        and parsed.hostname in {"pokexperto.net", "www.pokexperto.net"}
        and parsed.path.startswith("/pokemonsleep/")
    )


def _image_extension(content_type, content):
    content_type = str(content_type or "").split(";", 1)[0].strip().lower()
    signatures = {
        "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": (".jpg", b"\xff\xd8\xff"),
        "image/webp": (".webp", b"RIFF"),
    }
    image = signatures.get(content_type)
    if not image or not content.startswith(image[1]):
        return ""
    if content_type == "image/webp" and content[8:12] != b"WEBP":
        return ""
    return image[0]


def download_catalog_images(
    entries, image_root=None, session=None, include_ribbons=True
):
    image_root = Path(image_root or APP_DIR / "static" / "images")
    candidates = {}
    for entry in entries:
        pokedex = re.sub(r"\D", "", str(entry.get("pokedex") or ""))
        if entry.get("pokemon_image_url") and pokedex:
            pokemon_name = f"{int(pokedex):04d}"
            if entry.get("pokemon"):
                pokemon_name += f"-{entry['pokemon']}"
            if entry.get("variant"):
                pokemon_name += f"-{entry['variant']}"
            candidates[("pokemon", image_asset_slug(pokemon_name))] = (
                entry["pokemon_image_url"]
            )
        if entry.get("shiny_image_url") and pokedex:
            shiny_name = f"{int(pokedex):04d}"
            if entry.get("pokemon"):
                shiny_name += f"-{entry['pokemon']}"
            if entry.get("variant"):
                shiny_name += f"-{entry['variant']}"
            shiny_name += "-shiny"
            candidates[("pokemon", image_asset_slug(shiny_name))] = (
                entry["shiny_image_url"]
            )
        for ingredient, url in (entry.get("ingredient_image_urls") or {}).items():
            if url:
                candidates[("ingredients", image_asset_slug(ingredient))] = url
        if entry.get("recipe_image_url"):
            recipe_name = entry.get("recipe_key") or entry.get("name")
            candidates[("recipes", image_asset_slug(recipe_name))] = (
                entry["recipe_image_url"]
            )
    if include_ribbons:
        for level in range(1, 5):
            candidates[("ribbons", f"ribbon-{level}")] = (
                "https://www.pokexperto.net/"
                f"pokemonsleep/objetos/cinta_buenas_noches0{level}.png"
            )

    owns_session = session is None
    session = session or requests.Session()
    downloaded = 0
    failures = []
    allowed_extensions = (".png", ".webp", ".jpg", ".jpeg")
    for (folder, stem), image_url in candidates.items():
        folder_path = image_root / folder
        if any((folder_path / f"{stem}{extension}").is_file()
               for extension in allowed_extensions):
            continue
        if not _is_pokexperto_image_url(image_url):
            failures.append(f"URL de imagen no permitida: {image_url}")
            continue
        try:
            response = session.get(
                image_url,
                headers={"User-Agent": "PokemonSleepInventory/1.0"},
                timeout=(5, 20),
            )
            response.raise_for_status()
            if not _is_pokexperto_image_url(response.url):
                failures.append(f"El servidor redirigió a una URL no permitida.")
                continue
            content = response.content
            if len(content) > 5 * 1024 * 1024:
                failures.append(f"La imagen supera el tamaño permitido: {image_url}")
                continue
            extension = _image_extension(
                response.headers.get("Content-Type"), content
            )
            if not extension:
                failures.append(f"La respuesta no era una imagen válida: {image_url}")
                continue
            folder_path.mkdir(parents=True, exist_ok=True)
            temporary_path = folder_path / f"{stem}{extension}.tmp"
            destination = folder_path / f"{stem}{extension}"
            try:
                temporary_path.write_bytes(content)
                temporary_path.replace(destination)
            except OSError:
                if temporary_path.is_file():
                    temporary_path.unlink()
                raise
            downloaded += 1
        except requests.RequestException as error:
            failures.append(f"{image_url}: {error}")
        except OSError as error:
            failures.append(f"No se pudo guardar {image_url}: {error}")
    if owns_session:
        session.close()
    return downloaded, failures


def pokemon_image_path(entry, shiny=None):
    pokedex = re.sub(r"\D", "", str(entry.get("pokedex") or ""))
    if not pokedex:
        return ""
    number = f"{int(pokedex):04d}"
    name = f"{number}-{entry.get('pokemon') or ''}"
    if entry.get("variant"):
        name += f"-{entry['variant']}"
    if shiny is None:
        shiny = str(entry.get("is_shiny", "")).lower() in {"1", "true", "on"}
    if shiny:
        name += "-shiny"
    return image_asset_path("pokemon", name)


def ingredient_image_path(ingredient):
    return image_asset_path("ingredients", ingredient)


def decorate_inventory_entry(entry):
    entry["pokemon_image"] = pokemon_image_path(entry)
    entry["ingredients"] = [
        {"name": name, "image": ingredient_image_path(name)}
        for name in (
            entry["ingredient_1"],
            entry["ingredient_2"],
            entry["ingredient_3"],
        )
        if name
    ]
    entry["current_frequency_display"] = format_duration(
        entry["current_frequency"]
    )
    entry["estimated_frequency_display"] = format_duration(
        entry.get("estimated_frequency", "")
    )
    entry["base_frequency_display"] = format_duration(entry["frequency"])
    entry["current_frequency_parts"] = duration_parts(entry["current_frequency"])


def prepare_form_entry(entry):
    entry = dict(entry)
    entry["pokemon_image"] = pokemon_image_path(entry)
    entry["frequency_display"] = format_duration(entry["frequency"])
    entry["current_frequency_parts"] = duration_parts(
        entry["current_frequency"]
    )
    entry["estimated_frequency"] = inventory_frequency_estimate(entry)
    entry["estimated_frequency_display"] = format_duration(
        entry["estimated_frequency"]
    )
    return entry


def insert_pokemon(database_path, data):
    columns = ", ".join(POKEMON_FIELDS)
    placeholders = ", ".join("?" for _ in POKEMON_FIELDS)
    with get_connection(database_path) as connection:
        connection.execute(
            f"INSERT INTO inventory ({columns}) VALUES ({placeholders})",
            [data[field] for field in POKEMON_FIELDS],
        )


def get_pokemon(database_path, pokemon_id):
    with get_connection(database_path) as connection:
        return connection.execute(
            "SELECT * FROM inventory WHERE id = ?", (pokemon_id,)
        ).fetchone()


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
