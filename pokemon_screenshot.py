import re
import unicodedata
from datetime import date

NATURES = (
    "Huraña", "Firme", "Pícara", "Audaz", "Osada", "Agitada", "Floja",
    "Plácida", "Modesta", "Afable", "Alocada", "Mansa", "Serena", "Amable",
    "Cauta", "Grosera", "Miedosa", "Activa", "Alegre", "Ingenua", "Tímida",
    "Fuerte", "Dócil", "Rara", "Seria",
)

SUBSKILLS = (
    "Activación S", "Activación M", "Bonus Ayuda", "Bonus EXP de Estudio",
    "Bonus EXP al Dormir", "Bonus Fragmentos Sueño",
    "Bonus Recupera Energía", "Busca Bayas S", "Inventario S", "Inventario M",
    "Inventario L", "Más Ingredientes S", "Más Ingredientes M",
    "Nivel Habilidad S", "Nivel Habilidad M", "Revitalizante S",
    "Revitalizante M", "Velocidad Ayuda S", "Velocidad Ayuda M",
)


def _normalize(value):
    value = unicodedata.normalize("NFD", str(value or "").replace("ñ", "n"))
    value = "".join(
        character
        for character in value
        if unicodedata.category(character) != "Mn"
    )
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _catalog_match(lines, catalog_entries):
    normalized_text = _normalize(" ".join(lines))
    matches = []
    for entry in catalog_entries:
        name = _normalize(entry["pokemon"])
        variant = _normalize(entry["variant"])
        if name and name in normalized_text:
            variant_match = bool(variant and variant in normalized_text)
            matches.append((len(name), variant_match, entry))
    if not matches:
        return None

    longest_name = max(match[0] for match in matches)
    matches = [match for match in matches if match[0] == longest_name]
    variant_matches = [match for match in matches if match[1]]
    if variant_matches:
        matches = variant_matches
    if len(matches) == 1:
        return matches[0][2]

    default_forms = [
        match[2] for match in matches if not str(match[2]["variant"] or "").strip()
    ]
    return default_forms[0] if len(default_forms) == 1 else None


def _encounter_date(text):
    match = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text)
    if match:
        year, month, day = map(int, match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""
    match = re.search(
        r"\b(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})\b",
        text,
        re.I,
    )
    if not match:
        return ""
    months = {
        "enero": 1,
        "febrero": 2,
        "marzo": 3,
        "abril": 4,
        "mayo": 5,
        "junio": 6,
        "julio": 7,
        "agosto": 8,
        "septiembre": 9,
        "setiembre": 9,
        "octubre": 10,
        "noviembre": 11,
        "diciembre": 12,
    }
    day, month_name, year = match.groups()
    month = months.get(_normalize(month_name))
    if month is None:
        return ""
    try:
        return date(int(year), month, int(day)).isoformat()
    except ValueError:
        return ""


def parse_screenshot_text(lines, catalog_entries, ingredient_names):
    lines = [str(line).strip() for line in lines if str(line).strip()]
    normalized_lines = [_normalize(line) for line in lines]
    normalized_text = _normalize(" ".join(lines))
    fields = {}
    catalog_entry = _catalog_match(lines, catalog_entries)
    if catalog_entry is not None:
        fields["catalog_entry_id"] = int(catalog_entry["id"])
        pokedex = re.sub(r"\D", "", str(catalog_entry["pokedex"] or ""))
        fields["catalog_label"] = (
            f"{catalog_entry['pokemon']}"
            f"{' — ' + catalog_entry['variant'] if catalog_entry['variant'] else ''}"
            f" · N.º {int(pokedex):04d}" if pokedex
            else f"{catalog_entry['pokemon']}"
            f"{' — ' + catalog_entry['variant'] if catalog_entry['variant'] else ''}"
        )

    for line, normalized_line in zip(lines, normalized_lines):
        skill_line = any(_normalize(skill) in normalized_line for skill in SUBSKILLS)
        if (
            skill_line
            or "ingrediente" in normalized_line
            or "habilidadprincipal" in normalized_line
        ):
            continue
        match = re.search(
            r"\b(?:nivel|level|nv\.?)\D{0,12}(\d{1,3})\b", line, re.I
        )
        if match and 1 <= int(match.group(1)) <= 100:
            fields["level"] = match.group(1)
            break

    for nature in NATURES:
        normalized_nature = _normalize(nature)
        if any(
            normalized_line == normalized_nature
            or normalized_line.endswith(normalized_nature)
            or (
                "naturaleza" in normalized_line
                and normalized_nature in normalized_line
            )
            for normalized_line in normalized_lines
        ):
            fields["nature"] = nature
            break

    if "hembra" in normalized_text or "female" in normalized_text:
        fields["gender"] = "Hembra"
    elif "macho" in normalized_text or "male" in normalized_text:
        fields["gender"] = "Macho"
    elif "singenero" in normalized_text or "genderless" in normalized_text:
        fields["gender"] = "Sin género"

    if "shiny" in normalized_text or "variocolor" in normalized_text:
        fields["is_shiny"] = True

    main_skill = str(catalog_entry["main_skill"] or "") if catalog_entry else ""
    if main_skill and _normalize(main_skill) in normalized_text:
        fields["main_skill"] = main_skill
        for line in lines:
            if _normalize(main_skill) not in _normalize(line):
                continue
            match = re.search(
                r"(?:nivel|nv\.?)\D{0,8}([1-6])\b", line, re.IGNORECASE
            )
            if match:
                fields["main_skill_level"] = match.group(1)
                break

    ingredient_names = sorted(
        set(ingredient_names), key=lambda name: len(_normalize(name)), reverse=True
    )
    found_ingredients = []
    for line, normalized_line in zip(lines, normalized_lines):
        slot_match = re.search(r"(?:ingrediente|ingredient)\s*([123])", line, re.I)
        unlock_match = re.search(r"(?:nivel|nv\.?)\s*(30|60)\b", line, re.I)
        slot = int(slot_match.group(1)) if slot_match else (
            2 if unlock_match and unlock_match.group(1) == "30"
            else 3 if unlock_match
            else None
        )
        for name in ingredient_names:
            normalized_name = _normalize(name)
            if normalized_name and normalized_name in normalized_line:
                if slot:
                    fields[f"ingredient_{slot}"] = name
                elif name not in found_ingredients:
                    found_ingredients.append(name)
                break
    for slot in (1, 2, 3):
        field = f"ingredient_{slot}"
        if field not in fields and found_ingredients:
            fields[field] = found_ingredients.pop(0)

    for line, normalized_line in zip(lines, normalized_lines):
        unlock_match = re.search(
            r"(?:nivel|nv\.?)\s*(10|25|50|70|80)\b", line, re.I
        )
        if not unlock_match:
            continue
        combined = normalized_line
        for skill in SUBSKILLS:
            normalized_skill = _normalize(skill)
            if normalized_skill in combined:
                fields[f"subskill_{unlock_match.group(1)}"] = skill
                break

    for line in lines:
        if "frecuencia" not in _normalize(line) and "frequency" not in _normalize(line):
            continue
        match = re.search(r"(\d{1,2})[:.](\d{2})[:.](\d{2})", line)
        if match:
            fields["current_frequency_hours"] = str(int(match.group(1)))
            fields["current_frequency_minutes"] = match.group(2)
            fields["current_frequency_seconds"] = match.group(3)
            break
        hours_match = re.search(
            r"(\d{1,2})\s*h(?:oras?)?(?=\s|\d|$)", line, re.I
        )
        minutes_match = re.search(
            r"(\d{1,2})\s*m(?:in(?:utos?)?)?(?=\s|\d|$)", line, re.I
        )
        seconds_match = re.search(
            r"(\d{1,2})\s*s(?:eg(?:undos?)?)?(?=\s|\d|$)", line, re.I
        )
        if hours_match or minutes_match or seconds_match:
            fields["current_frequency_hours"] = (
                str(int(hours_match.group(1))) if hours_match else "0"
            )
            fields["current_frequency_minutes"] = (
                str(int(minutes_match.group(1))) if minutes_match else "0"
            )
            fields["current_frequency_seconds"] = (
                str(int(seconds_match.group(1))) if seconds_match else "0"
            )
            break

    for line in lines:
        if "%" not in line:
            continue
        match = re.search(r"\b(100|[1-9]?\d)\s*%", line)
        if match:
            fields["energy"] = match.group(1)
            break

    for index, line in enumerate(lines):
        power_match = re.search(
            r"(?:\bP\s*\.?\s*A\s*\.?\s*|poder\s+de\s+ayuda)"
            r"\D{0,8}(\d{1,7})",
            line,
            re.I,
        )
        if power_match:
            fields["pokemon_power"] = power_match.group(1)
        carry_match = re.search(
            r"(?:puede\s+llevar|capacidad\s+de\s+carga|carry\s+capacity)"
            r"\D{0,8}(\d{1,3})",
            line,
            re.I,
        )
        if carry_match:
            fields["carry_limit"] = carry_match.group(1)
        candy_match = re.search(
            r"(?:caramelos?|candy)\D{0,30}(\d{1,7})|"
            r"(\d{1,7})\D{0,15}(?:caramelos?|candy)",
            line,
            re.I,
        )
        if candy_match:
            fields["candy_count"] = next(
                value for value in candy_match.groups() if value is not None
            )
        experience_match = re.search(
            r"\+\s*(\d{1,7})\s*(?:exp|experiencia)\b", line, re.I
        )
        if experience_match:
            fields["experience_to_next"] = experience_match.group(1)
        if "suenocompartido" in _normalize(line):
            minutes_match = re.search(
                r"(\d{1,7})\s*(?:min(?:utos?)?|m)\b", line, re.I
            )
            if minutes_match:
                fields["shared_sleep_minutes"] = minutes_match.group(1)
        if "fechadeencuentro" in _normalize(line) or "fechacaptura" in _normalize(line):
            encounter_date = _encounter_date(line)
            if not encounter_date and index + 1 < len(lines):
                encounter_date = _encounter_date(lines[index + 1])
            if encounter_date:
                fields["encounter_date"] = encounter_date
        if "lugardeencuentro" in _normalize(line) or "lugarcaptura" in _normalize(line):
            location = re.search(
                r"(?:lugar\s+de\s+encuentro|lugar|location)\s*[:\-]?\s*(.*)",
                line,
                re.I,
            )
            location_text = location.group(1).strip() if location else ""
            if not location_text and index + 1 < len(lines):
                location_text = lines[index + 1].strip()
            if location_text:
                fields["encounter_location"] = location_text[:100]

    quantity_context = ""
    next_ingredient_slot = 1
    for line in lines:
        normalized_line = _normalize(line)
        if "baya" in normalized_line or "berry" in normalized_line:
            quantity_context = "berry"
        elif "ingrediente" in normalized_line and not any(
            _normalize(skill) in normalized_line for skill in SUBSKILLS
        ):
            quantity_context = "ingredient"
        quantity_match = re.search(r"[x×]\s*(\d{1,3})|(\d{1,3})\s*[x×]", line, re.I)
        if not quantity_match:
            continue
        quantity = next(value for value in quantity_match.groups() if value)
        slot_match = re.search(r"(?:ingrediente|ingredient)\s*([123])", line, re.I)
        if "baya" in normalized_line or "berry" in normalized_line:
            fields["berry_quantity"] = quantity
        elif slot_match:
            fields[f"ingredient_quantity_{slot_match.group(1)}"] = quantity
        elif quantity_context == "ingredient" and next_ingredient_slot <= 3:
            fields[f"ingredient_quantity_{next_ingredient_slot}"] = quantity
            next_ingredient_slot += 1

    for line in lines:
        normalized_line = _normalize(line)
        if (
            "otorga" in normalized_line
            and "ingrediente" in normalized_line
            and "habilidadprincipal" not in normalized_line
        ):
            fields["main_skill_description"] = line[:1000]
            break

    return fields
