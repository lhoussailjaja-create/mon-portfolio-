"""Archive dated market closes from the Casablanca Stock Exchange bulletin."""
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

MASI_FILE = Path("clotures-masi.json")
STOCKS_FILE = Path("clotures-actions.json")
AMOUNT = r"\d+(?: \d{3})*,\d{2}"


def number(value):
    return float(value.replace(" ", "").replace(",", "."))


def parse_bulletin(document, day):
    document = document.replace("\xa0", " ").replace("\u202f", " ")
    if not re.search(r"Séance\s+du\s+" + re.escape(day.strftime("%d/%m/%Y")), document, re.I):
        raise ValueError("Date de séance introuvable")
    masi = set(re.findall(rf"^\s*MASI[ \t]+({AMOUNT})[ \t]+[+−-]?\d", document, re.M))
    if len(masi) != 1 or number(next(iter(masi))) <= 0:
        raise ValueError("Clôture MASI introuvable ou ambiguë")

    # The cash equity table puts the issuer, opening price, and closing price
    # immediately after the ISIN. Separate the fixed-width PDF columns first.
    stocks = {}
    for line in document.splitlines():
        row = re.search(rf"{AMOUNT}\s+MA[A-Z0-9]{{10}}\s+(\S.*)", line)
        if not row:
            continue
        columns = re.split(r"[ \t]{2,}|\t", row[1].strip())
        if len(columns) < 4 or not re.fullmatch(AMOUNT, columns[2]):
            continue
        if columns[1] not in ("-", "–", "—") and not re.fullmatch(AMOUNT, columns[1]):
            continue
        close = number(columns[2])
        if close > 0:
            stocks[columns[0]] = close
    if len(stocks) < 20:
        raise ValueError(f"Tableau des actions incomplet ({len(stocks)} cours)")
    return number(masi.pop()), stocks


def read_archive(path):
    return json.loads(path.read_text()) if path.exists() else {}


def main():
    closes = read_archive(MASI_FILE)
    stock_sessions = read_archive(STOCKS_FILE)
    today = datetime.now(ZoneInfo("Africa/Casablanca")).date()
    for offset in reversed(range(10)):
        day = today - timedelta(days=offset)
        key = day.isoformat()
        if day.weekday() >= 5 or (key in closes and key in stock_sessions):
            continue
        url = f"https://www.casablanca-bourse.com/sites/default/files/bulletins/{day:%Y-%m}/fr/BCFR_{day:%Y%m%d}.pdf"
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mon-Portfolio-MASI/1.0"}), timeout=20) as response:
                pdf = response.read(12_000_000)
        except HTTPError as error:
            if error.code in (404, 410):
                print(f"{key}: bulletin absent")
                continue
            raise
        if not pdf.startswith(b"%PDF-"):
            raise ValueError(f"{key}: le bulletin obtenu ne contient pas de PDF")
        document = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf,
                                  capture_output=True, check=True).stdout.decode()
        close, stocks = parse_bulletin(document, day)
        closes[key] = close
        stock_sessions[key] = stocks
        print(f"{key}: MASI et {len(stocks)} cours")
    archives = {MASI_FILE: closes, STOCKS_FILE: stock_sessions}
    for path, data in archives.items():
        path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
