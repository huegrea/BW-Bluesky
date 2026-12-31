#!/usr/bin/env python3
"""Post de doordeweekse updates van Boekestijn en De Wijk op Bluesky.

Gebruikt alleen de standaardbibliotheek van Python.

  python post_afleveringen.py --dry-run   laat zien wat er gepost zou worden
  python post_afleveringen.py             post echt (BSKY_HANDLE en BSKY_APP_PASSWORD nodig)
"""

import argparse
import html
import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FEED_URL = "https://omny.fm/shows/boekestijn-en-de-wijk/playlists/podcast.rss"
BNR_PAGINA = "https://www.bnr.nl/podcast/boekestijn-en-de-wijk"
SERVICE = "https://bsky.social"
STATE_FILE = Path(__file__).with_name("geposte_afleveringen.json")

# Wat er gepost wordt: afleveringen op deze dagen, met een regel van drie subkopjes.
# 0 = maandag, 1 = dinsdag, 2 = woensdag, 3 = donderdag, 4 = vrijdag
DAGEN = {0, 1, 2, 3, 4}
AANTAL_SUBKOPJES = 3
VERMELDINGEN = ["ajboekestijn.bsky.social", "robdewijk.bsky.social"]

MAX_TEKENS = 300
MAX_PAD_TEKENS = 13
MAX_THUMB_BYTES = 1_000_000
# Vangnetten tegen een stortvloed aan posts als de feed ooit verandert.
MAX_POSTS_PER_RUN = 3
MAX_LEEFTIJD = timedelta(days=7)
# Zolang wachten we tot een aflevering op bnr.nl staat; daarna gebruiken we de link uit
# de feed. Is bnr.nl helemaal niet te lezen, dan heeft wachten geen zin.
WACHT_OP_BNR = timedelta(hours=3)

TIJDZONE = ZoneInfo("Europe/Amsterdam")
DAGNAMEN = "maandag dinsdag woensdag donderdag vrijdag zaterdag zondag".split()
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def http(url, data=None, headers=None):
    request = urllib.request.Request(
        url, data=data, headers={"User-Agent": "podcast-naar-bluesky/1.0", **(headers or {})}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read(), response.headers


# --- Feed -----------------------------------------------------------------


def schoon(tekst):
    return " ".join((tekst or "").split())


def samenvatting(beschrijving):
    """Eerste alinea van de beschrijving (de onderwerpen), zonder HTML."""
    for alinea in re.split(r"</p>|<br\s*/?>|<hr\s*/?>", beschrijving or "", flags=re.I):
        tekst = schoon(html.unescape(re.sub(r"<[^>]+>", " ", alinea)))
        if tekst:
            return tekst
    return ""


def lees_feed(xml_bytes):
    """Geeft de afleveringen terug, nieuwste eerst."""
    kanaal = ET.fromstring(xml_bytes).find("channel")
    if kanaal is None:
        raise ValueError("Dit is geen RSS-feed: <channel> ontbreekt.")
    kanaal_beeld = kanaal.find(f"{ITUNES}image")
    afleveringen = []
    for item in kanaal.findall("item"):
        link = schoon(item.findtext("link"))
        titel = schoon(item.findtext("title"))
        datum = schoon(item.findtext("pubDate"))
        if not (link and titel and datum):
            continue
        beeld = item.find(f"{ITUNES}image")
        if beeld is None:
            beeld = kanaal_beeld
        gepubliceerd = parsedate_to_datetime(datum)
        if gepubliceerd.tzinfo is None:
            gepubliceerd = gepubliceerd.replace(tzinfo=timezone.utc)
        afleveringen.append(
            {
                "id": schoon(item.findtext("guid")) or link,
                "titel": titel,
                "link": link,
                "datum": gepubliceerd,
                "samenvatting": samenvatting(item.findtext("description")),
                "beelden": [beeld.get("href")] if beeld is not None else [],
            }
        )
    if not afleveringen:
        raise ValueError("De feed bevat geen afleveringen.")
    return sorted(afleveringen, key=lambda a: a["datum"], reverse=True)


# --- Posttekst ------------------------------------------------------------


def kort_in(tekst, maximum):
    if len(tekst) <= maximum:
        return tekst
    ingekort = tekst[: maximum - 1]
    if " " in ingekort:
        ingekort = ingekort.rsplit(" ", 1)[0]
    return ingekort.rstrip(" ,;:|-") + "…"


def kort_titel_in(titel, maximum):
    """Zoveel hele onderwerpen (gescheiden door " | ") als er passen."""
    onderwerpen = [o.strip() for o in titel.split("|") if o.strip()]
    resultaat = ""
    for onderwerp in onderwerpen:
        kandidaat = f"{resultaat} | {onderwerp}" if resultaat else onderwerp
        if len(kandidaat) > maximum:
            break
        resultaat = kandidaat
    return resultaat or kort_in(onderwerpen[0] if onderwerpen else titel, maximum)


def maak_tekst(aflevering, dids=None):
    """Geeft (tekst, facets). Facets maken de handles en de link aanklikbaar."""
    link = aflevering["link"]
    delen = urllib.parse.urlsplit(link)
    pad = delen.path if len(delen.path) <= MAX_PAD_TEKENS else delen.path[:MAX_PAD_TEKENS] + "..."
    zichtbaar = delen.netloc + pad
    vermeldingen = " ".join(f"@{h}" for h in VERMELDINGEN)
    ruimte = MAX_TEKENS - len(vermeldingen) - len(zichtbaar) - 2
    tekst = kort_titel_in(aflevering["samenvatting"], ruimte) + "\n"
    facets = []

    def voeg_toe(stuk, kenmerk):
        nonlocal tekst
        # Bluesky telt posities in UTF-8-bytes, niet in tekens.
        start = len(tekst.encode("utf-8"))
        tekst += stuk
        if kenmerk:
            index = {"byteStart": start, "byteEnd": len(tekst.encode("utf-8"))}
            facets.append({"index": index, "features": [kenmerk]})

    for nummer, handle in enumerate(VERMELDINGEN):
        if nummer:
            tekst += " "
        did = (dids or {}).get(handle)
        voeg_toe(f"@{handle}", did and {"$type": "app.bsky.richtext.facet#mention", "did": did})
    tekst += "\n"
    voeg_toe(zichtbaar, {"$type": "app.bsky.richtext.facet#link", "uri": link})
    return tekst, facets


# --- Selectie -------------------------------------------------------------


def dag(aflevering):
    return aflevering["datum"].astimezone(TIJDZONE).weekday()


def heeft_subkopjes(aflevering):
    onderwerpen = [o for o in aflevering["samenvatting"].split("|") if o.strip()]
    return len(onderwerpen) >= AANTAL_SUBKOPJES


def oordeel(aflevering):
    """Waarom een aflevering niet gepost wordt, of None als dat wel moet."""
    if dag(aflevering) not in DAGEN:
        return f"{DAGNAMEN[dag(aflevering)]} staat uit"
    if not heeft_subkopjes(aflevering):
        return "geen drie subkopjes"
    return None


# --- Pagina op bnr.nl -----------------------------------------------------


def slug(titel):
    kaal = unicodedata.normalize("NFKD", titel).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", kaal)).strip("-")


def haal_tekst(url):
    """De HTML van een pagina, of een lege tekst als dat niet lukt."""
    try:
        return http(url)[0].decode("utf-8", "replace")
    except OSError as fout:
        print(f"Let op: {url} is niet te lezen ({fout}).")
        return ""


def zoek_bnr_link(aflevering, overzicht):
    """Zoekt de aflevering op de overzichtspagina van BNR, op titel."""
    zoek = {slug(aflevering["titel"]), aflevering["link"].rstrip("/").rsplit("/", 1)[-1]}
    paden = re.findall(r"/podcast/boekestijn-en-de-wijk/\d+/[a-z0-9-]+", overzicht.replace("\\/", "/"))
    for pad in paden:
        if pad.rsplit("/", 1)[-1] in zoek:
            return "https://www.bnr.nl" + pad
    return None


def zoek_deelbeeld(pagina):
    """Het plaatje dat BNR zelf voor linkkaarten opgeeft."""
    for tag in re.findall(r"<meta\b[^>]*>", pagina, flags=re.I):
        if re.search(r"""property=["']og:image["']""", tag, flags=re.I):
            inhoud = re.search(r"""content=["'](https://[^"']+)["']""", tag, flags=re.I)
            if inhoud:
                return html.unescape(inhoud.group(1))
    return None


def met_bnr_gegevens(aflevering, overzicht):
    """Vervangt de feedlink door de BNR-pagina, als die gevonden is."""
    link = zoek_bnr_link(aflevering, overzicht)
    if not link:
        return aflevering
    beeld = zoek_deelbeeld(haal_tekst(link))
    return {**aflevering, "link": link, "beelden": [beeld, *aflevering["beelden"]]}


def kale_link(link):
    delen = urllib.parse.urlsplit(link)
    return delen.netloc.removeprefix("www.") + delen.path.rstrip("/")


# --- Bluesky --------------------------------------------------------------


def zoek_dids():
    """Vaste id's van de vermelde accounts; zonder id blijft de handle gewone tekst."""
    dids = {}
    for handle in VERMELDINGEN:
        try:
            body, _ = http(f"{SERVICE}/xrpc/com.atproto.identity.resolveHandle?handle={handle}")
            dids[handle] = json.loads(body)["did"]
        except (OSError, ValueError, KeyError) as fout:
            print(f"Let op: @{handle} niet gevonden ({fout}).")
    return dids


class Bluesky:
    def __init__(self, handle, wachtwoord):
        handle = handle.strip().lstrip("@")
        sessie = self._post_json(
            "com.atproto.server.createSession",
            {"identifier": handle, "password": wachtwoord.strip()},
        )
        self.did = sessie["did"]
        self.auth = {"Authorization": f"Bearer {sessie['accessJwt']}"}

    def _post_json(self, methode, inhoud, headers=None):
        body, _ = http(
            f"{SERVICE}/xrpc/{methode}",
            data=json.dumps(inhoud).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        return json.loads(body)

    def recent_gedeelde_links(self):
        """Links in de laatste 100 posts, zodat een aflevering nooit dubbel komt."""
        body, _ = http(
            f"{SERVICE}/xrpc/com.atproto.repo.listRecords"
            f"?repo={self.did}&collection=app.bsky.feed.post&limit=100",
            headers=self.auth,
        )
        links = set()
        for record in json.loads(body).get("records", []):
            post = record.get("value", {})
            links.add(post.get("embed", {}).get("external", {}).get("uri"))
            for facet in post.get("facets", []):
                links.update(f.get("uri") for f in facet.get("features", []))
        return {kale_link(link) for link in links if link}

    def upload_beeld(self, beelden):
        """Uploadt het eerste bruikbare plaatje; zonder plaatje gaat de post ook door."""
        kandidaten = []
        for url in filter(None, beelden):
            kandidaten.append(url)
            if "size=Large" in url:
                kandidaten.append(url.replace("size=Large", "size=Medium"))
        for kandidaat in kandidaten:
            try:
                beeld, headers = http(kandidaat)
                if len(beeld) > MAX_THUMB_BYTES:
                    continue
                body, _ = http(
                    f"{SERVICE}/xrpc/com.atproto.repo.uploadBlob",
                    data=beeld,
                    headers={"Content-Type": headers.get_content_type(), **self.auth},
                )
                return json.loads(body)["blob"]
            except (OSError, ValueError, KeyError) as fout:
                print(f"Let op: plaatje overgeslagen ({fout}).")
        return None

    def plaats(self, aflevering, dids):
        tekst, facets = maak_tekst(aflevering, dids)
        kaart = {
            "uri": aflevering["link"],
            "title": f"{aflevering['titel']} | BNR Nieuwsradio",
            "description": kort_in(aflevering["samenvatting"], 300),
        }
        thumb = self.upload_beeld(aflevering["beelden"])
        if thumb:
            kaart["thumb"] = thumb
        self._post_json(
            "com.atproto.repo.createRecord",
            {
                "repo": self.did,
                "collection": "app.bsky.feed.post",
                "record": {
                    "$type": "app.bsky.feed.post",
                    "text": tekst,
                    "facets": facets,
                    "langs": ["nl"],
                    "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "embed": {"$type": "app.bsky.embed.external", "external": kaart},
                },
            },
            headers=self.auth,
        )


# --- Geheugen -------------------------------------------------------------


def lees_gezien():
    """Ids van bekende afleveringen, of None als het script nog nooit draaide."""
    if not STATE_FILE.exists():
        return None
    return set(json.loads(STATE_FILE.read_text(encoding="utf-8"))["gezien"])


def bewaar_gezien(gezien):
    STATE_FILE.write_text(json.dumps({"gezien": sorted(gezien)}, indent=1) + "\n", encoding="utf-8")


# --- Hoofdprogramma -------------------------------------------------------


def proefdraaien(afleveringen, gezien, handle, wachtwoord):
    print("PROEFDRAAIEN: er wordt niets gepost en niets onthouden.\n")
    if gezien is None:
        print("Eerste keer: een echte run onthoudt alleen welke afleveringen er al zijn.\n")
    print("De nieuwste afleveringen en wat het programma ermee zou doen:")
    for aflevering in afleveringen[:7]:
        reden = oordeel(aflevering)
        moment = aflevering["datum"].astimezone(TIJDZONE).strftime("%d-%m")
        print(f"  {DAGNAMEN[dag(aflevering)]} {moment}  {aflevering['titel']}: ", end="")
        print(f"niet posten ({reden})" if reden else "posten")

    voorbeeld = next((a for a in afleveringen if not oordeel(a)), None)
    if voorbeeld:
        voorbeeld = met_bnr_gegevens(voorbeeld, haal_tekst(BNR_PAGINA))
        tekst, facets = maak_tekst(voorbeeld, zoek_dids())
        print(f"\n--- Voorbeeldpost ({len(tekst)} tekens) ---\n{tekst}\n")
        print(f"[Linkkaart] {voorbeeld['titel']} | BNR Nieuwsradio\n            {voorbeeld['link']}")
        print(f"[Aanklikbaar] {len(facets)} van {len(VERMELDINGEN) + 1} (handles en link)\n---")

    if handle and wachtwoord:
        Bluesky(handle, wachtwoord)
        print("\nInloggen op Bluesky is gelukt.")
    else:
        print("\nBSKY_HANDLE of BSKY_APP_PASSWORD is nog niet ingesteld; inloggen is niet getest.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="niets posten, alleen laten zien")
    args = parser.parse_args(argv)

    handle = os.environ.get("BSKY_HANDLE", "")
    wachtwoord = os.environ.get("BSKY_APP_PASSWORD", "")

    if not args.dry_run and not (handle and wachtwoord):
        print("BSKY_HANDLE en BSKY_APP_PASSWORD zijn nog niet ingesteld. Er is niets gedaan.")
        return 0

    afleveringen = lees_feed(http(FEED_URL)[0])
    gezien = lees_gezien()

    if args.dry_run:
        proefdraaien(afleveringen, gezien, handle, wachtwoord)
        return 0

    bluesky = Bluesky(handle, wachtwoord)

    if gezien is None:
        bewaar_gezien({a["id"] for a in afleveringen})
        print(f"Eerste keer: {len(afleveringen)} afleveringen gemarkeerd als gezien, niets gepost.")
        return 0

    nieuw = [a for a in reversed(afleveringen) if a["id"] not in gezien]
    if not nieuw:
        print("Geen nieuwe afleveringen.")
        return 0

    al_gedeeld = bluesky.recent_gedeelde_links()
    overzicht = haal_tekst(BNR_PAGINA)
    dids = zoek_dids()
    nu = datetime.now(timezone.utc)
    geplaatst = 0
    for origineel in nieuw:
        titel = origineel["titel"]
        if origineel["datum"] < nu - MAX_LEEFTIJD:
            print(f"Overgeslagen (ouder dan {MAX_LEEFTIJD.days} dagen): {titel}")
        elif dag(origineel) not in DAGEN:
            print(f"Overgeslagen ({oordeel(origineel)}): {titel}")
        elif not heeft_subkopjes(origineel):
            # Niet onthouden: misschien worden de subkopjes later nog toegevoegd.
            print(f"Niet gepost (geen drie subkopjes): {titel}")
            continue
        else:
            aflevering = met_bnr_gegevens(origineel, overzicht)
            if {kale_link(origineel["link"]), kale_link(aflevering["link"])} & al_gedeeld:
                print(f"Overgeslagen (staat al op Bluesky): {titel}")
            elif geplaatst >= MAX_POSTS_PER_RUN:
                print(f"Wacht tot de volgende run: {titel}")
                continue
            elif overzicht and aflevering is origineel and origineel["datum"] > nu - WACHT_OP_BNR:
                print(f"Wacht op de pagina op bnr.nl: {titel}")
                continue
            else:
                bluesky.plaats(aflevering, dids)
                geplaatst += 1
                print(f"Gepost: {titel}")
        gezien.add(origineel["id"])
        # Na elke post bewaren, zodat een latere fout geen dubbele post oplevert.
        bewaar_gezien(gezien)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as fout:
        details = fout.read().decode("utf-8", "replace")[:500]
        if fout.code == 401:
            print("Inloggen op Bluesky is mislukt. Controleer BSKY_HANDLE en BSKY_APP_PASSWORD.")
        sys.exit(f"Fout {fout.code} van {fout.url}: {details}")
    except urllib.error.URLError as fout:
        sys.exit(f"Geen verbinding: {fout.reason}")
