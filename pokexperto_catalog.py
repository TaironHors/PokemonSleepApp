import re
import unicodedata
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


BASE_URL = "https://www.pokexperto.net/index2.php"
CATALOG_URLS = [
    f"{BASE_URL}?seccion=pokemonsleep/dormidex{suffix}"
    for suffix in ("", "2", "3", "4", "5", "6")
]
CATALOG_URLS.append(
    f"{BASE_URL}?seccion=pokemonsleep/pokemon_disfraz"
)
REQUEST_HEADERS = {"User-Agent": "PokemonSleepInventory/1.0"}


class CatalogSyncError(Exception):
    pass


def _normalize(value):
    value = unicodedata.normalize("NFD", str(value or ""))
    value = "".join(
        character
        for character in value
        if unicodedata.category(character) != "Mn"
    )
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _normalize_variant(value):
    normalized = _normalize(value)
    for prefix in ("con", "forma", "de", "var"):
        if normalized.startswith(prefix):
            return normalized[len(prefix) :]
    return normalized


def _split_parenthetical_name(value):
    match = re.fullmatch(r"\s*(.+?)\s*\(([^()]*)\)\s*", str(value or ""))
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return str(value or "").strip(), ""


def find_catalog_match(pokedex, pokemon, variant, catalog_entries):
    pokemon, embedded_variant = _split_parenthetical_name(pokemon)
    variant = str(variant or "").strip() or embedded_variant
    pokemon_key = _normalize(pokemon)
    variant_key = _normalize_variant(variant)
    pokedex_digits = re.sub(r"\D", "", str(pokedex or ""))
    pokedex_key = str(int(pokedex_digits)) if pokedex_digits else ""

    exact_matches = []
    combined_names = set()
    if variant:
        for prefix in ("", "de", "con", "forma", "var"):
            combined_names.add(_normalize(pokemon + prefix + variant))

    for entry in catalog_entries:
        entry_pokedex = re.sub(r"\D", "", str(entry["pokedex"] or ""))
        if pokedex_key and entry_pokedex and int(entry_pokedex) != int(pokedex_key):
            continue

        entry_pokemon = _normalize(entry["pokemon"])
        entry_variant = _normalize_variant(entry["variant"])
        if entry_pokemon == pokemon_key and entry_variant == variant_key:
            exact_matches.append(entry)
        elif not entry["variant"] and entry_pokemon in combined_names:
            exact_matches.append(entry)

    if (
        pokemon_key == "eevee"
        and variant_key == "halloween"
        and not exact_matches
    ):
        return next(
            (
                entry
                for entry in catalog_entries
                if _normalize(entry["pokemon"]) == "eevee"
                and _normalize_variant(entry["variant"]) == "halloween2025"
            ),
            None,
        )

    return exact_matches[0] if len(exact_matches) == 1 else None


def _cell_labels(cell):
    labels = []
    for element in cell.find_all(["img", "a"]):
        label = (
            element.get("alt")
            or element.get("title")
            or element.get_text(" ", strip=True)
        )
        if label and label not in labels:
            labels.append(label)
    if not labels:
        text = cell.get_text(" ", strip=True)
        if text:
            labels.append(text)
    return labels


def _cell_image_urls(cell, page_url):
    images = {}
    for image in cell.find_all("img"):
        label = image.get("alt") or image.get("title")
        source = image.get("data-src") or image.get("src")
        if label and source:
            images[label.strip()] = urljoin(page_url, source)
    return images


def parse_catalog_page(html, page_url):
    soup = BeautifulSoup(html, "html.parser")
    entries = {}
    for table in soup.find_all("table"):
        for row in table.find_all("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) != 9:
                continue
            if _normalize(cells[0].get_text(" ", strip=True)) in {
                "n",
                "numero",
                "no",
            }:
                continue

            number_match = re.search(
                r"\d{1,4}", cells[0].get_text(" ", strip=True)
            )
            pokemon_link = next(
                (
                    link
                    for link in cells[1].find_all("a", href=True)
                    if "pokemonsleep/" in link["href"].lower()
                ),
                None,
            )
            if not number_match or not pokemon_link:
                continue

            linked_name = pokemon_link.get_text(" ", strip=True)
            if not linked_name:
                image = pokemon_link.find("img")
                linked_name = image.get("alt", "").strip() if image else ""
            pokemon, linked_variant = _split_parenthetical_name(linked_name)
            if not pokemon:
                continue

            name_text = cells[1].get_text(" ", strip=True)
            variant = re.sub(r"\s+", " ", name_text.replace(linked_name, "", 1))
            variant = variant.strip().strip("() ").strip() or linked_variant
            frequency_match = re.search(
                r"(\d+)\s*seg", cells[6].get_text(" ", strip=True), re.I
            )
            source_url = urljoin(page_url, pokemon_link["href"])
            pokemon_image = cells[2].find("img")
            if pokemon_image is None:
                pokemon_image = pokemon_link.find("img")
            pokemon_image_source = (
                pokemon_image.get("data-src") or pokemon_image.get("src")
                if pokemon_image
                else ""
            )
            key = (_normalize(pokemon), _normalize(variant))
            entry = {
                "pokedex": str(int(number_match.group(0))),
                "pokemon": pokemon,
                "variant": variant,
                "pokemon_type": " / ".join(_cell_labels(cells[3])),
                "sleep_type": cells[4].get_text(" ", strip=True),
                "specialty": cells[5].get_text(" ", strip=True),
                "base_frequency": frequency_match.group(1)
                if frequency_match
                else "",
                "berry": " / ".join(_cell_labels(cells[7])),
                "possible_ingredients": _cell_labels(cells[8]),
                "pokemon_image_url": urljoin(page_url, pokemon_image_source)
                if pokemon_image_source
                else "",
                "ingredient_image_urls": _cell_image_urls(cells[8], page_url),
                "source_url": source_url,
            }
            existing = entries.get(key)
            if existing is None or sum(bool(value) for value in entry.values()) > sum(
                bool(value) for value in existing.values()
            ):
                entries[key] = entry

    return list(entries.values())


def parse_evolution_graph(html, current_species=None):
    soup = BeautifulSoup(html, "html.parser")
    label = soup.find(string=re.compile(r"Evolutiva", re.I))
    if label is None:
        return {}
    table = label.parent.parent.parent

    descendants = {}
    for row in table.find_all("tr"):
        if row.find("tr") is not None:
            continue
        if "»" not in row.get_text(" ", strip=True):
            continue
        species_ids = []
        for link in row.find_all("a", href=True):
            query = urlparse(link["href"]).query
            query_values = dict(
                item.split("=", 1) for item in query.split("&") if "=" in item
            )
            species_id = re.search(r"\d+", query_values.get("pk", ""))
            if not species_id or not re.match(
                r"\s*\d{1,4}\s+\S", link.get_text(" ", strip=True)
            ):
                continue
            species_id = int(species_id.group(0))
            if species_id and (not species_ids or species_ids[-1] != species_id):
                species_ids.append(species_id)
        if (
            len(species_ids) == 1
            and current_species
            and species_ids[0] != current_species
        ):
            descendants.setdefault(current_species, set()).add(species_ids[0])
        for source, target in zip(species_ids, species_ids[1:]):
            descendants.setdefault(source, set()).add(target)
    return descendants


def parse_evolutions(html, pokedex):
    pokedex_digits = re.sub(r"\D", "", str(pokedex or ""))
    if not pokedex_digits:
        return []
    current_species = int(pokedex_digits)
    descendants = parse_evolution_graph(html, current_species)
    return sorted(descendants.get(current_species, set()))


def parse_evolutions_remaining(html, pokedex):
    pokedex_digits = re.sub(r"\D", "", str(pokedex or ""))
    if not pokedex_digits:
        return None
    current_species = int(pokedex_digits)
    descendants = parse_evolution_graph(html, current_species)

    def longest_path(species_id, visited):
        if species_id in visited:
            return 0
        next_species = descendants.get(species_id, set())
        if not next_species:
            return 0
        path = visited | {species_id}
        return 1 + max(longest_path(target, path) for target in next_species)

    return longest_path(current_species, set())


def parse_has_prevolution(html, pokedex):
    pokedex_digits = re.sub(r"\D", "", str(pokedex or ""))
    if not pokedex_digits:
        return None
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(string=re.compile(r"Evolutiva", re.I)) is None:
        return None
    current_species = int(pokedex_digits)
    descendants = parse_evolution_graph(html)
    return any(
        current_species in target_species
        for target_species in descendants.values()
    )


def fetch_catalog_from_pokexperto(session=None):
    session = session or requests.Session()
    entries = {}
    failures = []
    for page_url in CATALOG_URLS:
        try:
            response = session.get(
                page_url, headers=REQUEST_HEADERS, timeout=(5, 20)
            )
            response.raise_for_status()
        except requests.RequestException as error:
            failures.append(f"{page_url}: {error}")
            continue

        page_entries = parse_catalog_page(response.text, page_url)
        for entry in page_entries:
            key = (_normalize(entry["pokemon"]), _normalize(entry["variant"]))
            current = entries.get(key)
            if current is None or sum(bool(value) for value in entry.values()) > sum(
                bool(value) for value in current.values()
            ):
                entries[key] = entry

    if not entries:
        details = "; ".join(failures) or "No se encontraron tablas válidas."
        raise CatalogSyncError(
            f"No se pudo cargar el catálogo de Pokéxperto. {details}"
        )
    return list(entries.values()), failures


def fetch_individual_metadata(entry, session=None):
    session = session or requests.Session()
    response = session.get(
        entry["source_url"], headers=REQUEST_HEADERS, timeout=(5, 20)
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    fragment = urlparse(entry["source_url"]).fragment
    if fragment:
        section = soup.find(id=fragment)
    else:
        section = next(
            (
                row
                for row in soup.find_all("tr")
                if "frecuencia base" in row.get_text(" ", strip=True).lower()
                and "habilidad principal"
                in row.get_text(" ", strip=True).lower()
            ),
            None,
        )

    shiny_image_url = parse_shiny_image_url(
        soup, entry, response.url
    )
    main_skill = ""
    if section:
        skill_link = next(
            (
                link
                for link in section.find_all("a", href=True)
                if "dormidex_habilidad&hab=" in link["href"].lower()
            ),
            None,
        )
        if skill_link:
            main_skill = skill_link.get_text(" ", strip=True)

    gender_ratio = ""
    has_prevolution = False if entry.get("variant") else None
    evolutions_remaining = 0 if entry.get("variant") else None
    evolves_to = []
    pokedex = re.sub(r"\D", "", entry["pokedex"])
    if pokedex:
        gender_url = (
            f"{BASE_URL}?seccion=nds/nationaldex/pkmn&pk={int(pokedex)}"
        )
        gender_response = session.get(
            gender_url, headers=REQUEST_HEADERS, timeout=(5, 20)
        )
        gender_response.raise_for_status()
        gender_soup = BeautifulSoup(gender_response.text, "html.parser")
        if not entry.get("variant"):
            has_prevolution = parse_has_prevolution(
                gender_response.text, pokedex
            )
            evolutions_remaining = parse_evolutions_remaining(
                gender_response.text, pokedex
            )
            evolves_to = parse_evolutions(gender_response.text, pokedex)
        gender_label = gender_soup.find(
            string=re.compile(r"^\s*Género:\s*$", re.I)
        )
        if gender_label and gender_label.parent and gender_label.parent.parent:
            cells = gender_label.parent.parent.find_all(
                ["td", "th"], recursive=False
            )
            if len(cells) > 1:
                gender_ratio = cells[1].get_text(" ", strip=True)

    return {
        "main_skill": main_skill,
        "gender_ratio": gender_ratio,
        "has_prevolution": has_prevolution,
        "evolutions_remaining": evolutions_remaining,
        "evolves_to": evolves_to,
        "shiny_image_url": shiny_image_url,
    }


def parse_shiny_image_url(soup, entry, page_url):
    shiny_images = {}
    for image in soup.find_all("img", src=True):
        source = image["src"]
        filename = urlparse(source).path.rsplit("/", 1)[-1]
        if re.search(r"_shiny\.(?:png|webp|jpe?g)$", filename, re.I):
            shiny_images[filename.lower()] = urljoin(page_url, source)

    fragment = urlparse(entry.get("source_url", "")).fragment
    if fragment:
        section = soup.find(id=fragment)
        if section:
            for image in section.find_all("img", src=True):
                filename = urlparse(image["src"]).path.rsplit("/", 1)[-1]
                normal_match = re.fullmatch(
                    r"(.+)_normal\.(png|webp|jpe?g)", filename, re.I
                )
                if normal_match:
                    shiny_filename = (
                        f"{normal_match.group(1)}_shiny."
                        f"{normal_match.group(2)}"
                    ).lower()
                    if shiny_filename in shiny_images:
                        return shiny_images[shiny_filename]
        return ""

    pokedex = re.sub(r"\D", "", str(entry.get("pokedex") or ""))
    if not pokedex:
        return ""
    expected_filename = f"pokemon_{int(pokedex)}_shiny.png".lower()
    return shiny_images.get(expected_filename, "")
