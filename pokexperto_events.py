import re
from datetime import date, datetime
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup


EVENTS_URL = (
    "https://www.pokexperto.net/index2.php?seccion=pokemonsleep/eventos"
)
REQUEST_HEADERS = {"User-Agent": "PokemonSleepInventory/1.0"}


class EventCalendarSyncError(Exception):
    pass


def parse_event_calendar_page(html, page_url=EVENTS_URL):
    soup = BeautifulSoup(html, "html.parser")
    events = {}
    for link in soup.find_all("a", href=True):
        query = parse_qs(urlparse(link["href"]).query)
        if query.get("seccion") != ["pokemonsleep/evento"]:
            continue
        event_id = query.get("id", [""])[0].strip()
        row = link.find_parent("tr")
        if not event_id or row is None:
            continue

        cells = row.find_all(["td", "th"], recursive=False)
        if len(cells) < 5:
            continue
        name = link.get_text(" ", strip=True)
        category = cells[2].get_text(" ", strip=True)
        try:
            dates = [
                datetime.strptime(
                    re.sub(r"\s+", "", cell.get_text(" ", strip=True)),
                    "%d-%m-%Y",
                ).date()
                for cell in cells[3:5]
            ]
        except ValueError:
            continue
        if not name or not category or dates[0] > dates[1]:
            continue
        events[event_id] = {
            "event_id": event_id,
            "name": name,
            "category": category,
            "start_date": dates[0].isoformat(),
            "end_date": dates[1].isoformat(),
            "source_url": urljoin(page_url, link["href"]),
        }

    if not events:
        raise EventCalendarSyncError(
            "No se encontraron eventos válidos en el calendario de Pokéxperto."
        )
    return sorted(
        events.values(),
        key=lambda event: (event["start_date"], event["event_id"]),
    )


def active_events_on(events, current_date):
    return [
        event
        for event in events
        if date.fromisoformat(event["start_date"])
        <= current_date
        <= date.fromisoformat(event["end_date"])
    ]


def fetch_event_calendar_from_pokexperto(session=None):
    session = session or requests.Session()
    try:
        response = session.get(
            EVENTS_URL, headers=REQUEST_HEADERS, timeout=(3, 8)
        )
        response.raise_for_status()
    except requests.RequestException as error:
        raise EventCalendarSyncError(
            f"No se pudo consultar el calendario de Pokéxperto: {error}"
        ) from error
    try:
        return parse_event_calendar_page(response.text, response.url or EVENTS_URL)
    except (ValueError, TypeError) as error:
        raise EventCalendarSyncError(
            f"No se pudo interpretar el calendario de Pokéxperto: {error}"
        ) from error
