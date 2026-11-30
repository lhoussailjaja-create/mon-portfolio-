"""Archive dated market closes from the Casablanca Stock Exchange bulletin."""
import json
import re
import ssl
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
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
    # The initial index summary contains the headline MASI, before the equity tables.
    masi = re.search(rf"^[ \t]*MASI[ \t]+({AMOUNT})(?=[ \t]|$)", document, re.M)
    if not masi or number(masi[1]) <= 0:
        lines = [line.strip() for line in document.splitlines() if "MASI" in line][:4]
        raise ValueError(f"Clôture MASI introuvable le {day} : {lines}")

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
        raise ValueError(f"Tableau des actions incomplet le {day} ({len(stocks)} cours)")
    return number(masi[1]), stocks


def verified_bourse_context():
    """Build a trusted chain if the bulletin server omits its issuer."""
    context = ssl.create_default_context()
    url = "https://www.casablanca-bourse.com/"
    try:
        with urlopen(url, context=context, timeout=15):
            return context
    except HTTPError:
        return context  # The TLS handshake succeeded.
    except URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise

    host = urlsplit(url).hostname
    handshake = subprocess.run(
        ["openssl", "s_client", "-connect", f"{host}:443", "-servername", host, "-showcerts"],
        input=b"", capture_output=True, timeout=15,
    )
    certificate = re.search(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
                            handshake.stdout, re.S)
    if not certificate:
        raise ValueError("Certificat public de la Bourse introuvable")
    metadata = subprocess.run(
        ["openssl", "x509", "-noout", "-issuer", "-ext", "authorityInfoAccess"],
        input=certificate[0], capture_output=True, check=True,
    ).stdout.decode()
    match = re.search(r"CA Issuers - URI:(\S+)", metadata)
    if not match:
        raise ValueError(f"Certificat émetteur introuvable : {metadata.splitlines()[0]}")
    issuer_url = match[1]
    issuer = urlsplit(issuer_url)
    trusted_domains = ("digicert.com", "sectigo.com", "globalsign.com",
                       "entrust.net", "usertrust.com", "comodoca.com", "letsencrypt.org",
                       "godaddy.com", "starfieldtech.com", "geotrust.com", "amazontrust.com")
    if not issuer.hostname or issuer.scheme not in ("http", "https") or not any(
        issuer.hostname == domain or issuer.hostname.endswith("." + domain)
        for domain in trusted_domains
    ):
        raise ValueError(f"Hôte du certificat émetteur non reconnu : {issuer.hostname}")

    raw_issuer = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--max-time", "15",
         "--max-filesize", "1048576", issuer_url], capture_output=True, check=True,
    ).stdout
    encoding = "PEM" if raw_issuer.startswith(b"-----BEGIN CERTIFICATE-----") else "DER"
    pem = subprocess.run(["openssl", "x509", "-inform", encoding, "-outform", "PEM"],
                         input=raw_issuer, capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory() as directory:
        intermediate = Path(directory) / "issuer.pem"
        intermediate.write_bytes(pem)
        subprocess.run(["openssl", "verify", str(intermediate)], check=True)
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cadata=pem.decode("ascii"))
    return context


def read_archive(path):
    return json.loads(path.read_text()) if path.exists() else {}


def main():
    closes = read_archive(MASI_FILE)
    stock_sessions = read_archive(STOCKS_FILE)
    today = datetime.now(ZoneInfo("Africa/Casablanca")).date()
    context = verified_bourse_context()
    for offset in reversed(range(10)):
        day = today - timedelta(days=offset)
        key = day.isoformat()
        if day.weekday() >= 5 or (key in closes and key in stock_sessions):
            continue
        url = f"https://www.casablanca-bourse.com/sites/default/files/bulletins/{day:%Y-%m}/fr/BCFR_{day:%Y%m%d}.pdf"
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mon-Portfolio-MASI/1.0"}), timeout=20, context=context) as response:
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
