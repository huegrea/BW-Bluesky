import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from urllib.error import URLError
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import post_afleveringen as p

SUBKOPJES = "Eén &amp; twee | Drie | Oekraïne"
BEELD = "https://example.com/image.jpg?t=1&amp;size=Large"


def feed(*items):
    """Items: (id, titel, dagen oud[, eerste alinea])."""
    xml = ""
    for gid, titel, dagen, *rest in items:
        datum = format_datetime(datetime.now(timezone.utc) - timedelta(days=dagen, hours=4))
        xml += f"""<item><title>{titel}</title><link>https://omny.fm/shows/x/{gid}</link>
        <guid isPermaLink="false">{gid}</guid><pubDate>{datum}</pubDate>
        <description><![CDATA[<p>{rest[0] if rest else SUBKOPJES}</p> <hr> <p>Rest.</p>]]></description></item>"""
    return f"""<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
    <channel><itunes:image href="{BEELD}"/>{xml}</channel></rss>""".encode()


class NepInternet:
    def __init__(self, feed_xml, al_gepost=(), groot_beeld=False, bnr=""):
        self.feed, self.al_gepost, self.groot = feed_xml, al_gepost, groot_beeld
        self.bnr = bnr
        self.posts, self.uploads = [], 0

    def __call__(self, url, data=None, headers=None):
        kop = Message()
        kop["Content-Type"] = "image/jpeg"
        if url == p.FEED_URL:
            return self.feed, kop
        if url == p.BNR_PAGINA:
            if self.bnr is None:
                raise URLError("geweigerd")
            return self.bnr.encode(), kop
        if url.startswith(p.BNR_PAGINA):
            return b'<meta property="og:image" content="https://bnr.example/deel.jpg?a=1&amp;b=2">', kop
        if "resolveHandle" in url:
            return json.dumps({"did": "did:plc:" + url.split("=")[-1].split(".")[0]}).encode(), kop
        if "deel.jpg" in url:
            self.deelbeeld = url
            return b"x", kop
        if "createSession" in url:
            self.login = json.loads(data)
            return b'{"did": "did:plc:x", "accessJwt": "t"}', kop
        if "listRecords" in url:
            records = [{"value": {"embed": {"external": {"uri": u}}}} for u in self.al_gepost]
            return json.dumps({"records": records}).encode(), kop
        if "uploadBlob" in url:
            self.uploads += 1
            return b'{"blob": {"$type": "blob"}}', kop
        if "createRecord" in url:
            self.posts.append(json.loads(data)["record"])
            return b"{}", kop
        if "image.jpg" in url:
            return b"x" * (2_000_000 if self.groot and "Large" in url else 10), kop
        raise AssertionError(url)


class Basis(unittest.TestCase):
    def setUp(self):
        map_ = tempfile.TemporaryDirectory()
        self.addCleanup(map_.cleanup)
        self.state = Path(map_.name) / "state.json"
        omgeving = {"BSKY_HANDLE": "@naam.bsky.social", "BSKY_APP_PASSWORD": "geheim"}
        alle = mock.patch.object(p, "DAGEN", set(range(7)))  # tests moeten elke dag slagen
        for patch in (alle, mock.patch.object(p, "STATE_FILE", self.state), mock.patch.dict(os.environ, omgeving)):
            patch.start()
            self.addCleanup(patch.stop)

    def draai(self, net, *args):
        uit = io.StringIO()
        with mock.patch.object(p, "http", net), contextlib.redirect_stdout(uit):
            self.assertEqual(p.main(list(args)), 0)
        return uit.getvalue()


class RunTests(Basis):
    def test_eerste_run_markeert_alleen(self):
        net = NepInternet(feed(("a", "A", 0), ("b", "B", 1)))
        self.draai(net)
        self.assertEqual(net.posts, [])
        self.assertEqual(p.lees_gezien(), {"a", "b"})
        self.assertEqual(net.login["identifier"], "naam.bsky.social")

    def test_nieuwe_aflevering_een_keer_gepost(self):
        p.bewaar_gezien({"a"})
        net = NepInternet(feed(("b", " Titel ", 0), ("a", "A", 1)), groot_beeld=True)
        self.draai(net)
        self.draai(net)
        self.assertEqual(len(net.posts), 1)
        post = net.posts[0]
        self.assertEqual(
            post["text"],
            "Eén & twee | Drie | Oekraïne\n@ajboekestijn.bsky.social @robdewijk.bsky.social\nomny.fm/shows/x/b",
        )
        dids = [f["features"][0].get("did") for f in post["facets"]]
        self.assertEqual(dids, ["did:plc:ajboekestijn", "did:plc:robdewijk", None])
        kaart = post["embed"]["external"]
        self.assertEqual(kaart["uri"], "https://omny.fm/shows/x/b")
        self.assertEqual(kaart["description"], "Eén & twee | Drie | Oekraïne")
        self.assertEqual(kaart["title"], "Titel | BNR Nieuwsradio")
        self.assertIn("thumb", kaart)

    def test_oud_en_al_gedeeld_overgeslagen(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(("a", "A", 0), ("oud", "O", 30)), al_gepost=["https://omny.fm/shows/x/a"])
        self.draai(net)
        self.assertEqual(net.posts, [])
        self.assertEqual(p.lees_gezien(), {"a", "oud"})

    def test_link_van_bnr_en_deelbeeld(self):
        p.bewaar_gezien(set())
        pad = "/podcast/boekestijn-en-de-wijk/60125978/satelliet-met-kernkop"
        net = NepInternet(feed(("x-1", "Satelliet met kernkop", 0)), bnr=f'<a href="{pad}">x</a>')
        self.draai(net)
        self.assertEqual(net.posts[0]["embed"]["external"]["uri"], "https://www.bnr.nl" + pad)
        self.assertTrue(net.posts[0]["text"].endswith("\nwww.bnr.nl/podcast/boek..."))
        self.assertEqual(net.deelbeeld, "https://bnr.example/deel.jpg?a=1&b=2")
        # Heeft Hugo de BNR-link zelf al gedeeld, dan niet nog eens.
        p.bewaar_gezien(set())
        net = NepInternet(net.feed, bnr=net.bnr, al_gepost=[f"https://bnr.nl{pad}?utm=1"])
        self.draai(net)
        self.assertEqual(net.posts, [])

    def test_wacht_eerst_op_bnr(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(("a", "A", -1 / 8)), bnr="<html>")  # een uur oud
        self.draai(net)
        self.assertEqual((net.posts, p.lees_gezien()), ([], set()))

    def test_wacht_niet_als_bnr_weigert(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(("a", "A", -1 / 8)), bnr=None)
        self.draai(net)
        self.assertEqual(net.posts[0]["embed"]["external"]["uri"], "https://omny.fm/shows/x/a")

    def test_zonder_subkopjes_niet_gepost_tot_ze_er_zijn(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(("a", "EXTRA", 0, "Gewone zin.")))
        self.draai(net)
        self.assertEqual(net.posts, [])
        net.feed = feed(("a", "EXTRA", 0))
        self.draai(net)
        self.assertEqual(len(net.posts), 1)

    def test_dag_uit_wordt_overgeslagen(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(("a", "A", 0)))
        with mock.patch.object(p, "DAGEN", set()):
            self.draai(net)
        self.assertEqual((net.posts, p.lees_gezien()), ([], {"a"}))

    def test_maximum_per_run_oudste_eerst(self):
        p.bewaar_gezien(set())
        net = NepInternet(feed(*[(str(i), f"T{i}", i, f"T{i} | b | c") for i in range(5)]))
        self.draai(net)
        self.assertEqual(["T4" in net.posts[0]["text"], len(net.posts)], [True, 3])
        self.draai(net)
        self.assertEqual(len(net.posts), 5)

    def test_proefdraaien_doet_niets(self):
        net = NepInternet(feed(("a", "A", 0)))
        uit = self.draai(net, "--dry-run")
        self.assertIn("A: posten", uit)
        self.assertIn("@robdewijk", uit)
        self.assertIn("gelukt", uit)
        self.assertEqual(net.posts, [])
        self.assertFalse(self.state.exists())

    def test_zonder_gegevens_gebeurt_er_niets(self):
        with mock.patch.dict(os.environ, {"BSKY_HANDLE": "", "BSKY_APP_PASSWORD": ""}):
            self.assertIn("niet ingesteld", self.draai(NepInternet(b"")))
        self.assertFalse(self.state.exists())


class TekstTests(unittest.TestCase):
    def tekst(self, titel, link="https://omny.fm/shows/x/a"):
        return p.maak_tekst({"samenvatting": titel, "link": link})

    def test_lange_titel_houdt_hele_onderwerpen(self):
        tekst, _ = self.tekst(" | ".join(f"Onderwerp nummer {i}" for i in range(40)))
        self.assertLessEqual(len(tekst), 300)
        self.assertRegex(tekst, r"nummer \d+\n@ajb")

    def test_een_lang_onderwerp_wordt_afgekapt(self):
        for titel in ("woord " * 100, "x" * 500):
            tekst, _ = self.tekst(titel.strip())
            self.assertLessEqual(len(tekst), 300)
            self.assertIn("…", tekst)

    def test_link_klopt_in_bytes(self):
        link = "https://omny.fm/shows/" + "é" * 100
        tekst, facets = self.tekst("Oekraïne", link)
        plek = facets[-1]["index"]
        stuk = tekst.encode()[plek["byteStart"] : plek["byteEnd"]].decode()
        self.assertTrue(stuk.startswith("omny.fm/shows/") and tekst.endswith(stuk))
        self.assertEqual(facets[-1]["features"][0]["uri"], link)


if __name__ == "__main__":
    unittest.main()
