import os
import sqlite3
import webbrowser
from pathlib import Path

from waitress import create_server


APP_DIR = Path(__file__).resolve().parent


def configure_user_database():
    local_app_data = Path(
        os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    )
    default_database = local_app_data / "PokemonSleepApp" / "inventory.sqlite3"
    database_path = Path(os.environ.get("POKEMON_SLEEP_DB", default_database))
    database_path.parent.mkdir(parents=True, exist_ok=True)

    legacy_database = APP_DIR / "data" / "inventory.sqlite3"
    if not database_path.exists() and legacy_database.is_file():
        source = sqlite3.connect(str(legacy_database), timeout=30)
        destination = sqlite3.connect(str(database_path), timeout=30)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()

    os.environ["POKEMON_SLEEP_DB"] = str(database_path)
    return database_path


def main():
    configure_user_database()

    from app import create_app

    server = create_server(
        create_app(),
        host="127.0.0.1",
        port=0,
        threads=8,
    )
    address = f"http://127.0.0.1:{server.effective_port}"
    print("Pokémon Sleep está en marcha.", flush=True)
    print(f"Abriendo {address}", flush=True)
    print("Deja esta ventana abierta mientras uses la aplicación.", flush=True)
    print("Para cerrarla, pulsa Ctrl+C.", flush=True)
    webbrowser.open(address)

    try:
        server.run()
    except KeyboardInterrupt:
        print("\nAplicación cerrada.")
    finally:
        server.close()


if __name__ == "__main__":
    main()
