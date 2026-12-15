import datetime
import json
import os
import re
import unicodedata
import requests
from bs4 import BeautifulSoup

OUTPUT_FILE = "program.json"

DAY_KEYS = ["pondeli", "utery", "streda", "ctvrtek", "patek", "sobota", "nedele"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "cs-CZ,cs;q=0.9,en;q=0.8",
}


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def slugify(text: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", strip_accents(text)).strip("_")
    return clean[:32] or "film"


def build_aliases(title: str) -> list[str]:
    norm = strip_accents(title)
    aliases = {norm}
    # Hlavní část před dvojtečkou (např. "Duna: Část třetí" -> "duna")
    if ":" in norm:
        main_part = norm.split(":", 1)[0].strip()
        if len(main_part) >= 3:
            aliases.add(main_part)
    # Delší klíčová slova z názvu
    for word in re.findall(r"[a-z0-9]{4,}", norm):
        if word not in {"film", "filmu", "cast", "treti", "druhy", "novy", "velky"}:
            aliases.add(word)
    return sorted(aliases)


def map_cinema_key(raw_name: str) -> str | None:
    norm = strip_accents(raw_name)
    if "spalicek" in norm:
        return "spalicek"
    if "olympia" in norm:
        return "olympia"
    if "art" in norm:
        return "art"
    return None


def scrape_csfd_brno() -> tuple[dict, list]:
    """Stáhne aktuální program kin v Brně z ČSFD."""
    url = "https://www.csfd.cz/kino/1-brno/"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    today = datetime.date.today()

    movies_map = {}
    screenings = []

    # Iterace přes sekce jednotlivých kin na stránce Brna
    for section in soup.select("section.box, div.cinema-box"):
        header_el = section.select_one("h2, h3, .box-header")
        if not header_el:
            continue
        cinema_key = map_cinema_key(header_el.get_text(" ", strip=True))
        if not cinema_key:
            continue

        # Hledání dnů / dat v rámci kina
        current_day_key = DAY_KEYS[today.weekday()]
        for el in section.find_all(["h3", "h4", "tr", "div"]):
            txt = el.get_text(" ", strip=True)

            # Detekce data ve formátu DD.MM. (např. "16.12.")
            date_match = re.search(r"\b(\d{1,2})\.(\d{1,2})\.", txt)
            if date_match and el.name in ("h3", "h4", "div") and len(txt) < 40:
                d, m = int(date_match.group(1)), int(date_match.group(2))
                try:
                    parsed_date = datetime.date(today.year, m, d)
                    if (parsed_date - today).days < -30:
                        parsed_date = datetime.date(today.year + 1, m, d)
                    current_day_key = DAY_KEYS[parsed_date.weekday()]
                except ValueError:
                    pass

            # Řádek s filmem a časy promítání
            film_link = el.select_one("a[href*='/film/']")
            times = re.findall(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", txt)
            if film_link and times:
                title = film_link.get_text(strip=True)
                if not title:
                    continue
                movie_id = slugify(title)

                if movie_id not in movies_map:
                    movies_map[movie_id] = {
                        "id": movie_id,
                        "title": title,
                        "aliases": build_aliases(title),
                        "genres": ["novinka"],
                        "genreDisplay": "Aktuální program",
                        "duration": "120 min",
                        "rating": "12+",
                    }

                fmt = "2D Dabing" if "dab" in strip_accents(txt) else "2D Titulky"
                if "imax" in strip_accents(txt):
                    fmt = "IMAX Titulky"

                for h, m_str in times:
                    hhmm = f"{int(h):02d}:{m_str}"
                    screenings.append({
                        "movieId": movie_id,
                        "cinemaKey": cinema_key,
                        "days": [current_day_key],
                        "time": hhmm,
                        "format": fmt,
                    })

    # Sloučení stejných projekcí napříč více dny
    merged = {}
    for s in screenings:
        key = (s["movieId"], s["cinemaKey"], s["time"], s["format"])
        if key not in merged:
            merged[key] = s
        else:
            for d in s["days"]:
                if d not in merged[key]["days"]:
                    merged[key]["days"].append(d)

    return movies_map, list(merged.values())


def main():
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    today_str = datetime.date.today().strftime("%-d. %-m. %Y") if os.name != "nt" else datetime.date.today().strftime("%d.%m.%Y")

    movies_list = []
    screenings_list = []

    try:
        movies_map, screenings_list = scrape_csfd_brno()
        movies_list = list(movies_map.values())
    except Exception as exc:
        print(f"Varování při stahování programu: {exc}")

    # Pokud se nepodařilo stáhnout nové záznamy, zachováme existující databázi
    if not movies_list or not screenings_list:
        if os.path.exists(OUTPUT_FILE):
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                existing = json.load(f)
            existing["updatedAt"] = now_iso
            existing["dateStr"] = today_str
            with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
                json.dump(existing, f, ensure_ascii=False, indent=2)
            print("Zachována stávající databáze program.json (aktualizováno razítko).")
            return

    payload = {
        "updatedAt": now_iso,
        "dateStr": today_str,
        "movies": movies_list,
        "screenings": screenings_list,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Uloženo {len(movies_list)} filmů a {len(screenings_list)} projekcí do {OUTPUT_FILE}.")


if __name__ == "__main__":
    main()
