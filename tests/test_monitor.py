"""
Test del monitor con feed salvati (tests/fixtures). Solo libreria standard.

    python -m unittest discover -s tests -v

feed_reale.xml: copia del feed docenti reale del 27/11/2026 (10 avvisi).
feed_nuovo.xml: lo stesso + un avviso finto (?p=99999, classe "a-22", ora "12.00").
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT))

import monitor  # noqa: E402

REALE = FIX / "feed_reale.xml"
NUOVO = FIX / "feed_nuovo.xml"


def run(state, feeds, dry=True, **env):
    e = {k: v for k, v in os.environ.items()
         if k not in ("CLASSI", "INCLUDI_ATA", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "DRY_RUN")}
    e.update({
        "STATE_FILE": str(state),
        "FEEDS": ",".join(f if isinstance(f, str) else f.as_uri() for f in feeds),
        "PYTHONIOENCODING": "utf-8",
    })
    if dry:
        e["DRY_RUN"] = "1"
    e.update(env)
    return subprocess.run([sys.executable, str(ROOT / "monitor.py")], env=e,
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


class TestParsing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = list(monitor.parse_feed(REALE.read_bytes()))

    def test_dieci_avvisi_con_id_unici(self):
        self.assertEqual(len(self.items), 10)
        self.assertEqual(len({i["id"] for i in self.items}), 10)

    def test_classi(self):
        trovate = [i["classi"] for i in self.items]
        self.assertEqual(trovate[0], ["EEEE"])
        self.assertIn(["BB02"], trovate)     # "BB02–" attaccato al trattino
        self.assertIn(["ADEE", "EEEE"], trovate)  # titolo e testo discordanti
        self.assertEqual(trovate[-1], ["A041"])

    def test_scadenza_su_tutti(self):
        for it in self.items:
            self.assertIsNotNone(it["scadenza_dt"], it["title"])

    def test_scadenza_con_punto(self):
        # A041: "entro e non oltre le ore 12.00 del 20/11/2026"
        self.assertEqual(self.items[-1]["scadenza"], "20/11/2026 ore 12:00")
        self.assertEqual(self.items[0]["scadenza"], "01/12/2026 ore 12:00")

    def test_pubblicazione_ora_italiana(self):
        # pubDate "Fri, 27 Nov 2026 12:46:01 +0000" -> 13:46 in Italia
        self.assertEqual(f"{self.items[0]['pub']:%H:%M}", "13:46")

    def test_normalizza_classe(self):
        for raw in ("a-22", "A22", "A-022", "a022"):
            self.assertEqual(monitor.normalizza_classe(raw), "A022")
        self.assertEqual(monitor.normalizza_classe("admm"), "ADMM")

    def test_varianti_scadenza(self):
        casi = {
            "entro le ore 9:00 del 5/12/2026": "05/12/2026 ore 09:00",
            "entro il giorno 05.12.2026 alle ore 14": "05/12/2026 ore 14:00",
            "Scadenza: 07/01/27": "07/01/2027",
        }
        for testo, atteso in casi.items():
            self.assertEqual(monitor.estrai_scadenza(testo)[0], atteso, testo)
        self.assertEqual(monitor.estrai_scadenza("nessuna data qui"), (None, None))


class TestMessaggio(unittest.TestCase):
    def setUp(self):
        self.item = list(monitor.parse_feed(NUOVO.read_bytes()))[0]

    def test_avviso_nuovo(self):
        self.assertEqual(self.item["classi"], ["A022", "B015"])
        self.assertEqual(self.item["scadenza"], "30/11/2026 ore 12:00")

    def test_html_escape_e_lunghezza(self):
        it = dict(self.item, text="<b> & " + "parola " * 2000)
        msg = monitor.format_message(it, now=datetime(2026, 11, 28, tzinfo=monitor.TZ))
        self.assertLessEqual(len(msg), monitor.MAX_MSG)
        self.assertTrue(msg.endswith("</a>"))
        self.assertIn("&lt;b&gt; &amp;", msg)
        self.assertNotIn("GIÀ SCADUTO", msg)

    def test_gia_scaduto(self):
        msg = monitor.format_message(self.item, now=datetime(2026, 12, 1, tzinfo=monitor.TZ))
        self.assertIn("GIÀ SCADUTO", msg)


class TestFlusso(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "seen.json"

    def tearDown(self):
        self.tmp.cleanup()

    def stato(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def _feed_aggiornato(self):
        """Primo avvio sul feed reale, poi lo stesso URL riceve un avviso nuovo."""
        feed = Path(self.tmp.name) / "feed.xml"
        feed.write_bytes(REALE.read_bytes())
        r = run(self.state, [feed])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("🔔", r.stdout)
        self.assertEqual(len(self.stato()["seen"]), 10)
        feed.write_bytes(NUOVO.read_bytes())
        return feed

    def test_primo_avvio_poi_solo_nuovi(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], CLASSI="a022")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("🔔"), 1)
        self.assertIn("ITALIANO", r.stdout)
        r = run(self.state, [feed])  # rilancio: niente doppioni
        self.assertNotIn("🔔", r.stdout)

    def test_filtro_classi_esclude_ma_segna_visto(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], CLASSI="ADMM")
        self.assertNotIn("🔔", r.stdout)
        self.assertIn("https://fe.istruzioneer.gov.it/?p=99999", self.stato()["seen"])

    def test_primo_avvio_con_feed_irraggiungibile_non_salva(self):
        r = run(self.state, ["file:///non/esiste.xml"])
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.state.exists())

    def test_feed_aggiunto_dopo_non_manda_raffica(self):
        run(self.state, [REALE])
        r = run(self.state, [REALE, NUOVO])  # es. INCLUDI_ATA attivato dopo
        self.assertNotIn("🔔", r.stdout)
        self.assertEqual(len(self.stato()["feeds"]), 2)

    def test_invio_fallito_viene_ritentato(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], dry=False, TELEGRAM_TOKEN="x", TELEGRAM_CHAT_ID="1",
                TELEGRAM_API="http://127.0.0.1:9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[ERRORE] invio", r.stderr)
        self.assertNotIn("https://fe.istruzioneer.gov.it/?p=99999", self.stato()["seen"])
        r = run(self.state, [feed])  # Telegram tornato: ora lo manda
        self.assertEqual(r.stdout.count("🔔"), 1)

    def test_avviso_possibili_buchi(self):
        feed = REALE.as_uri()
        self.state.write_text(json.dumps({"feeds": [feed], "seen": []}), encoding="utf-8")
        r = run(self.state, [REALE])
        self.assertIn("potrebbero essere sfuggiti", r.stdout)
        self.assertEqual(r.stdout.count("🔔"), 10)


if __name__ == "__main__":
    unittest.main()
