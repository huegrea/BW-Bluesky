#!/usr/bin/env python3
"""Post nieuwe afleveringen van Boekestijn en De Wijk op Bluesky.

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
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

FEED_URL = "https://omny.fm/shows/boekestijn-en-de-wijk/playlists/podcast.rss"
SERVICE = "https://bsky.social"
STATE_FILE = Path(__file__).with_name("geposte_afleveringen.json")

MAX_TEKENS = 300
MAX_LINK_TEKENS = 60
MAX_THUMB_BYTES = 1_000_000
# Vangnetten tegen een stortvloed aan posts als de feed ooit verandert.
MAX_POSTS_PER_RUN = 3
MAX_LEEFTIJD = timedelta(days=7)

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
                "beeld": beeld.get("href") if beeld is not None else None,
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


def maak_tekst(aflevering):
    """Geeft (tekst, facets). De facet maakt de link aanklikbaar."""
    link = aflevering["link"]
    zichtbaar = re.sub(r"^https?://(www\.)?", "", link)
    if len(zichtbaar) > MAX_LINK_TEKENS:
        zichtbaar = zichtbaar[: MAX_LINK_TEKENS - 1] + "…"
    voor, midden = "🎙️ Nieuw: ", "\n\nLuister: "
    ruimte = MAX_TEKENS - len(voor) - len(midden) - len(zichtbaar)
    begin = voor + kort_titel_in(aflevering["titel"], ruimte) + midden
    tekst = begin + zichtbaar
    # Bluesky telt posities in UTF-8-bytes, niet in tekens.
    start = len(begin.encode("utf-8"))
    facets = [
        {
            "index": {"byteStart": start, "byteEnd": start + len(zichtbaar.encode("utf-8"))},
            "features": [{"$type": "app.bsky.richtext.facet#link", "uri": link}],
        }
    ]
    return tekst, facets


# --- Bluesky --------------------------------------------------------------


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
        return links - {None}

    def upload_beeld(self, url):
        """Uploadt het plaatje voor de linkkaart; zonder plaatje gaat de post ook door."""
        if not url:
            return None
        kandidaten = [url]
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

    def plaats(self, aflevering):
        tekst, facets = maak_tekst(aflevering)
        kaart = {
            "uri": aflevering["link"],
            "title": aflevering["titel"],
            "description": kort_in(aflevering["samenvatting"], 300),
        }
        thumb = self.upload_beeld(aflevering["beeld"])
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


def toon(aflevering):
    tekst, _ = maak_tekst(aflevering)
    print(f"--- Voorbeeldpost ({len(tekst)} tekens) ---\n{tekst}\n")
    print(f"[Linkkaart] {aflevering['titel']}\n            {aflevering['samenvatting']}\n---")


def proefdraaien(afleveringen, gezien, handle, wachtwoord):
    print("PROEFDRAAIEN: er wordt niets gepost en niets onthouden.\n")
    nieuw = [a for a in afleveringen if gezien is not None and a["id"] not in gezien]
    if gezien is None:
        print("Eerste keer: bij een echte run worden alle huidige afleveringen alleen gemarkeerd.")
    print(f"Afleveringen in de feed: {len(afleveringen)}. Nieuw: {len(nieuw)}.")
    print("Zo ziet een post over de nieuwste aflevering eruit:\n")
    toon(afleveringen[0])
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
    grens = datetime.now(timezone.utc) - MAX_LEEFTIJD
    geplaatst = 0
    for aflevering in nieuw:
        if aflevering["datum"] < grens:
            print(f"Overgeslagen (ouder dan {MAX_LEEFTIJD.days} dagen): {aflevering['titel']}")
        elif aflevering["link"] in al_gedeeld:
            print(f"Overgeslagen (staat al op Bluesky): {aflevering['titel']}")
        elif geplaatst >= MAX_POSTS_PER_RUN:
            print(f"Wacht tot de volgende run: {aflevering['titel']}")
            continue
        else:
            bluesky.plaats(aflevering)
            geplaatst += 1
            print(f"Gepost: {aflevering['titel']}")
        gezien.add(aflevering["id"])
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
