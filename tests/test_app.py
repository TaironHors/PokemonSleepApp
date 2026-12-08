import io
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import Workbook

from app import (
    calculate_level_frequency,
    create_app,
    download_catalog_images,
    evaluate_pokemon,
    form_data,
    format_duration,
    get_connection,
    import_workbook,
    inventory_frequency_estimate,
    recipe_level_multiplier,
    recommend_snorlax_recipe,
)
from pokemon_screenshot import parse_screenshot_text
from pokexperto_events import (
    EventCalendarSyncError,
    active_events_on,
    parse_event_calendar_page,
)
from pokexperto_catalog import (
    find_catalog_match,
    parse_catalog_page,
    parse_evolutions,
    parse_evolutions_remaining,
    parse_has_prevolution,
    parse_shiny_image_url,
)
from pokexperto_recipes import parse_recipe_catalog_page


class PokemonSleepAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.sqlite3"
        self.app = create_app(self.database_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        with get_connection(self.database_path) as connection:
            self.eevee_ids = []
            for variant in ("Halloween 2025", "Halloween 2026"):
                cursor = connection.execute(
                    """
                    INSERT INTO pokemon_catalog (
                        pokedex, pokemon, variant, specialty, base_frequency,
                        possible_ingredients, source_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "133",
                        "Eevee",
                        variant,
                        "Habilidades",
                        "3200",
                        '["Calabaza Suculenta", "Cacao Relajante", "Leche Mu-mu"]',
                        "https://www.pokexperto.net/",
                    ),
                )
                self.eevee_ids.append(cursor.lastrowid)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_inventory_keeps_costume_variants_as_separate_entries(self):
        for variant in ("Halloween 2025", "Halloween 2026"):
            response = self.client.post(
                "/pokemon",
                data={
                    "catalog_entry_id": str(self.eevee_ids[
                        0 if variant == "Halloween 2025" else 1
                    ]),
                    "level": "10",
                    "current_frequency": "2800",
                },
                follow_redirects=True,
            )
            self.assertEqual(response.status_code, 200)

        with get_connection(self.database_path) as connection:
            rows = connection.execute(
                "SELECT pokemon, variant FROM inventory ORDER BY variant"
            ).fetchall()
        self.assertEqual(
            [(row["pokemon"], row["variant"]) for row in rows],
            [("Eevee", "Halloween 2025"), ("Eevee", "Halloween 2026")],
        )

    def test_inventory_saves_and_clears_shiny_status(self):
        response = self.client.post(
            "/pokemon",
            data={
                "catalog_entry_id": str(self.eevee_ids[0]),
                "level": "10",
                "is_shiny": "1",
                "nature_neutralized": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            pokemon_id = connection.execute(
                "SELECT id FROM inventory"
            ).fetchone()["id"]
            shiny_status = connection.execute(
                "SELECT is_shiny FROM inventory WHERE id = ?", (pokemon_id,)
            ).fetchone()["is_shiny"]
            mint_status = connection.execute(
                "SELECT nature_neutralized FROM inventory WHERE id = ?",
                (pokemon_id,),
            ).fetchone()["nature_neutralized"]
        self.assertEqual(shiny_status, 1)
        self.assertEqual(mint_status, 1)

        response = self.client.post(
            f"/pokemon/{pokemon_id}",
            data={"catalog_entry_id": str(self.eevee_ids[0]), "level": "10"},
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            shiny_status = connection.execute(
                "SELECT is_shiny FROM inventory WHERE id = ?", (pokemon_id,)
            ).fetchone()["is_shiny"]
            mint_status = connection.execute(
                "SELECT nature_neutralized FROM inventory WHERE id = ?",
                (pokemon_id,),
            ).fetchone()["nature_neutralized"]
        self.assertEqual(shiny_status, 0)
        self.assertEqual(mint_status, 0)

    def test_inventory_is_sorted_by_pokedex_number(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                "INSERT INTO inventory (pokedex, pokemon) VALUES (?, ?)",
                ("133", "Eevee"),
            )
            connection.execute(
                "INSERT INTO inventory (pokedex, pokemon) VALUES (?, ?)",
                ("1", "Bulbasaur"),
            )
        response = self.client.get("/")
        self.assertLess(
            response.data.index(b"Bulbasaur"), response.data.index(b"Eevee")
        )

    def test_database_backup_restores_inventory_and_recipe_progress(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                "INSERT INTO inventory (pokedex, pokemon, level) "
                "VALUES ('133', 'Eevee de respaldo', '25')"
            )
            connection.execute(
                "UPDATE ingredient_inventory SET quantity = 42 "
                "WHERE slug = 'manzana'"
            )
            connection.execute(
                "INSERT INTO recipe_progress (recipe_key, discovered, level) "
                "VALUES ('Curri_Manzana_Selecta', 1, 27) "
                "ON CONFLICT(recipe_key) DO UPDATE SET "
                "discovered = excluded.discovered, level = excluded.level"
            )

        backup_response = self.client.get("/backup")
        self.assertEqual(backup_response.status_code, 200)
        self.assertEqual(
            backup_response.headers["Content-Disposition"].split(";")[0],
            "attachment",
        )
        backup_bytes = backup_response.data
        backup_response.close()

        with get_connection(self.database_path) as connection:
            connection.execute("DELETE FROM inventory")
            connection.execute(
                "UPDATE ingredient_inventory SET quantity = 0 "
                "WHERE slug = 'manzana'"
            )
            connection.execute(
                "DELETE FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            )

        response = self.client.post(
            "/backup/restore",
            data={
                "backup": (io.BytesIO(backup_bytes), "pokemon-sleep-backup.sqlite3")
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            pokemon = connection.execute(
                "SELECT level FROM inventory WHERE pokemon = 'Eevee de respaldo'"
            ).fetchone()
            ingredient_quantity = connection.execute(
                "SELECT quantity FROM ingredient_inventory WHERE slug = 'manzana'"
            ).fetchone()["quantity"]
            recipe = connection.execute(
                "SELECT discovered, level FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
        self.assertEqual(pokemon["level"], "25")
        self.assertEqual(ingredient_quantity, 42)
        self.assertEqual((recipe["discovered"], recipe["level"]), (1, 27))

    def test_invalid_database_backup_does_not_replace_inventory(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                "INSERT INTO inventory (pokedex, pokemon) VALUES ('133', 'Eevee')"
            )

        response = self.client.post(
            "/backup/restore",
            data={"backup": (io.BytesIO(b"not a database"), "invalid.sqlite3")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("No se pudo restaurar la copia".encode(), response.data)
        with get_connection(self.database_path) as connection:
            names = [
                row["pokemon"]
                for row in connection.execute("SELECT pokemon FROM inventory")
            ]
        self.assertEqual(names, ["Eevee"])

    def test_bundled_recipes_are_available_offline(self):
        with get_connection(self.database_path) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM recipe_catalog"
            ).fetchone()[0]
            categories = connection.execute(
                "SELECT category, COUNT(*) FROM recipe_catalog "
                "GROUP BY category"
            ).fetchall()
        self.assertEqual(count, 81)
        self.assertEqual(
            {row["category"]: row[1] for row in categories},
            {"Curris": 26, "Ensaladas": 27, "Postres": 28},
        )
        response = self.client.get("/recipes")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Curri de Manzana Selecta".encode(), response.data)
        self.assertIn(b"images/recipes/curri-manzana-selecta.png", response.data)

    def test_recipe_image_migration_preserves_existing_progress(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                """
                CREATE TABLE recipe_catalog (
                    recipe_key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    pot_size INTEGER NOT NULL,
                    base_power INTEGER NOT NULL,
                    ingredients TEXT NOT NULL,
                    source_url TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                """
                INSERT INTO recipe_catalog (
                    recipe_key, name, category, pot_size, base_power,
                    ingredients
                ) VALUES (
                    'Curri_Manzana_Selecta', 'Old name', 'Curris', 7, 748, '[]'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE recipe_progress (
                    recipe_key TEXT PRIMARY KEY
                        REFERENCES recipe_catalog(recipe_key),
                    discovered INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            connection.execute(
                "INSERT INTO recipe_progress (recipe_key, discovered) "
                "VALUES ('Curri_Manzana_Selecta', 1)"
            )
        connection.close()
        create_app(legacy_path)
        with get_connection(legacy_path) as connection:
            recipe = connection.execute(
                "SELECT image_url FROM recipe_catalog "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
            progress = connection.execute(
                "SELECT discovered FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
        self.assertIn("cooking_food_1001_1.png", recipe["image_url"])
        self.assertEqual(progress["discovered"], 1)

    def test_recipe_team_uses_only_unlocked_ingredient_slots(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokemon, level, specialty, frequency, ingredient_1, ingredient_2
                ) VALUES ('Togepi', '29', 'Ingredientes', '3000',
                          'Miel', 'Leche Mu-mu')
                """
            )
            connection.execute(
                """
                INSERT INTO inventory (
                    pokemon, level, specialty, frequency, ingredient_1
                ) VALUES ('Slowbro', '30', 'Bayas', '5000', 'Leche Mu-mu')
                """
            )
        response = self.client.get("/recipes/Sopa_Cremosa/team")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, "html.parser")
        cards = soup.select(".recommended-pokemon")
        togepi = next(card for card in cards if "Togepi" in card.get_text())
        slowbro = next(card for card in cards if "Slowbro" in card.get_text())
        togepi_text = " ".join(togepi.get_text(" ", strip=True).split())
        slowbro_text = " ".join(slowbro.get_text(" ", strip=True).split())
        self.assertIn("Apoyo del equipo", togepi_text)
        self.assertIn(
            "Puede aportar a la receta: Leche Mu-mu",
            slowbro_text,
        )

    def test_recipe_team_calculates_selected_meal_count_and_stock_shortage(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                "UPDATE ingredient_inventory SET quantity = 10 "
                "WHERE slug = 'manzana'"
            )
        response = self.client.get(
            "/recipes/Curri_Manzana_Selecta/team?meals=2"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("14 para 2 comidas".encode(), response.data)
        self.assertIn("faltan 4".encode(), response.data)

    def test_snorlax_recipe_uses_category_pot_recipe_level_and_event_bonuses(self):
        recipes = [
            {
                "recipe_key": "Nuts_Curry",
                "name": "Curri de prueba",
                "category": "Curris",
                "pot_size": 15,
                "base_power": 1000,
                "recipe_level": 50,
                "ingredients": [
                    {"slug": "frutos", "name": "Frutos Secos de Picoteo", "quantity": 10}
                ],
            },
            {
                "recipe_key": "Salad",
                "name": "Ensalada de prueba",
                "category": "Ensaladas",
                "pot_size": 10,
                "base_power": 5000,
                "recipe_level": 1,
                "ingredients": [
                    {"slug": "tomate", "name": "Siestomate", "quantity": 10}
                ],
            },
        ]
        plan = recommend_snorlax_recipe(
            recipes,
            [],
            {"frutos": 20},
            "Curris",
            10,
            2,
            event_pot_bonus=5,
            event_meal_bonus_pct=25,
            event_ingredient_slug="frutos",
            event_ingredient_bonus_pct=50,
        )

        self.assertEqual(str(recipe_level_multiplier(50)), "2.42")
        self.assertEqual(plan["recipe"]["recipe_key"], "Nuts_Curry")
        self.assertEqual(plan["recipe"]["event_ingredient_bonus"], 1210)
        self.assertEqual(plan["recipe"]["estimated_power_per_meal"], 4538)
        self.assertEqual(plan["recipe"]["estimated_weekly_power"], 9076)

        unsupported = recommend_snorlax_recipe(
            recipes[:1],
            [],
            {},
            "Curris",
            15,
            2,
        )
        self.assertFalse(unsupported["recipe"]["team_ingredient_coverage"])
        self.assertEqual(
            unsupported["recipe"]["missing_ingredients"][0]["name"],
            "Frutos Secos de Picoteo",
        )

    def test_event_calendar_parser_reads_names_and_inclusive_dates(self):
        events = parse_event_calendar_page(
            """
            <table>
              <tr>
                <td><a href="?seccion=pokemonsleep/evento&amp;id=g74">imagen</a></td>
                <td><a href="?seccion=pokemonsleep/evento&amp;id=g74">Comilona copiosa</a></td>
                <td>Evento Menor</td>
                <td>16-11-2026</td>
                <td>23-11-2026</td>
              </tr>
            </table>
            """
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_id"], "g74")
        self.assertEqual(events[0]["name"], "Comilona copiosa")
        self.assertEqual(events[0]["start_date"], "2026-11-16")
        self.assertEqual(events[0]["end_date"], "2026-11-23")

    def test_event_calendar_uses_inclusive_start_and_end_dates(self):
        event = {
            "start_date": "2026-11-16",
            "end_date": "2026-11-23",
        }
        self.assertEqual(
            active_events_on([event], date(2026, 11, 16)), [event]
        )
        self.assertEqual(
            active_events_on([event], date(2026, 11, 23)), [event]
        )
        self.assertEqual(active_events_on([event], date(2026, 11, 24)), [])

    @patch("app.fetch_event_calendar_from_pokexperto")
    def test_event_calendar_sync_saves_events_to_local_database(
        self, fetch_events
    ):
        fetch_events.return_value = [
            {
                "event_id": "g100",
                "name": "Evento de prueba",
                "category": "Evento Menor",
                "start_date": "2030-01-01",
                "end_date": "2030-01-08",
                "source_url": "https://www.pokexperto.net/evento",
            }
        ]
        response = self.client.post("/sync-events")
        self.assertEqual(response.status_code, 302)

        with get_connection(self.database_path) as connection:
            event = connection.execute(
                "SELECT name, start_date, end_date, source_url, updated_at "
                "FROM event_calendar WHERE event_id = 'g100'"
            ).fetchone()
        self.assertEqual(event["name"], "Evento de prueba")
        self.assertEqual(event["start_date"], "2030-01-01")
        self.assertEqual(event["end_date"], "2030-01-08")
        self.assertEqual(event["source_url"], "https://www.pokexperto.net/evento")
        self.assertTrue(event["updated_at"])

    @patch("app.fetch_event_calendar_from_pokexperto")
    def test_event_calendar_refreshes_daily_and_uses_cached_data_on_failure(
        self, fetch_events
    ):
        self.app.config["TESTING"] = False
        fetch_events.return_value = [
            {
                "event_id": "g100",
                "name": "Evento de prueba",
                "category": "Evento Menor",
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "source_url": "https://www.pokexperto.net/evento",
            }
        ]
        first_response = self.client.get("/teams/snorlax?island=playa_turquesa")
        second_response = self.client.get("/teams/snorlax?island=playa_turquesa")
        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        fetch_events.assert_called_once()
        self.assertIn(b"Evento de prueba", second_response.data)

        self.app.extensions["event_calendar_sync_attempted_at"] = None
        fetch_events.side_effect = EventCalendarSyncError("sin conexión")
        failed_refresh = self.client.get("/teams/snorlax?island=playa_turquesa")
        self.assertEqual(failed_refresh.status_code, 200)
        self.assertIn(b"sin conexi\xc3\xb3n", failed_refresh.data)
        self.assertIn(b"Evento de prueba", failed_refresh.data)

    @patch("app.datetime")
    def test_snorlax_automatically_selects_calendar_cooking_event(
        self, mocked_datetime
    ):
        mocked_datetime.now.return_value = datetime(2026, 11, 20)
        response = self.client.get("/teams/snorlax?island=playa_turquesa")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Semana de la comilona copiosa Vol. 1", response.data)
        self.assertIn(b"bountiful_2026", response.data)

    def test_recipe_progress_saves_recipe_level(self):
        response = self.client.post(
            "/recipes/progress",
            data={
                "recipe_key": "Curri_Manzana_Selecta",
                "discovered": "1",
                "recipe_level": "42",
            },
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            progress = connection.execute(
                "SELECT discovered, level FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
        self.assertEqual(progress["discovered"], 1)
        self.assertEqual(progress["level"], 42)

    def test_recipe_progress_rejects_out_of_range_level(self):
        response = self.client.post(
            "/recipes/progress",
            data={
                "recipe_key": "Curri_Manzana_Selecta",
                "discovered": "1",
                "recipe_level": "71",
            },
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            progress = connection.execute(
                "SELECT 1 FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
        self.assertIsNone(progress)

    def test_dream_shard_team_prioritizes_direct_skill_and_unlocked_bonus(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokemon, level, specialty, frequency, main_skill,
                    main_skill_level
                ) VALUES ('Cresselia', '30', 'Habilidades', '3000',
                          'Imán Fragmentos S', '6')
                """
            )
            connection.execute(
                """
                INSERT INTO inventory (
                    pokemon, level, specialty, frequency, subskill_10
                ) VALUES ('Mimikyu', '50', 'Bayas', '3500',
                          'Bonus Fragmentos de Sueño')
                """
            )
        response = self.client.get("/teams/dream-shards")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, "html.parser")
        cards = soup.select(".recommended-pokemon")
        self.assertIn("Cresselia", cards[0].get_text())
        self.assertIn("Habilidad principal que otorga fragmentos", cards[0].get_text())
        mimikyu = next(card for card in cards if "Mimikyu" in card.get_text())
        self.assertIn("Bonus Fragmentos de Sueño desbloqueado", mimikyu.get_text())

    def test_snorlax_team_uses_favorite_berries_and_island_rank_threshold(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, level, specialty, berry, frequency,
                    current_frequency, source_key
                ) VALUES (
                    '25', 'Pikachu', '10', 'Bayas', 'Baya Uvav', '3600',
                    '3600', 'datos.xlsx:2'
                )
                """
            )
        response = self.client.get(
            "/teams/snorlax?island=verdegal&island_bonus=0&target_rank=32"
            "&berry=Baya%20Uvav&berry=Baya%20Caquic&berry=Baya%20Zanama"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("2.165.541 Poder Zzz".encode(), response.data)
        self.assertIn("22.848 Poder Zzz/semana".encode(), response.data)
        self.assertIn(
            "Rango estimado solo con bayas: Común 5".encode(), response.data
        )

        beach = self.client.get("/teams/snorlax?island=playa_turquesa")
        self.assertEqual(beach.status_code, 200)
        self.assertIn(b"Baya Meloc", beach.data)
        self.assertIn("2.490.372 Poder Zzz".encode(), beach.data)

    def test_snorlax_team_includes_a_catalog_only_theoretical_team(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO pokemon_catalog (
                    pokedex, pokemon, specialty, base_frequency, berry, source_url
                ) VALUES ('25', 'Pikachu', 'Bayas', '3200', 'Baya Uvav',
                          'https://www.pokexperto.net/pikachu')
                """
            )
        response = self.client.get(
            "/teams/snorlax?island=verdegal&berry=Baya%20Uvav"
            "&berry=Baya%20Caquic&berry=Baya%20Zanama"
        )
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, "html.parser")
        theoretical_team = soup.select_one(".theoretical-team-panel")
        self.assertIsNotNone(theoretical_team)
        self.assertIn("Pikachu", theoretical_team.get_text())
        self.assertIn("Nv. 60", theoretical_team.get_text())
        self.assertIn("0 Pokémon registrados", soup.get_text())

    def test_theoretical_team_shows_supported_recipe_for_weekly_event(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO pokemon_catalog (
                    pokedex, pokemon, specialty, base_frequency, berry,
                    possible_ingredients, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "25",
                    "Pikachu",
                    "Bayas",
                    "3200",
                    "Baya Uvav",
                    '["Frutos Secos de Picoteo"]',
                    "https://www.pokexperto.net/pikachu",
                ),
            )
            connection.execute("DELETE FROM recipe_catalog")
            connection.executemany(
                """
                INSERT INTO recipe_catalog (
                    recipe_key, name, category, pot_size, base_power,
                    ingredients, source_url, image_url, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', '', '')
                """,
                [
                    (
                        "theoretical_dessert",
                        "Postre teórico",
                        "Postres",
                        20,
                        100,
                        '[{"slug":"frutos","name":"Frutos Secos de Picoteo","quantity":1}]',
                    ),
                    (
                        "wrong_category",
                        "Curri de prueba",
                        "Curris",
                        20,
                        500,
                        '[{"slug":"frutos","name":"Frutos Secos de Picoteo","quantity":1}]',
                    ),
                    (
                        "lower_power_dessert",
                        "Postre inferior",
                        "Postres",
                        20,
                        50,
                        '[{"slug":"frutos","name":"Frutos Secos de Picoteo","quantity":1}]',
                    ),
                    (
                        "unsupported_dessert",
                        "Postre sin ingredientes",
                        "Postres",
                        20,
                        600,
                        '[{"slug":"miel","name":"Miel","quantity":1}]',
                    ),
                    (
                        "too_large",
                        "Postre demasiado grande",
                        "Postres",
                        50,
                        900,
                        '[{"slug":"frutos","name":"Frutos Secos de Picoteo","quantity":1}]',
                    ),
                ],
            )

        response = self.client.get(
            "/teams/snorlax?island=playa_turquesa&dish_category=Postres"
            "&pot_capacity=15&event=bountiful_2026"
        )
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, "html.parser")
        theoretical_team = soup.select_one(".theoretical-team-panel")
        self.assertIsNotNone(theoretical_team)
        self.assertIn("Frutos Secos de Picoteo", theoretical_team.get_text())
        self.assertIn("Postre teórico", theoretical_team.get_text())
        self.assertNotIn("Curri de prueba", theoretical_team.get_text())
        self.assertNotIn("Postre inferior", theoretical_team.get_text())
        self.assertNotIn("Postre sin ingredientes", theoretical_team.get_text())
        self.assertNotIn("Postre demasiado grande", theoretical_team.get_text())
        self.assertIn("Bonus de evento aplicado: +50", theoretical_team.get_text())
        self.assertIn(
            "No hace falta que la receta esté descubierta",
            theoretical_team.get_text(),
        )

    def test_pokemon_screenshot_parser_maps_recognized_spanish_fields(self):
        catalog_entry = {
            "id": 8,
            "pokedex": "25",
            "pokemon": "Pikachu",
            "variant": "",
            "main_skill": "Imán Ingredientes S",
        }
        fields = parse_screenshot_text(
            [
                "Pikachu",
                "Nv. 25",
                "Naturaleza: Alegre",
                "Sexo: Macho",
                "Shiny",
                "P.A. 486",
                "Puede llevar 11",
                "Baya x1",
                "Ingrediente 1: Miel x2",
                "Ingrediente 2 Nv. 30: Leche Mu-mu",
                "Habilidad principal: Imán Ingredientes S Nv. 4",
                "Otorga 6 ingredientes al azar.",
                "Nv. 10: Velocidad Ayuda S",
                "Nv. 70: Más Ingredientes M",
                "Nv. 80: Inventario S",
                "Frecuencia: 01:23:45",
                "Energía 80%",
                "Caramelos Bulbasaur 134",
                "+418 EXP para el siguiente nivel",
                "Fecha de encuentro:",
                "11 de marzo de 2026",
                "Lugar de encuentro",
                "Lago Lazulita",
                "Tiempo de sueño compartido: 0 min",
            ],
            [catalog_entry],
            ["Miel", "Leche Mu-mu"],
        )
        self.assertEqual(fields["catalog_entry_id"], 8)
        self.assertEqual(fields["level"], "25")
        self.assertEqual(fields["nature"], "Alegre")
        self.assertEqual(fields["gender"], "Macho")
        self.assertTrue(fields["is_shiny"])
        self.assertEqual(fields["ingredient_1"], "Miel")
        self.assertEqual(fields["ingredient_2"], "Leche Mu-mu")
        self.assertEqual(fields["main_skill_level"], "4")
        self.assertEqual(fields["main_skill_description"], "Otorga 6 ingredientes al azar.")
        self.assertEqual(fields["subskill_10"], "Velocidad Ayuda S")
        self.assertEqual(fields["subskill_70"], "Más Ingredientes M")
        self.assertEqual(fields["subskill_80"], "Inventario S")
        self.assertEqual(fields["pokemon_power"], "486")
        self.assertEqual(fields["carry_limit"], "11")
        self.assertEqual(fields["berry_quantity"], "1")
        self.assertEqual(fields["ingredient_quantity_1"], "2")
        self.assertEqual(fields["candy_count"], "134")
        self.assertEqual(fields["experience_to_next"], "418")
        self.assertEqual(fields["encounter_date"], "2026-03-11")
        self.assertEqual(fields["encounter_location"], "Lago Lazulita")
        self.assertEqual(fields["shared_sleep_minutes"], "0")
        self.assertEqual(fields["current_frequency_seconds"], "45")
        self.assertEqual(fields["energy"], "80")

    def test_screenshot_parser_reads_frequency_as_shown_in_game(self):
        fields = parse_screenshot_text(
            [
                "Bulbasaur",
                "Nv.19",
                "Naturaleza: Ingenua",
                "Frecuencia —) Cada 1 h 10 min41s",
            ],
            [
                {
                    "id": 13,
                    "pokedex": "1",
                    "pokemon": "Bulbasaur",
                    "variant": "",
                    "main_skill": "",
                }
            ],
            [],
        )
        self.assertEqual(fields["level"], "19")
        self.assertEqual(fields["nature"], "Ingenua")
        self.assertEqual(fields["current_frequency_hours"], "1")
        self.assertEqual(fields["current_frequency_minutes"], "10")
        self.assertEqual(fields["current_frequency_seconds"], "41")

    def test_screenshot_text_parser_api_validates_and_returns_catalog_match(self):
        response = self.client.post(
            "/api/pokemon/parse-screenshot-text",
            json={"recognized_text": "Eevee"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("formato válido", response.json["error"])

        response = self.client.post(
            "/api/pokemon/parse-screenshot-text",
            json={
                "recognized_text": [
                    "Eevee Halloween 2025",
                    "Nivel 25",
                    "Naturaleza: Alegre",
                ]
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["fields"]["catalog_entry_id"], self.eevee_ids[0]
        )
        self.assertEqual(response.json["fields"]["level"], "25")
        self.assertEqual(response.json["fields"]["nature"], "Alegre")
        self.assertEqual(response.json["fields"]["level"], "25")
        self.assertEqual(response.json["fields"]["nature"], "Alegre")

    def test_snorlax_team_shows_recipe_and_bountiful_banquet_bonus(self):
        response = self.client.get(
            "/teams/snorlax?island=playa_turquesa&dish_category=Curris"
            "&pot_capacity=15&event=bountiful_2026"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Receta recomendada para la semana".encode(), response.data)
        self.assertIn("Categoría: Curris".encode(), response.data)
        self.assertIn("Puchero disponible: 45 ingredientes".encode(), response.data)
        self.assertIn("multiplica por 1,5".encode(), response.data)
        self.assertNotIn("Proyección potencial con bayas y platos".encode(), response.data)

        with get_connection(self.database_path) as connection:
            connection.execute(
                "UPDATE ingredient_inventory SET quantity = 5000"
            )
        response = self.client.get(
            "/teams/snorlax?island=playa_turquesa&dish_category=Curris"
            "&pot_capacity=15&event=bountiful_2026"
        )
        self.assertIn("Proyección potencial con bayas y platos".encode(), response.data)

    def test_import_ignores_catalog_rows_without_owned_pokemon_details(self):
        workbook = Workbook()
        inventory = workbook.active
        inventory.title = "MiEquipo"
        inventory.append(
            ["Nº", "Pokémon", "Nivel", "Especialidad", "Baya", "Frecuencia"]
        )
        inventory.append(["84", "Doduo", None, "Bayas", "Baya Plama", "3800"])
        inventory.append(["37", "Vulpix", 14, "Bayas", "Baya Zanama", "3400"])
        content = io.BytesIO()
        workbook.save(content)
        content.seek(0)

        self.assertEqual(
            import_workbook(self.database_path, content, "datos.xlsx"), (0, 1)
        )
        with get_connection(self.database_path) as connection:
            rows = connection.execute(
                "SELECT pokemon FROM inventory ORDER BY id"
            ).fetchall()
        self.assertEqual([row["pokemon"] for row in rows], ["Vulpix"])

    def test_legacy_import_placeholders_are_hidden_from_inventory_and_teams(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, specialty, berry, frequency, source_key
                ) VALUES ('84', 'Doduo', 'Bayas', 'Baya Plama', '3800',
                          'antiguo.xlsx:51')
                """
            )
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, level, specialty, berry, frequency,
                    current_frequency, source_key
                ) VALUES ('25', 'Pikachu', '10', 'Bayas', 'Baya Uvav',
                          '3600', '3600', 'antiguo.xlsx:32')
                """
            )

        inventory = self.client.get("/")
        self.assertIn(b"Pikachu", inventory.data)
        self.assertNotIn(b"Doduo", inventory.data)
        shards = self.client.get("/teams/dream-shards")
        self.assertIn(b"Pikachu", shards.data)
        self.assertNotIn(b"Doduo", shards.data)
        recipe = self.client.get("/recipes/Sopa_Cremosa/team")
        self.assertIn(b"Pikachu", recipe.data)
        self.assertNotIn(b"Doduo", recipe.data)
        snorlax = self.client.get(
            "/teams/snorlax?island=verdegal&berry=Baya%20Uvav"
            "&berry=Baya%20Caquic&berry=Baya%20Zanama"
        )
        self.assertIn(b"Pikachu", snorlax.data)
        self.assertNotIn(b"Doduo", snorlax.data)

    def test_recipe_discovery_and_ingredient_stock_drive_filters(self):
        with get_connection(self.database_path) as connection:
            recipe_key = connection.execute(
                "SELECT recipe_key FROM recipe_catalog "
                "WHERE name = 'Curri de Manzana Selecta'"
            ).fetchone()["recipe_key"]
        response = self.client.post(
            "/ingredients", data={"stock_manzana": "7"}, follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/recipes?category=Curris&status=cookable")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Curri de Manzana Selecta".encode(), response.data)
        response = self.client.post(
            "/recipes/progress",
            data={"recipe_key": recipe_key, "discovered": "1"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/recipes?status=missing")
        self.assertNotIn("Curri de Manzana Selecta".encode(), response.data)
        with get_connection(self.database_path) as connection:
            progress = connection.execute(
                "SELECT discovered FROM recipe_progress WHERE recipe_key = ?",
                (recipe_key,),
            ).fetchone()["discovered"]
            stock = connection.execute(
                "SELECT quantity FROM ingredient_inventory WHERE slug = 'manzana'"
            ).fetchone()["quantity"]
        self.assertEqual(progress, 1)
        self.assertEqual(stock, 7)
        response = self.client.post(
            "/ingredients", data={"stock_manzana": "0"}, follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/recipes?category=Curris")
        self.assertIn("0 disponibles".encode(), response.data)
        self.assertIn("Faltan 7".encode(), response.data)
        response = self.client.post("/ingredients", data={}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/recipes?category=Curris")
        self.assertIn("sin dato".encode(), response.data)

    @patch("app.fetch_recipe_catalog_from_pokexperto")
    def test_recipe_sync_preserves_discovery_and_stock(self, fetch_recipes):
        fetch_recipes.return_value = [
            {
                "recipe_key": "Curri_Manzana_Selecta",
                "name": "Curri de Manzana Selecta actualizado",
                "category": "Curris",
                "pot_size": 7,
                "base_power": 750,
                "ingredients": [
                    {
                        "slug": "manzana",
                        "name": "Manzana Selecta",
                        "quantity": 7,
                    }
                ],
                "source_url": "https://www.pokexperto.net/receta",
            }
        ]
        with get_connection(self.database_path) as connection:
            connection.execute(
                "INSERT INTO recipe_progress (recipe_key, discovered) "
                "VALUES ('Curri_Manzana_Selecta', 1)"
            )
            connection.execute(
                "UPDATE ingredient_inventory SET quantity = 18 "
                "WHERE slug = 'manzana'"
            )
        response = self.client.post("/sync-recipes", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with get_connection(self.database_path) as connection:
            recipe = connection.execute(
                "SELECT name FROM recipe_catalog "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
            progress = connection.execute(
                "SELECT discovered FROM recipe_progress "
                "WHERE recipe_key = 'Curri_Manzana_Selecta'"
            ).fetchone()
            stock = connection.execute(
                "SELECT quantity FROM ingredient_inventory "
                "WHERE slug = 'manzana'"
            ).fetchone()
        self.assertEqual(recipe["name"], "Curri de Manzana Selecta actualizado")
        self.assertEqual(progress["discovered"], 1)
        self.assertEqual(stock["quantity"], 18)

    def test_pokemon_rating_uses_role_and_ignores_level_and_main_skill(self):
        strong_berry_pokemon = {
            "specialty": "Bayas",
            "nature": "Firme",
            "subskill_10": "Busca Bayas S",
            "level": "10",
            "main_skill": "Habilidad A",
        }
        same_pokemon_at_higher_level = {
            **strong_berry_pokemon,
            "level": "80",
            "main_skill": "Habilidad B",
        }
        weak_speed_nature = {
            **strong_berry_pokemon,
            "nature": "Osada",
        }
        self.assertEqual(
            evaluate_pokemon(strong_berry_pokemon)["score"],
            evaluate_pokemon(same_pokemon_at_higher_level)["score"],
        )
        self.assertGreater(
            evaluate_pokemon(strong_berry_pokemon)["score"],
            evaluate_pokemon(weak_speed_nature)["score"],
        )

    def test_ingredient_rating_describes_distribution_without_heavy_variety_penalty(self):
        focused = {
            "specialty": "Ingredientes",
            "ingredient_1": "Miel",
            "ingredient_2": "Miel",
            "ingredient_3": "Miel",
        }
        varied = {
            **focused,
            "ingredient_2": "Cacao",
            "ingredient_3": "Leche",
        }
        focused_rating = evaluate_pokemon(focused)
        varied_rating = evaluate_pokemon(varied)
        self.assertEqual(focused_rating["score"] - varied_rating["score"], 2)
        self.assertIn("AAA", focused_rating["ingredient_profile"])
        self.assertIn("ABC", varied_rating["ingredient_profile"])

    def test_nature_mint_and_subskill_seed_warnings_are_explained(self):
        rating = evaluate_pokemon(
            {
                "specialty": "Ingredientes",
                "nature": "Firme",
                "subskill_10": "Más Ingredientes S",
                "ingredient_1": "Miel",
                "ingredient_2": "Cacao",
                "ingredient_3": "Leche",
            }
        )
        warnings = " ".join(rating["warnings"])
        self.assertIn("Menta Neutra", warnings)
        self.assertIn("al azar", warnings)

    def test_rating_explains_capacity_skill_and_current_capture_stats(self):
        rating = evaluate_pokemon(
            {
                "specialty": "Ingredientes",
                "nature": "Ingenua",
                "subskill_10": "Más Ingredientes S",
                "ingredient_1": "Miel",
                "ingredient_2": "Miel",
                "ingredient_3": "Miel",
                "main_skill": "Imán Ingredientes S",
                "main_skill_level": "1",
                "main_skill_description": "Otorga 6 ingredientes al azar.",
                "carry_limit": "11",
                "pokemon_power": "486",
            }
        )
        self.assertEqual(rating["score"], 70)
        factors = " ".join(
            f"{factor['title']} {factor['detail']}" for factor in rating["factors"]
        )
        self.assertIn("Capacidad de carga: 11", factors)
        self.assertIn("Imán Ingredientes S", factors)
        self.assertIn("Otorga 6 ingredientes al azar", factors)
        self.assertIn("Poder de ayuda: 486", factors)
        self.assertIn("EXP", factors)
        self.assertIn("activación de habilidad", factors)

    def test_single_collection_entry_is_protected_and_keep_preference_overrides_rating(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, specialty, nature, gender,
                    subskill_10
                ) VALUES ('133', 'Eevee', 'Halloween 2025', 'Bayas',
                          'Firme', 'Macho', 'Busca Bayas S')
                """
            ).lastrowid
            weak_id = connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, specialty, nature, gender
                ) VALUES ('133', 'Eevee', 'Halloween 2025', 'Bayas',
                          'Osada', 'Macho')
                """
            ).lastrowid
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, specialty, nature, gender
                ) VALUES ('133', 'Eevee', 'Halloween 2026', 'Bayas',
                          'Osada', 'Macho')
                """
            ).lastrowid
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, specialty, nature, gender
                ) VALUES ('133', 'Eevee', 'Halloween 2025', 'Bayas',
                          'Osada', 'Hembra')
                """
            )
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, specialty, nature, gender, is_shiny
                ) VALUES ('133', 'Eevee', 'Halloween 2025', 'Bayas',
                          'Osada', 'Macho', 1)
                """
            ).lastrowid

        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Candidato a enviar al profesor", response.data)
        self.assertIn("Conservar · ejemplar único".encode("utf-8"), response.data)
        self.assertGreaterEqual(
            response.data.count("Conservar · ejemplar único".encode("utf-8")), 3
        )

        response = self.client.post(f"/pokemon/{weak_id}/keep-preference")
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            preference = connection.execute(
                "SELECT keep_preference FROM inventory WHERE id = ?", (weak_id,)
            ).fetchone()["keep_preference"]
            unique_entry = connection.execute(
                "SELECT id FROM inventory WHERE variant = 'Halloween 2026'"
            ).fetchone()
        self.assertEqual(preference, 1)
        self.assertIsNotNone(unique_entry)
        response = self.client.get("/")
        self.assertIn("Conservar · preferencia marcada".encode("utf-8"), response.data)

    def test_inventory_displays_full_energy_frequency_estimate(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, level, frequency, gender, carry_limit,
                    pokemon_power, is_favorite
                ) VALUES ('1', 'Bulbasaur', '50', '4400', 'Macho', '11', '486', 1)
                """
            )
        response = self.client.get("/")
        self.assertIn(b"Estimada (MiEquipo): 01:06:07", response.data)
        self.assertIn(b"Energ\xc3\xada actual 100%", response.data)
        self.assertIn("♂".encode("utf-8"), response.data)
        self.assertIn(b"Puede llevar: 11", response.data)
        self.assertIn(b"Poder de ayuda: 486", response.data)
        self.assertIn(b"Favorito", response.data)

    def test_import_loads_catalog_and_inventory_using_sheet_headers(self):
        workbook = Workbook()
        inventory = workbook.active
        inventory.title = "MiEquipo"
        inventory.append(
            [
                "Nº",
                "Pokémon",
                "Nivel",
                "Ingrediente 1",
                "Ingrediente 2 (Nivel 30)",
                "Ingrediente 3 (Nivel 60)",
                "Especialidad",
                "Subskill Nivel 75",
                "Subskill Nivel 100",
                "Frecuencia (Seg)",
                "Frecuencia",
            ]
        )
        inventory.append(
            [
                "133",
                "Eevee (Halloween 2025)",
                25,
                "Miel",
                "Cacao",
                "Leche",
                "Habilidades",
                "Velocidad Ayuda S",
                "Busca Bayas S",
                4241,
                "1h 10m 41s",
            ]
        )

        catalog = workbook.create_sheet("BaseData")
        catalog.append(["Nº", "Pokémon", "Tipo", "Clase de Sueño", "Especialidad", "Frecuencia", "Baya"])
        catalog.append(["133", "Eevee", "Normal", "Sueño Ligero", "Habilidades", "3700", "Baya Caquic"])

        content = io.BytesIO()
        workbook.save(content)
        content.seek(0)
        self.assertEqual(import_workbook(self.database_path, content, "datos.xlsx"), (1, 1))

        with get_connection(self.database_path) as connection:
            entry = connection.execute("SELECT * FROM inventory").fetchone()
            base = connection.execute("SELECT * FROM catalog WHERE pokemon = 'Eevee'").fetchone()
        self.assertEqual(entry["pokemon"], "Eevee")
        self.assertEqual(entry["variant"], "Halloween 2025")
        self.assertEqual(entry["ingredient_2"], "Cacao")
        self.assertEqual(entry["frequency"], "3200")
        self.assertEqual(entry["current_frequency"], "4241")
        self.assertEqual(entry["subskill_70"], "Velocidad Ayuda S")
        self.assertEqual(entry["subskill_80"], "Busca Bayas S")
        self.assertEqual(base["pokemon_type"], "Normal")
        self.assertEqual(base["berry"], "Baya Caquic")

    def test_import_does_not_add_parenthetical_catalog_duplicates(self):
        workbook = Workbook()
        catalog = workbook.active
        catalog.title = "BaseData"
        catalog.append(["Nº", "Pokémon", "Frecuencia"])
        catalog.append(["25", "Pikachu (Capitan)", "2500"])
        content = io.BytesIO()
        workbook.save(content)
        content.seek(0)

        import_workbook(self.database_path, content, "datos.xlsx")
        with get_connection(self.database_path) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM pokemon_catalog WHERE pokemon LIKE '%(%)%'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_reimport_updates_the_same_source_rows_without_duplicates(self):
        workbook = Workbook()
        inventory = workbook.active
        inventory.title = "MiEquipo"
        inventory.append(["Nº", "Pokémon", "Nivel"])
        inventory.append(["133", "Eevee", 25])
        content = io.BytesIO()
        workbook.save(content)

        for _ in range(2):
            content.seek(0)
            self.assertEqual(
                import_workbook(self.database_path, content, "datos.xlsx"), (0, 1)
            )

        with get_connection(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
            entry = connection.execute("SELECT level FROM inventory").fetchone()
        self.assertEqual(count, 1)
        self.assertEqual(entry["level"], "25")

    def test_catalog_endpoint_returns_variant_metadata(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                UPDATE pokemon_catalog
                SET main_skill = ?, gender_ratio = ?, has_prevolution = 0, details_checked = 1,
                    evolutions_remaining = '1', evolution_options_checked = 1
                WHERE id = ?
                """,
                ("Imán Ingredientes S", "♂ 87.5% | ♀ 12.5%", self.eevee_ids[0]),
            )
        response = self.client.get(f"/api/catalog-entry/{self.eevee_ids[0]}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["variant"], "Halloween 2025")
        self.assertEqual(response.json["main_skill"], "Imán Ingredientes S")
        self.assertEqual(response.json["gender_ratio"], "♂ 87.5% | ♀ 12.5%")
        self.assertEqual(response.json["has_prevolution"], 0)

    @patch("app.fetch_individual_metadata")
    def test_catalog_endpoint_saves_enriched_metadata(self, fetch_metadata):
        fetch_metadata.return_value = {
            "main_skill": "Imán Ingredientes S",
            "gender_ratio": "♂ 87.5% | ♀ 12.5%",
            "has_prevolution": True,
            "evolutions_remaining": 0,
            "evolves_to": [],
        }
        response = self.client.get(f"/api/catalog-entry/{self.eevee_ids[0]}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["main_skill"], "Imán Ingredientes S")
        self.assertEqual(response.json["gender_ratio"], "♂ 87.5% | ♀ 12.5%")
        self.assertEqual(response.json["evolutions_remaining"], "0")
        self.assertEqual(response.json["evolves_to"], [])
        self.assertEqual(response.json["has_prevolution"], 1)
        with get_connection(self.database_path) as connection:
            entries = connection.execute(
                "SELECT gender_ratio, has_prevolution, evolutions_remaining "
                "FROM pokemon_catalog "
                "WHERE id = ?",
                (self.eevee_ids[0],),
            ).fetchall()
        self.assertTrue(all(row["gender_ratio"] == "♂ 87.5% | ♀ 12.5%" for row in entries))
        self.assertTrue(all(row["has_prevolution"] == 1 for row in entries))
        self.assertTrue(all(row["evolutions_remaining"] == "0" for row in entries))

    @patch("app.fetch_catalog_from_pokexperto")
    @patch("app.download_catalog_images", return_value=(0, []))
    def test_catalog_sync_upserts_entries_without_duplicates(
        self, download_images, fetch_catalog
    ):
        entry = {
            "pokedex": "133",
            "pokemon": "Eevee",
            "variant": "Halloween 2025",
            "pokemon_type": "Normal",
            "sleep_type": "Sueño Medio",
            "specialty": "Habilidades",
            "base_frequency": "3200",
            "berry": "Baya Caquic",
            "possible_ingredients": ["Calabaza Suculenta"],
            "source_url": "https://www.pokexperto.net/",
        }
        fetch_catalog.return_value = ([entry], [])
        for _ in range(2):
            response = self.client.post("/sync-catalog")
            self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            rows = connection.execute(
                "SELECT * FROM pokemon_catalog WHERE pokemon = 'Eevee' "
                "AND variant = 'Halloween 2025'"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["base_frequency"], "3200")
        self.assertEqual(
            rows[0]["possible_ingredients"], '["Calabaza Suculenta"]'
        )

    def test_pokemon_name_is_required(self):
        response = self.client.post("/pokemon", data={"level": "10"})
        self.assertEqual(response.status_code, 400)
        with get_connection(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
        self.assertEqual(count, 0)

    def test_catalog_page_displays_variant_options(self):
        response = self.client.get("/pokemon/new")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Eevee", response.data)
        self.assertIn(b"Halloween 2026", response.data)
        self.assertIn(b'list="catalog-options"', response.data)
        self.assertIn(b"Cinta nivel 1", response.data)
        self.assertIn(b"Cinta nivel 4", response.data)
        document = BeautifulSoup(response.data, "html.parser")
        form = document.select_one(".pokemon-form")
        self.assertEqual(len(form.find_all("section", recursive=False)), 7)
        self.assertIsNotNone(form.select_one(".screenshot-import"))
        self.assertEqual(len(form.select('input[name="ribbon_level"]')), 5)
        self.assertIn(b'type="range"', response.data)
        self.assertIn(b"current_frequency_hours", response.data)
        self.assertIn(b'name="is_shiny"', response.data)
        self.assertIn(b'name="is_favorite"', response.data)
        self.assertIn(b'name="subskill_70"', response.data)
        self.assertIn(b'name="subskill_80"', response.data)
        self.assertIn(b"gris = com\xc3\xban, azul = rara", response.data)
        document = BeautifulSoup(response.data, "html.parser")
        self.assertEqual(
            document.select_one('[name="obtained_as"] option[selected]')["value"],
            "captured",
        )
        self.assertEqual(document.select_one('[name="evolution_count"]')["value"], "0")
        self.assertNotIn(b"Helping Speed", response.data)
        self.assertNotIn(b"https://www.pokexperto.net/pokemonsleep/objetos/cinta", response.data)

    def test_frequency_time_fields_are_converted_and_validated(self):
        data = form_data(
            {
                "current_frequency_hours": "1",
                "current_frequency_minutes": "30",
                "current_frequency_seconds": "23",
                "energy": "75",
                "obtained_as": "captured",
                "evolution_count": "0",
            }
        )
        self.assertEqual(data["current_frequency"], "5423")
        self.assertEqual(format_duration(data["current_frequency"]), "01:30:23")
        captured = form_data(
            {
                "pokemon_power": "486",
                "carry_limit": "11",
                "is_favorite": "1",
                "encounter_date": "2026-03-11",
                "encounter_location": "Lago Lazulita",
                "shared_sleep_minutes": "0",
            }
        )
        self.assertEqual(captured["pokemon_power"], "486")
        self.assertEqual(captured["carry_limit"], "11")
        self.assertEqual(captured["is_favorite"], 1)
        self.assertEqual(captured["encounter_date"], "2026-03-11")
        self.assertEqual(captured["encounter_location"], "Lago Lazulita")
        self.assertEqual(captured["shared_sleep_minutes"], "0")
        with self.assertRaisesRegex(ValueError, "capacidad de carga"):
            form_data({"carry_limit": "201"})
        with self.assertRaisesRegex(ValueError, "minutos/segundos"):
            form_data(
                {
                    "current_frequency_hours": "0",
                    "current_frequency_minutes": "60",
                    "current_frequency_seconds": "0",
                    "energy": "100",
                    "obtained_as": "captured",
                    "evolution_count": "0",
                }
            )

    def test_frequency_estimate_matches_sheet_and_ignores_energy(self):
        for energy in (0, 40, 80, 100):
            with self.subTest(energy=energy):
                entry = {
                    "frequency": "4400",
                    "level": "19",
                    "nature": "Ingenua",
                    "ribbon_level": "4",
                    "evolutions_remaining": "2",
                    "energy": str(energy),
                    "nature_neutralized": 0,
                    "subskill_10": "",
                    "subskill_25": "",
                    "subskill_50": "",
                    "subskill_70": "",
                    "subskill_80": "",
                }
                self.assertEqual(inventory_frequency_estimate(entry), "4241")

    def test_create_autofills_first_ingredient(self):
        response = self.client.post(
            "/pokemon",
            data={
                "catalog_entry_id": str(self.eevee_ids[0]),
                "level": "10",
                "ingredient_2": "Cacao Relajante",
            },
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            row = connection.execute(
                "SELECT ingredient_1, ingredient_2, energy FROM inventory"
            ).fetchone()
        self.assertEqual(row["ingredient_1"], "Calabaza Suculenta")
        self.assertEqual(row["ingredient_2"], "Cacao Relajante")
        self.assertEqual(row["energy"], "100")

    def test_evolution_updates_same_inventory_row_and_keeps_ingredients(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                UPDATE pokemon_catalog
                SET details_checked = 1, has_prevolution = 1,
                    evolution_options_checked = 1,
                    evolves_to = '[196]', evolutions_remaining = '1'
                WHERE id = ?
                """,
                (self.eevee_ids[0],),
            )
            target_id = connection.execute(
                """
                INSERT INTO pokemon_catalog (
                    pokedex, pokemon, base_frequency, main_skill,
                    evolutions_remaining, details_checked,
                    evolution_options_checked, evolves_to, has_prevolution
                ) VALUES ('196', 'Espeon', '2700', 'Energía para todos S',
                          '0', 1, 1, '[]', 0)
                """
            ).lastrowid
            pokemon_id = connection.execute(
                """
                INSERT INTO inventory (
                    pokedex, pokemon, variant, level, frequency,
                    current_frequency, ingredient_1, ingredient_2,
                    main_skill, main_skill_level, energy, obtained_as,
                    evolution_count, evolutions_remaining
                ) VALUES (
                    '133', 'Eevee', 'Halloween 2025', '25', '3200',
                    '2800', 'Calabaza Suculenta', 'Cacao Relajante',
                    'Imán Ingredientes S', '3', '70', 'captured',
                    '0', '1'
                )
                """
            ).lastrowid

        page = self.client.get(f"/pokemon/{pokemon_id}/evolve")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Espeon", page.data)
        response = self.client.post(
            f"/pokemon/{pokemon_id}/evolve",
            data={"target_catalog_id": str(target_id)},
        )
        self.assertEqual(response.status_code, 302)
        with get_connection(self.database_path) as connection:
            row = connection.execute(
                "SELECT * FROM inventory WHERE id = ?", (pokemon_id,)
            ).fetchone()
        self.assertEqual(row["pokemon"], "Espeon")
        self.assertEqual(row["ingredient_1"], "Calabaza Suculenta")
        self.assertEqual(row["ingredient_2"], "Cacao Relajante")
        self.assertEqual(row["energy"], "70")
        self.assertEqual(row["obtained_as"], "evolved")
        self.assertEqual(row["evolution_count"], "1")
        self.assertEqual(row["main_skill_level"], "4")
        self.assertEqual(row["current_frequency"], "")
        self.assertEqual(row["main_skill_description"], "")

    def test_existing_english_speed_subskills_are_translated_on_startup(self):
        with get_connection(self.database_path) as connection:
            connection.execute(
                """
                INSERT INTO inventory (pokedex, pokemon, subskill_10, subskill_25)
                VALUES ('25', 'Pikachu', 'Helping Speed S', 'Helping Speed M')
                """
            )
        create_app(self.database_path)
        with get_connection(self.database_path) as connection:
            row = connection.execute(
                "SELECT subskill_10, subskill_25 FROM inventory"
            ).fetchone()
        self.assertEqual(row["subskill_10"], "Velocidad Ayuda S")
        self.assertEqual(row["subskill_25"], "Velocidad Ayuda M")

    def test_catalog_reconciliation_collapses_old_variant_labels(self):
        old_variants = (
            ("25", "Pikachu (Capitan)"),
            ("25", "Pikachu (Gorro de dormir)"),
            ("37", "Vulpix (Alola)"),
            ("710", "Pumpkaboo (Var. Enorme)"),
            ("133", "Eevee (Halloween)"),
        )
        canonical_variants = (
            ("25", "Pikachu", "Capitán"),
            ("25", "Pikachu", "con gorro de dormir"),
            ("37", "Vulpix de Alola", ""),
            ("710", "Pumpkaboo Var. Enorme", ""),
        )
        with get_connection(self.database_path) as connection:
            for pokedex, pokemon in old_variants:
                connection.execute(
                    """
                    INSERT INTO pokemon_catalog (pokedex, pokemon, variant)
                    VALUES (?, ?, '')
                    """,
                    (pokedex, pokemon),
                )
            for pokedex, pokemon, variant in canonical_variants:
                connection.execute(
                    """
                    INSERT INTO pokemon_catalog (pokedex, pokemon, variant, source_url)
                    VALUES (?, ?, ?, 'https://www.pokexperto.net/')
                    """,
                    (pokedex, pokemon, variant),
                )
            connection.execute(
                """
                INSERT INTO inventory (pokedex, pokemon, variant)
                VALUES ('25', 'Pikachu', 'Capitan')
                """
            )
            connection.execute(
                """
                INSERT INTO inventory (pokedex, pokemon, variant)
                VALUES ('37', 'Vulpix', 'Alola')
                """
            )

        create_app(self.database_path)
        with get_connection(self.database_path) as connection:
            duplicate_count = connection.execute(
                "SELECT COUNT(*) FROM pokemon_catalog WHERE pokemon LIKE '%(%)%'"
            ).fetchone()[0]
            pikachu = connection.execute(
                "SELECT variant FROM inventory WHERE pokemon = 'Pikachu'"
            ).fetchone()
            vulpix = connection.execute(
                "SELECT pokemon, variant FROM inventory WHERE pokedex = '37'"
            ).fetchone()
        self.assertEqual(duplicate_count, 0)
        self.assertEqual(pikachu["variant"], "Capitán")
        self.assertEqual((vulpix["pokemon"], vulpix["variant"]), ("Vulpix de Alola", ""))

    def test_database_migration_preserves_existing_inventory(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                """
                CREATE TABLE catalog (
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
                INSERT INTO catalog VALUES (
                    'Bulbasaur', '1', 'Planta / Veneno', 'Sueño Profundo',
                    'Ingredientes', '4000', 'Baya Verde'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE inventory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pokedex TEXT NOT NULL DEFAULT '',
                    pokemon TEXT NOT NULL,
                    variant TEXT NOT NULL DEFAULT '',
                    level TEXT NOT NULL DEFAULT '',
                    pokemon_type TEXT NOT NULL DEFAULT '',
                    sleep_type TEXT NOT NULL DEFAULT '',
                    specialty TEXT NOT NULL DEFAULT '',
                    berry TEXT NOT NULL DEFAULT '',
                    frequency TEXT NOT NULL DEFAULT '',
                    ingredient_1 TEXT NOT NULL DEFAULT '',
                    ingredient_2 TEXT NOT NULL DEFAULT '',
                    ingredient_3 TEXT NOT NULL DEFAULT '',
                    nature TEXT NOT NULL DEFAULT '',
                    main_skill TEXT NOT NULL DEFAULT '',
                    main_skill_level TEXT NOT NULL DEFAULT '',
                    subskill_10 TEXT NOT NULL DEFAULT '',
                    subskill_25 TEXT NOT NULL DEFAULT '',
                    subskill_50 TEXT NOT NULL DEFAULT '',
                    subskill_75 TEXT NOT NULL DEFAULT '',
                    subskill_100 TEXT NOT NULL DEFAULT '',
                    source_key TEXT UNIQUE
                )
                """
            )
            connection.execute(
                "INSERT INTO inventory (pokedex, pokemon, level, subskill_75, "
                "subskill_100) VALUES ('1', 'Bulbasaur', '15', "
                "'Más Ingredientes M', 'Inventario S')"
            )
        connection.close()

        create_app(legacy_path)
        with get_connection(legacy_path) as connection:
            saved_pokemon = connection.execute(
                "SELECT pokemon, level, current_frequency, gender, energy, "
                "obtained_as, evolution_count, is_shiny, nature_neutralized, "
                "keep_preference, subskill_70, subskill_80 FROM inventory"
            ).fetchone()
            migrated_catalog = connection.execute(
                "SELECT pokemon, base_frequency FROM pokemon_catalog"
            ).fetchone()
        self.assertEqual(saved_pokemon["pokemon"], "Bulbasaur")
        self.assertEqual(saved_pokemon["level"], "15")
        self.assertEqual(saved_pokemon["current_frequency"], "")
        self.assertEqual(saved_pokemon["energy"], "100")
        self.assertEqual(saved_pokemon["obtained_as"], "unknown")
        self.assertEqual(saved_pokemon["evolution_count"], "0")
        self.assertEqual(saved_pokemon["is_shiny"], 0)
        self.assertEqual(saved_pokemon["nature_neutralized"], 0)
        self.assertEqual(saved_pokemon["keep_preference"], 0)
        self.assertEqual(saved_pokemon["subskill_70"], "Más Ingredientes M")
        self.assertEqual(saved_pokemon["subskill_80"], "Inventario S")
        self.assertEqual(migrated_catalog["pokemon"], "Bulbasaur")
        self.assertEqual(migrated_catalog["base_frequency"], "4000")


class PokexpertoCatalogTests(unittest.TestCase):
    def test_shiny_image_parser_selects_the_matching_variant(self):
        html = """
        <tr id="halloween">
          <img src="pokemonsleep/pokemon/img/eevee_halloween_normal.png">
        </tr>
        <img src="pokemonsleep/pokemon/img/eevee_halloween_shiny.png">
        <img src="pokemonsleep/pokemon/img/eevee_halloween_2026_shiny.png">
        """
        soup = BeautifulSoup(html, "html.parser")
        entry = {
            "pokedex": "133",
            "source_url": (
                "https://www.pokexperto.net/index2.php?seccion=pokemonsleep/pokemon"
                "&n=eevee#halloween"
            ),
        }
        self.assertEqual(
            parse_shiny_image_url(
                soup, entry, "https://www.pokexperto.net/index2.php?n=eevee"
            ),
            "https://www.pokexperto.net/pokemonsleep/pokemon/img/eevee_halloween_shiny.png",
        )

    def test_shiny_image_parser_selects_the_pokedex_sprite_for_base_forms(self):
        html = """
        <img src="pokemonsleep/pokemon/img/pokemon_1_shiny.png">
        <img src="pokemonsleep/pokemon/img/pokemon_2_shiny.png">
        """
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(
            parse_shiny_image_url(
                soup,
                {"pokedex": "1", "source_url": "https://example.test/pokemon"},
                "https://www.pokexperto.net/index2.php?n=bulbasaur",
            ),
            "https://www.pokexperto.net/pokemonsleep/pokemon/img/pokemon_1_shiny.png",
        )

    def test_parser_keeps_costume_variant_and_base_data(self):
        html = """
        <table>
          <tr><th>Nº</th><th>Pokémon</th><th>Imagen</th><th>Tipo</th>
              <th>Clase de Sueño</th><th>Especialidad</th><th>Frecuencia</th>
              <th>Baya</th><th>Ingredientes</th></tr>
          <tr><th>0133</th>
              <th><a href="?seccion=pokemonsleep/pokemon&n=eevee#halloween2026">Eevee</a>
                  Halloween 2026</th>
              <td><img alt="Eevee disfrazado" src="pokemonsleep/pokemon/face/eevee-disfraz.png"></td>
              <td><img title="Normal"></td>
              <td>Sueño Medio</td>
              <td>Habilidades</td>
              <td>3200 seg</td>
              <td><img title="Baya Caquic"></td>
              <td><img alt="Calabaza Suculenta" src="pokemonsleep/objetos/cooking_food_13.png"><img alt="Cacao Relajante" src="pokemonsleep/objetos/cooking_food_8.png"></td>
          </tr>
        </table>
        """
        entries = parse_catalog_page(
            html, "https://www.pokexperto.net/index2.php?seccion=pokemonsleep/pokemon_disfraz"
        )
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["pokemon"], "Eevee")
        self.assertEqual(entries[0]["variant"], "Halloween 2026")
        self.assertEqual(entries[0]["pokedex"], "133")
        self.assertEqual(entries[0]["base_frequency"], "3200")
        self.assertEqual(entries[0]["possible_ingredients"], [
            "Calabaza Suculenta",
            "Cacao Relajante",
        ])
        self.assertEqual(
            entries[0]["pokemon_image_url"],
            "https://www.pokexperto.net/pokemonsleep/pokemon/face/eevee-disfraz.png",
        )
        self.assertEqual(
            entries[0]["ingredient_image_urls"]["Calabaza Suculenta"],
            "https://www.pokexperto.net/pokemonsleep/objetos/cooking_food_13.png",
        )
        self.assertTrue(entries[0]["source_url"].endswith("#halloween2026"))

    def test_catalog_image_sync_downloads_and_caches_local_assets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_root = Path(temp_dir) / "images"
            image_urls = {
                "pokedex": "25",
                "pokemon": "Pikachu",
                "variant": "Capitán",
                "pokemon_image_url": (
                    "https://www.pokexperto.net/pokemonsleep/pokemon/face/pikachu.png"
                ),
                "shiny_image_url": (
                    "https://www.pokexperto.net/pokemonsleep/pokemon/img/pikachu_shiny.png"
                ),
                "ingredient_image_urls": {
                    "Miel": (
                        "https://www.pokexperto.net/pokemonsleep/objetos/cooking_food_9_2.png"
                    )
                },
            }

            class FakeResponse:
                headers = {"Content-Type": "image/png"}
                content = b"\x89PNG\r\n\x1a\nimage"

                def __init__(self, url):
                    self.url = url

                def raise_for_status(self):
                    return None

            class FakeSession:
                def __init__(self):
                    self.urls = []

                def get(self, url, **kwargs):
                    self.urls.append(url)
                    return FakeResponse(url)

            session = FakeSession()
            downloaded, failures = download_catalog_images(
                [image_urls], image_root, session
            )
            self.assertEqual(downloaded, 7)
            self.assertEqual(failures, [])
            self.assertTrue(
                (image_root / "pokemon" / "0025-pikachu-capitan.png").is_file()
            )
            self.assertTrue(
                (image_root / "pokemon" / "0025-pikachu-capitan-shiny.png").is_file()
            )
            self.assertTrue((image_root / "ingredients" / "miel.png").is_file())
            self.assertTrue((image_root / "ribbons" / "ribbon-4.png").is_file())

            downloaded_again, failures_again = download_catalog_images(
                [image_urls], image_root, session
            )
            self.assertEqual(downloaded_again, 0)
            self.assertEqual(failures_again, [])
            self.assertEqual(len(session.urls), 7)

    def test_parser_splits_variant_embedded_in_pokemon_link(self):
        html = """
        <table>
          <tr><th>Nº</th><th>Pokémon</th><th>Imagen</th><th>Tipo</th>
              <th>Clase de Sueño</th><th>Especialidad</th><th>Frecuencia</th>
              <th>Baya</th><th>Ingredientes</th></tr>
          <tr><th>0025</th>
              <th><a href="?seccion=pokemonsleep/pokemon&n=pikachu">Pikachu (Capitan)</a></th>
              <td></td><td><img title="Eléctrico"></td><td>Sueño Ligero</td>
              <td>Bayas</td><td>2500 seg</td><td><img title="Baya Ziuela"></td><td></td>
          </tr>
        </table>
        """
        entries = parse_catalog_page(
            html, "https://www.pokexperto.net/index2.php?seccion=pokemonsleep/dormidex"
        )
        self.assertEqual(entries[0]["pokemon"], "Pikachu")
        self.assertEqual(entries[0]["variant"], "Capitan")

    def test_catalog_match_handles_regional_costume_and_legacy_names(self):
        entries = [
            {"pokedex": "25", "pokemon": "Pikachu", "variant": "Capitán"},
            {"pokedex": "25", "pokemon": "Pikachu", "variant": "con gorro de dormir"},
            {"pokedex": "37", "pokemon": "Vulpix de Alola", "variant": ""},
            {"pokedex": "133", "pokemon": "Eevee", "variant": "Halloween 2025"},
        ]
        self.assertEqual(
            find_catalog_match("25", "Pikachu (Capitan)", "", entries),
            entries[0],
        )
        self.assertEqual(
            find_catalog_match("25", "Pikachu", "Gorro de dormir", entries),
            entries[1],
        )
        self.assertEqual(
            find_catalog_match("37", "Vulpix (Alola)", "", entries),
            entries[2],
        )
        self.assertEqual(
            find_catalog_match("133", "Eevee (Halloween)", "", entries),
            entries[3],
        )

    def test_level_frequency_uses_spreadsheet_formula_and_rejects_bad_values(self):
        self.assertEqual(calculate_level_frequency("4400", "1"), "4400")
        self.assertEqual(calculate_level_frequency("4400", "50"), "3967")
        self.assertEqual(calculate_level_frequency("4400", "100"), "3525")
        self.assertEqual(calculate_level_frequency("2600", "10"), "2553")
        self.assertEqual(
            calculate_level_frequency("0h 52m 43s", "14"),
            "3080",
        )
        self.assertEqual(calculate_level_frequency("???", "50"), "")
        self.assertEqual(calculate_level_frequency("4400", "0"), "")
        self.assertEqual(
            calculate_level_frequency("4400", "19", nature="Ingenua"), "4241"
        )

    def test_frequency_applies_only_sheet_nature_and_speed_skill_factors(self):
        self.assertEqual(
            calculate_level_frequency("4400", "1", nature="Alegre"), "4400"
        )
        self.assertEqual(
            calculate_level_frequency("4400", "1", nature="Audaz"), "3960"
        )
        self.assertEqual(
            calculate_level_frequency("4400", "1", nature="Firme"), "3960"
        )
        self.assertEqual(
            calculate_level_frequency(
                "4400", "1", subskills=["Velocidad Ayuda S"]
            ),
            "4092",
        )
        self.assertEqual(
            calculate_level_frequency(
                "4400", "1", subskills=["Velocidad Ayuda M"]
            ),
            "3784",
        )
        self.assertEqual(
            calculate_level_frequency(
                "4400", "1", nature="Alegre", nature_neutralized=True
            ),
            "4400",
        )

    def test_only_unlocked_speed_subskills_affect_frequency(self):
        entry = {
            "frequency": "4400",
            "level": "24",
            "nature": "",
            "ribbon_level": "0",
            "evolutions_remaining": "0",
            "subskill_10": "Velocidad Ayuda S",
            "subskill_25": "Velocidad Ayuda M",
            "subskill_50": "",
            "subskill_70": "",
            "subskill_80": "",
        }
        self.assertEqual(inventory_frequency_estimate(entry), "3903")
        entry["level"] = "25"
        self.assertEqual(inventory_frequency_estimate(entry), "3350")
        entry["level"] = "69"
        entry["subskill_70"] = "Velocidad Ayuda M"
        self.assertEqual(inventory_frequency_estimate(entry), "3039")
        entry["level"] = "70"
        self.assertEqual(inventory_frequency_estimate(entry), "2607")

    def test_evolution_parser_handles_linear_branching_and_single_species(self):
        def page(rows):
            return f"""
            <table><tr><th>Línea Evolutiva</th></tr>{rows}</table>
            """

        def link(number, name):
            return (
                f'<a href="?seccion=nds/nationaldex/pkmn&amp;pk={number}">'
                f"{number:04d} {name}</a>"
            )

        bulbasaur_html = page(
            f"<tr><td>{link(1, 'Bulbasaur')} »» {link(2, 'Ivysaur')} "
            f"»» {link(3, 'Venusaur')}</td></tr>"
        )
        eevee_html = page(
            f"<tr><td>{link(133, 'Eevee')} »» {link(196, 'Espeon')}</td></tr>"
            f"<tr><td>{link(133, 'Eevee')} »» {link(197, 'Umbreon')}</td></tr>"
        )
        mimikyu_html = page(
            f"<tr><td>{link(778, 'Mimikyu')} »» »»</td></tr>"
        )
        self.assertEqual(parse_evolutions_remaining(bulbasaur_html, "1"), 2)
        self.assertEqual(parse_evolutions_remaining(bulbasaur_html, "2"), 1)
        self.assertEqual(parse_evolutions_remaining(eevee_html, "133"), 1)
        self.assertEqual(parse_evolutions(eevee_html, "133"), [196, 197])
        self.assertEqual(parse_evolutions_remaining(mimikyu_html, "778"), 0)
        self.assertFalse(parse_has_prevolution(bulbasaur_html, "1"))
        self.assertTrue(parse_has_prevolution(bulbasaur_html, "2"))
        self.assertIsNone(parse_has_prevolution("<html></html>", "1"))


class PokexpertoRecipeTests(unittest.TestCase):
    def test_parser_reads_all_categories_and_skips_mixed_dishes(self):
        category_rows = []
        for category, recipe_id, name in (
            ("Curris", "Curry_Apple", "Curri de Manzana Selecta"),
            ("Ensaladas", "Salad_Apple", "Ensalada de Manzana Selecta"),
            ("Postres", "Dessert_Apple", "Zumo de Manzana Selecta"),
        ):
            category_rows.append(
                f"""
                <h4>Listado de {category}:</h4>
                <table>
                  <tr><th>Receta</th><th>Nombre</th><th>Inglés</th>
                      <th>Ingredientes</th><th>Poder</th></tr>
                  <tr><td></td><th><a href="?plato=Curri_Mixto">Curri Mixto</a></th>
                      <th>Mixed Curry</th><td>Combinación insuficiente.</td><td>0</td></tr>
                  <tr><td><img src="pokemonsleep/objetos/cooking_food_1001_1.png"></td>
                      <th><a href="?plato={recipe_id}">{name}</a></th>
                      <th>English name</th>
                      <td>Tamaño Puchero: 7
                        <a href="?food=manzana"><img></a> x7
                      </td><td>748</td></tr>
                </table>
                """
            )
        recipes = parse_recipe_catalog_page("".join(category_rows))
        self.assertEqual(len(recipes), 3)
        self.assertEqual(
            {recipe["category"] for recipe in recipes},
            {"Curris", "Ensaladas", "Postres"},
        )
        self.assertTrue(all(recipe["pot_size"] == 7 for recipe in recipes))
        self.assertTrue(
            all(
                recipe["ingredients"][0]["name"] == "Manzana Selecta"
                and recipe["ingredients"][0]["quantity"] == 7
                for recipe in recipes
            )
        )
        self.assertTrue(
            all(
                recipe["recipe_image_url"].endswith(
                    "/pokemonsleep/objetos/cooking_food_1001_1.png"
                )
                for recipe in recipes
            )
        )


if __name__ == "__main__":
    unittest.main()
