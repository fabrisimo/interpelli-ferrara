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
import threading
import unittest
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

APRI = "[ 📄 Apri l'avviso ]"  # bottone stampato in DRY_RUN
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
        lungo = "<b> & " + "parola " * 2000
        it = dict(self.item, text=lungo, testo=lungo)
        msg = monitor.format_message(it, now=datetime(2026, 11, 28, tzinfo=monitor.TZ))
        self.assertLessEqual(len(msg), monitor.MAX_MSG)
        self.assertTrue(msg.endswith("</blockquote>"))
        self.assertEqual(msg.count("<blockquote expandable>"), 1)
        self.assertIn("&lt;b&gt; &amp;", msg)
        self.assertNotIn("GIÀ SCADUTO", msg)

    def test_gia_scaduto_e_silenzioso(self):
        dopo = datetime(2026, 12, 1, tzinfo=monitor.TZ)
        msg = monitor.format_message(self.item, now=dopo)
        self.assertTrue(msg.startswith("⚫ <b>GIÀ SCADUTO · A022/B015 · Ferrara</b>"))
        self.assertTrue(monitor.is_silenzioso(self.item, now=dopo))
        self.assertFalse(monitor.is_silenzioso(self.item, now=datetime(2026, 11, 29, tzinfo=monitor.TZ)))

    def test_scheda(self):
        # scadenza 30/11/2026 12:00, ora 29/11 10:00 -> 26 ore, cioe' domani
        msg = monitor.format_message(self.item, now=datetime(2026, 11, 29, 10, tzinfo=monitor.TZ))
        righe = msg.splitlines()
        self.assertEqual(righe[0], "🟠 <b>SCADE DOMANI · A022/B015 · Ferrara</b>")
        self.assertIn("⏰ <b>lun 30 nov · ore 12:00</b>", righe)
        self.assertIn("📚 <b>A022/B015</b> · Italiano, storia, geografia", righe)
        # niente riga vuota prima del riquadro (Telegram ha gia' il suo margine)
        i = next(n for n, r in enumerate(righe) if r.startswith("<blockquote"))
        self.assertNotEqual(righe[i - 1], "")

    def test_urgenze(self):
        tz = monitor.TZ
        now = datetime(2026, 11, 27, 10, tzinfo=tz)
        casi = [
            (None, "⚪"),
            (datetime(2026, 11, 27, 9, tzinfo=tz), "⚫"),
            (datetime(2026, 11, 27, 10, 30, tzinfo=tz), "🔴"),
            (datetime(2026, 11, 28, 4, tzinfo=tz), "🔴"),
            (datetime(2026, 11, 28, 12, tzinfo=tz), "🟠"),
            (datetime(2026, 12, 3, tzinfo=tz), "🟢"),
        ]
        for dt, emoji in casi:
            self.assertEqual(monitor.urgenza(dt, now)[0], emoji, dt)
        self.assertEqual(monitor.urgenza(datetime(2026, 11, 27, 10, 30, tzinfo=tz), now)[1],
                         "SCADE TRA 30 MIN")
        self.assertEqual(monitor.urgenza(datetime(2026, 11, 28, 4, tzinfo=tz), now)[1],
                         "SCADE TRA 18 ORE")


class TestDettagliScheda(unittest.TestCase):
    """Valori attesi letti a mano dai 10 avvisi reali del 27/11/2026."""

    @classmethod
    def setUpClass(cls):
        cls.items = {i["id"].rsplit("=", 1)[1]: i for i in monitor.parse_feed(REALE.read_bytes())}

    def check(self, campo, attesi):
        for pid, valore in attesi.items():
            self.assertEqual(self.items[pid][campo], valore, f"{pid} {campo}")

    def test_scuola(self):
        self.check("scuola", {
            "19854": "CTP Ferrara",  # "presso CTP" troppo corto: si usa la sede
            "19851": "IC “T. Bonati” di Bondeno (FE)",
            "19797": "IIS “Bassi Burgatti” di Cento (FE)",
        })
        self.check("sede", {
            "19851": "scuola Primaria “C. Battisti” di Bondeno",
            "19797": None,  # stessa scuola: non ripetuta
        })

    def test_ore(self):
        self.check("ore", {
            "19854": "24/24 h", "19831": "25 h", "19821": "7 h", "19817": "5/18 h",
            "19812": "18 h", "19800": "24 h", "19797": "18/18 h", "19851": None,
        })

    def test_periodo(self):
        self.check("periodo", {
            "19854": None,  # "fino alle 21:00" non e' un periodo
            "19851": "dal 01/12 al 17/12/2026 · 17 giorni",
            "19831": "dal 25/11 al 27/11/2026 · 3 giorni",  # date scritte in lettere
            "19817": "dal 27/11/2026 al 30/06/2027 · fine anno",
            "19812": "dal 18/11 al 29/11/2026 · 12 giorni",
            "19806": "il 19/11/2026 · 1 giorno",
            "19800": "dal 18/11/2026 al 31/01/2027 · circa 2 mesi",
            "19797": "fino al 30/06/2027 · fine anno",
        })

    def test_comune(self):
        self.check("comune", {
            "19854": "Ferrara", "19851": "Bondeno", "19821": "Ferrara", "19817": "Codigoro",
            "19812": "Argenta", "19797": "Cento",
        })
        self.assertEqual(monitor.estrai_comune(None, None, "Ambito Territoriale di Ferrara"), None)
        self.assertEqual(monitor.estrai_comune(None, None, "plesso di Codigoro"), "Codigoro")
        self.assertEqual(monitor.estrai_comune("IC di Jolanda di Savoia", None, ""), "Jolanda di Savoia")

    def test_link_candidatura_e_modulo(self):
        self.check("candidatura", {
            "19851": "https://web.spaggiari.eu/sdg2/Interpelli/FEME0002",
            # link scritto male dalla scuola (OCR): riparato
            "19821": "https://web.spaggiari.eu/sdg2/Interpelli/FELG0001/be39a03d-312d-43ff-af6f-45e7b92198b3",
            # spazio dentro l'href: rimosso
            "19812": "https://nuvola.madisoft.it/interpelli/FEIC82200A/docenti/44baf367-d5eb-4f15-9acabb9f85435721/candidatura",
            "19854": None, "19817": None, "19797": None,
        })
        self.check("modulo", {
            "19854": "http://fe.istruzioneer.gov.it/wp-content/uploads/sites/11/2026/11/CPIA-modulistica-Interpello-EEEE-CTP-Ferrara.docx",
            "19851": None,  # il PDF e' l'avviso firmato, non un modulo
        })
        righe = monitor.bottoni(self.items["19851"])
        self.assertEqual([[b["text"] for b in r] for r in righe], [["✍️ Candidati"], ["📄 Apri l'avviso"]])

    def test_maiuscole(self):
        self.check("scuola", {
            "19812": "Istituto Comprensivo “G. Bassani” di Argenta (FE)",
            "19854": "CTP Ferrara",
            "19821": "Liceo Classico L. Ariosto di Ferrara",
            "19797": "IIS “Bassi Burgatti” di Cento (FE)",
        })

    def test_testo_senza_preambolo_ne_allegati(self):
        t = self.items["19854"]["testo"]
        self.assertTrue(t.startswith("a) Orario settimanale"), t[:60])
        self.assertNotIn("firmato_1795773490", t)
        self.assertNotIn("Si pubblica", self.items["19851"]["testo"])

    def test_email_e_descrizione(self):
        self.check("email", {"19854": "femm07000r@istruzione.it", "19851": None})
        self.check("descrizione", {
            "19854": "Posto comune primaria",
            "19812": "Sostegno scuola secondaria di primo grado",
            "19797": "Scienze e tecnologie informatiche",
        })
        self.assertLessEqual(len(self.items["19817"]["descrizione"]), 46)


class _FintoTelegram(BaseHTTPRequestHandler):
    """Rifiuta (400) i messaggi con piu' di una riga di bottoni, accetta gli altri."""
    ricevuti = []

    def do_POST(self):
        dati = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        righe = json.loads(dati.get("reply_markup", ['{"inline_keyboard": []}'])[0])["inline_keyboard"]
        _FintoTelegram.ricevuti.append(dati)
        self.send_response(400 if len(righe) > 1 else 200)
        self.end_headers()
        self.wfile.write(b'{"ok": false, "description": "BUTTON_URL_INVALID"}')

    def log_message(self, *a):
        pass


class TestInvio(unittest.TestCase):
    def test_bottoni_rifiutati_ripiega_su_apri_avviso(self):
        srv = HTTPServer(("127.0.0.1", 0), _FintoTelegram)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        os.environ["TELEGRAM_API"] = f"http://127.0.0.1:{srv.server_port}"
        try:
            item = list(monitor.parse_feed(REALE.read_bytes()))[1]  # ha "Candidati"
            _FintoTelegram.ricevuti = []
            monitor.send_telegram("x", ["1"], "msg", monitor.bottoni(item), silenzioso=True)
            self.assertEqual(len(_FintoTelegram.ricevuti), 2)  # 1° rifiutato, 2° solo avviso
            ultimo = _FintoTelegram.ricevuti[-1]
            self.assertIn("Apri l'avviso", ultimo["reply_markup"][0])
            self.assertNotIn("Candidati", ultimo["reply_markup"][0])
            self.assertEqual(ultimo["disable_notification"], ["true"])
        finally:
            del os.environ["TELEGRAM_API"]
            srv.shutdown()
            srv.server_close()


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
        self.assertNotIn(APRI, r.stdout)
        self.assertEqual(len(self.stato()["seen"]), 10)
        feed.write_bytes(NUOVO.read_bytes())
        return feed

    def test_primo_avvio_poi_solo_nuovi(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], CLASSI="a022")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count(APRI), 1)
        self.assertIn("Italiano, storia, geografia", r.stdout)
        r = run(self.state, [feed])  # rilancio: niente doppioni
        self.assertNotIn(APRI, r.stdout)

    def test_filtro_classi_esclude_ma_segna_visto(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], CLASSI="ADMM")
        self.assertNotIn(APRI, r.stdout)
        self.assertIn("https://fe.istruzioneer.gov.it/?p=99999", self.stato()["seen"])

    def test_primo_avvio_con_feed_irraggiungibile_non_salva(self):
        r = run(self.state, ["file:///non/esiste.xml"])
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.state.exists())

    def test_feed_aggiunto_dopo_non_manda_raffica(self):
        run(self.state, [REALE])
        r = run(self.state, [REALE, NUOVO])  # es. INCLUDI_ATA attivato dopo
        self.assertNotIn(APRI, r.stdout)
        self.assertEqual(len(self.stato()["feeds"]), 2)

    def test_invio_fallito_viene_ritentato(self):
        feed = self._feed_aggiornato()
        r = run(self.state, [feed], dry=False, TELEGRAM_TOKEN="x", TELEGRAM_CHAT_ID="1",
                TELEGRAM_API="http://127.0.0.1:9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[ERRORE] invio", r.stderr)
        self.assertNotIn("https://fe.istruzioneer.gov.it/?p=99999", self.stato()["seen"])
        r = run(self.state, [feed])  # Telegram tornato: ora lo manda
        self.assertEqual(r.stdout.count(APRI), 1)

    def test_avviso_possibili_buchi(self):
        feed = REALE.as_uri()
        self.state.write_text(json.dumps({"feeds": [feed], "seen": []}), encoding="utf-8")
        r = run(self.state, [REALE])
        self.assertIn("potrebbero essere sfuggiti", r.stdout)
        self.assertEqual(r.stdout.count(APRI), 10)


if __name__ == "__main__":
    unittest.main()
