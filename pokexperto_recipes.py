import re
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup


RECIPES_URL = (
    "https://www.pokexperto.net/index2.php?seccion=pokemonsleep/platos"
)
REQUEST_HEADERS = {"User-Agent": "PokemonSleepInventory/1.0"}

INGREDIENTS = {
    "aceite": "Aceite Puro",
    "aguacate": "Aguacate",
    "cacao": "Cacao Relajante",
    "cafe": "Café Estimulante",
    "calabaza": "Calabaza Suculenta",
    "cola": "Cola de Slowpoke",
    "fiambre": "Fiambre Vegetariano",
    "frutos": "Frutos Secos de Picoteo",
    "hierba": "Hierba Picante",
    "huevo": "Huevo Selecto",
    "jengibre": "Jengibre",
    "leche": "Leche Mu-mu",
    "maiz": "Maíz Verdegal",
    "manzana": "Manzana Selecta",
    "miel": "Miel",
    "patata": "Patata",
    "puerro": "Puerro Grueso",
    "seta": "Seta Sabrosa",
    "soja": "Soja Verdegal",
    "tomate": "Siestomate",
}

CATEGORIES = {
    "curris": "Curris",
    "ensaladas": "Ensaladas",
    "postres": "Postres",
}


class RecipeCatalogSyncError(Exception):
    pass


def _quantity_after_link(link):
    parts = []
    sibling = link.next_sibling
    while sibling is not None and getattr(sibling, "name", None) != "a":
        parts.append(
            sibling.get_text(" ", strip=True)
            if getattr(sibling, "name", None)
            else str(sibling)
        )
        sibling = sibling.next_sibling
    match = re.search(r"x\s*(\d+)", " ".join(parts), re.I)
    return int(match.group(1)) if match else None


def parse_recipe_catalog_page(html, page_url=RECIPES_URL):
    soup = BeautifulSoup(html, "html.parser")
    recipes = {}
    found_categories = set()

    for heading in soup.find_all(["h3", "h4"]):
        heading_text = heading.get_text(" ", strip=True)
        if not heading_text.startswith("Listado de "):
            continue
        category_key = heading_text[len("Listado de ") :].split(":", 1)[0]
        category = CATEGORIES.get(category_key.lower())
        if not category:
            continue
        found_categories.add(category)
        table = heading.find_next("table")
        if table is None:
            continue

        for row in table.find_all("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) != 5:
                continue
            recipe_link = cells[1].find("a", href=True)
            if recipe_link is None:
                continue
            recipe_query = parse_qs(urlparse(recipe_link["href"]).query)
            recipe_key = recipe_query.get("plato", [""])[0]
            recipe_name = recipe_link.get_text(" ", strip=True)
            recipe_text = cells[3].get_text(" ", strip=True)
            pot_match = re.search(r"Tamaño\s+Puchero:\s*(\d+)", recipe_text, re.I)
            if not recipe_key or not recipe_name or not pot_match:
                continue

            ingredients = []
            for ingredient_link in cells[3].find_all("a", href=True):
                ingredient_query = parse_qs(
                    urlparse(ingredient_link["href"]).query
                )
                ingredient_slug = ingredient_query.get("food", [""])[0]
                amount = _quantity_after_link(ingredient_link)
                ingredient_name = INGREDIENTS.get(ingredient_slug)
                if not ingredient_name:
                    raise RecipeCatalogSyncError(
                        "Pokéxperto mostró un ingrediente nuevo o desconocido: "
                        f"{ingredient_slug or 'sin identificador'}."
                    )
                if amount is None or amount <= 0:
                    raise RecipeCatalogSyncError(
                        f"No se pudo leer la cantidad de {ingredient_name} "
                        f"en «{recipe_name}»."
                    )
                ingredients.append(
                    {
                        "slug": ingredient_slug,
                        "name": ingredient_name,
                        "quantity": amount,
                    }
                )

            if not ingredients:
                continue
            power_text = cells[4].get_text(" ", strip=True)
            power_match = re.search(r"\d+", power_text)
            if not power_match:
                raise RecipeCatalogSyncError(
                    f"No se pudo leer el poder base de «{recipe_name}»."
                )
            recipe_image = cells[0].find("img")
            image_source = (
                recipe_image.get("data-src") or recipe_image.get("src")
                if recipe_image
                else ""
            )
            recipes[recipe_key] = {
                "recipe_key": recipe_key,
                "name": recipe_name,
                "category": category,
                "pot_size": int(pot_match.group(1)),
                "base_power": int(power_match.group(0)),
                "ingredients": ingredients,
                "recipe_image_url": urljoin(page_url, image_source)
                if image_source
                else "",
                "source_url": urljoin(page_url, recipe_link["href"]),
            }

    if not recipes:
        raise RecipeCatalogSyncError(
            "No se encontraron recetas válidas en la página de Pokéxperto."
        )
    if found_categories != set(CATEGORIES.values()):
        missing = sorted(set(CATEGORIES.values()) - found_categories)
        raise RecipeCatalogSyncError(
            "El catálogo recibido está incompleto. Faltan las categorías: "
            + ", ".join(missing)
            + "."
        )
    return list(recipes.values())


def fetch_recipe_catalog_from_pokexperto(session=None):
    session = session or requests.Session()
    try:
        response = session.get(
            RECIPES_URL, headers=REQUEST_HEADERS, timeout=(5, 20)
        )
        response.raise_for_status()
    except requests.RequestException as error:
        raise RecipeCatalogSyncError(
            f"No se pudo consultar el catálogo de recetas de Pokéxperto: {error}"
        ) from error
    return parse_recipe_catalog_page(response.text, response.url or RECIPES_URL)
