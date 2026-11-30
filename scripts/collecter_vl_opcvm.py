"""Archive the last two dated NAVs published for each supported fund."""
import json
import math
import re
import unicodedata
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen

ARCHIVE = Path("vl-opcvm.json")
FUNDS = {
    "ATTIJARI ACTIONS": "attijari-actions-75",
    "ATTIJARI AL MOUCHARAKA": "attijari-al-moucharaka-76",
    "ATTIJARI DIVIDEND FUND": "attijari-dividend-fund-79",
    "WG LOW VOLATILITY FACTOR FUND": "wg-low-volatility-factor-fund-613",
}


def read_nav(html, name, today):
    text = unicodedata.normalize("NFC", html.replace(r'\"', '"'))
    label = re.escape("Évolution de la valeur liquidative — " + name)
    matches = re.findall(
        rf'"points":(\[\{{[^\[\]]*\}}\]),"defaultRange":"[^"]+","label":"{label}"',
        text,
    )
    if len(set(matches)) != 1:
        raise ValueError(f"Graphique VL introuvable ou ambigu pour {name}")
    points = {}
    for point in json.loads(matches[0]):
        day = date.fromisoformat(point["date"])
        value = point["value"]
        if day <= today and isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            points[day.isoformat()] = value
    if len(points) < 2:
        raise ValueError(f"Historique VL incomplet pour {name}")
    return dict(sorted(points.items())[-2:])


def main():
    archive = json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {}
    failures = []
    for name, slug in FUNDS.items():
        source = f"https://opcvm.ma/fonds/{slug}/"
        try:
            request = Request(source, headers={"User-Agent": "MonPortfolio/1.0"})
            with urlopen(request, timeout=18) as response:
                points = read_nav(response.read(4_000_000).decode(), name, date.today())
        except (OSError, ValueError) as error:
            failures.append(name)
            print(f"{name}: {error}", flush=True)
            continue
        history = {**archive.get(name, {}).get("values", {}), **points}
        archive[name] = {"source": source, "values": dict(sorted(history.items())[-90:])}
        print(f"{name}: {max(points)}", flush=True)
    if len(failures) == len(FUNDS):
        raise SystemExit("Aucune VL n’a pu être collectée.")
    ARCHIVE.write_text(json.dumps(archive, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
