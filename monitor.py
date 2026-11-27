#!/usr/bin/env python3
"""
Monitor interpelli - Ambito territoriale di Ferrara.

Legge i feed RSS dell'Ufficio Scolastico di Ferrara (categorie interpelli),
individua le pubblicazioni nuove e le invia su Telegram.
Solo libreria standard: nessuna dipendenza da installare.

Variabili d'ambiente:
  TELEGRAM_TOKEN    token del bot (da @BotFather)
  TELEGRAM_CHAT_ID  uno o piu' chat id separati da virgola
  CLASSI            classi di concorso da seguire, separate da virgola
                    (es. "A022,A012,ADMM"). Vuoto = tutte.
  INCLUDI_ATA       "1" per seguire anche gli interpelli ATA (default 0)
  STATE_FILE        file con gli interpelli gia' visti (default seen.json)
  DRY_RUN           "1" = stampa i messaggi invece di inviarli
  FEEDS             (opzionale) URL dei feed separati da virgola
  TELEGRAM_API      (opzionale, per i test) base URL API, default Telegram
"""

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("Europe/Rome")
except Exception:  # es. Windows senza il pacchetto tzdata: approssima con l'ora solare
    TZ = timezone(timedelta(hours=1))

BASE = "https://fe.istruzioneer.gov.it/category"
FEED_DOCENTI = f"{BASE}/interpelli_docenti/feed/"
FEED_ATA = f"{BASE}/interpelli-personale-ata/feed/"

NS = {"content": "http://purl.org/rss/1.0/modules/content/"}
UA = "Mozilla/5.0 (compatible; interpelli-ferrara-monitor/1.0)"
MAX_MSG = 4096
MAX_SEEN = 500

# Codici classe di concorso: A022, B015, AB24, BB02, ADMM, ADEE, AAAA, EEEE...
# Varianti tollerate: minuscole, "A-22", "A-022", "A22" (normalizzate in A022).
RE_CLASSE = re.compile(
    r"(?<![\w-])(?:[A-Z]{2}\d{2}|[AB]-?\d{2,3}|AD(?:AA|EE|MM|SS)|AAAA|EEEE)(?![\w-])",
    re.IGNORECASE,
)
# Nel testo cerchiamo le classi solo vicino a "classe/i di concorso": evita falsi positivi.
RE_CONTESTO_CLASSE = re.compile(r"classi?\s+di\s+concorso|c\.?d\.?c\.?\b", re.IGNORECASE)

# Scadenza: "entro (e non oltre) le ore 12:00 del 20/11/2026", anche "12.00", "ore 9", ecc.
RE_ENTRO = re.compile(r"\bentro\b", re.IGNORECASE)
RE_DATA = re.compile(r"(?<![\d/.])(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{4}|\d{2})(?![\d/])")
RE_ORA = re.compile(r"(?:\bore\s*)(\d{1,2})(?:\s*[:.,]\s*(\d{2}))?(?![\d/])|(?<![\d/.])(\d{1,2})[:.](\d{2})(?![\d/.])", re.IGNORECASE)
RE_SCADENZA_FALLBACK = re.compile(r"scadenz", re.IGNORECASE)


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.links = []  # (href, testo del link)
        self._href = None
        self._testo_link = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._testo_link = []

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            testo = re.sub(r"\s+", " ", "".join(self._testo_link).replace("\xa0", " ")).strip()
            self.links.append((self._href, testo))
            self._href = None

    def handle_data(self, data):
        self.parts.append(data)
        if self._href:
            self._testo_link.append(data)

    def text(self):
        raw = "".join(self.parts).replace("\xa0", " ")
        lines = [re.sub(r"\s+", " ", l).strip() for l in raw.splitlines()]
        return "\n".join(l for l in lines if l)


def html_to_text(s: str) -> str:
    return html_to_text_links(s)[0]


def html_to_text_links(s: str):
    p = _TextExtractor()
    p.feed(s or "")
    p.close()
    return p.text(), p.links


def normalizza_classe(c: str) -> str:
    c = c.upper().replace("-", "")
    m = re.fullmatch(r"([AB])(\d{2})", c)
    if m:  # A22 -> A022
        c = f"{m.group(1)}0{m.group(2)}"
    return c


def estrai_classi(title: str, text: str) -> list:
    trovate = set(RE_CLASSE.findall(title))
    trovate |= set(RE_CLASSE.findall(text[:400]))
    for m in RE_CONTESTO_CLASSE.finditer(text):
        trovate |= set(RE_CLASSE.findall(text[m.end(): m.end() + 60]))
    return sorted({normalizza_classe(c) for c in trovate})


def _parse_data_ora(finestra: str):
    """Cerca data (obbligatoria) e ora (facoltativa) in una porzione di testo."""
    md = RE_DATA.search(finestra)
    if not md:
        return None
    g, m, a = (int(x) for x in md.groups())
    if a < 100:
        a += 2000
    hh, mm = 23, 59
    # l'ora puo' stare prima ("ore 12:00 del 20/11") o dopo ("20/11 ore 12") la data
    mo = RE_ORA.search(finestra[: md.start()]) or RE_ORA.search(finestra[md.end(): md.end() + 25])
    ora_trovata = False
    if mo:
        h = mo.group(1) or mo.group(3)
        mi = mo.group(2) or mo.group(4) or "00"
        if 0 <= int(h) <= 23 and 0 <= int(mi) <= 59:
            hh, mm, ora_trovata = int(h), int(mi), True
    try:
        dt = datetime(a, m, g, hh, mm, tzinfo=TZ)
    except ValueError:
        return None
    return dt, ora_trovata


def estrai_scadenza(text: str):
    """Ritorna (testo leggibile, datetime) oppure (None, None)."""
    candidati = [m.start() for m in RE_ENTRO.finditer(text)]
    candidati += [m.start() for m in RE_SCADENZA_FALLBACK.finditer(text)]
    for pos in candidati:
        r = _parse_data_ora(text[pos: pos + 140])
        if r:
            dt, ora = r
            testo = f"{dt:%d/%m/%Y}" + (f" ore {dt:%H:%M}" if ora else "")
            return testo, dt
    return None, None


# --- Dettagli per la scheda del messaggio -------------------------------------

GIORNI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
MESI_LUNGHI = {m: i for i, m in enumerate(
    ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
     "agosto", "settembre", "ottobre", "novembre", "dicembre"], start=1)}

RE_PRESSO = re.compile(r"\bpresso\s+(.+?)(?:,|\s+avente\b|:|$)", re.IGNORECASE | re.MULTILINE)
RE_SEDE = re.compile(r"sede\s+di\s+servizio\s*:?\s*(.+)", re.IGNORECASE)
RE_ORE_LINEA = re.compile(r"orario\s+settimanale\s*:?(.{0,60})", re.IGNORECASE)
RE_PERIODO_LINEA = re.compile(r"durata|periodo|inizio|termine|fino\s+al\b|\bdal\s+\d", re.IGNORECASE)
RE_DATA_TESTO = re.compile(r"\b(\d{1,2})\s+(" + "|".join(MESI_LUNGHI) + r")\s+(\d{4})\b", re.IGNORECASE)
RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _accorcia(s: str, n: int) -> str:
    s = s.strip(" .;:–-")
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(" ,;–-") + "…"


def _alnum(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def estrai_scuola(text: str):
    """Ritorna (scuola, sede): sede solo se aggiunge informazione rispetto alla scuola."""
    m = RE_PRESSO.search(text)
    scuola = _accorcia(m.group(1), 70) if m else None
    sede = None
    m = RE_SEDE.search(text)
    if m:
        sede = _accorcia(re.split(r"[(,]", m.group(1))[0], 60) or None
    if scuola and sede and (_alnum(sede) in _alnum(scuola) or _alnum(scuola) in _alnum(sede)):
        if len(_alnum(scuola)) < 6:  # es. "presso CTP" -> meglio la sede "CTP FERRARA"
            scuola = sede
        sede = None
    return (scuola or sede), (sede if scuola else None)


def estrai_ore(text: str):
    m = RE_ORE_LINEA.search(text)
    if not m:
        return None
    s = m.group(1)
    for pat in (r"(\d{1,2})\s*/\s*(\d{1,2})", r"(\d{1,2})\s*ore", r"ore\s*(\d{1,2})"):
        mo = re.search(pat, s, re.IGNORECASE)
        if mo:
            return "/".join(mo.groups()) + " h"
    return None


def _date_in(riga: str):
    trovate = []
    for m in RE_DATA.finditer(riga):
        g, mm, a = (int(x) for x in m.groups())
        trovate.append((m.start(), g, mm, a + 2000 if a < 100 else a))
    for m in RE_DATA_TESTO.finditer(riga):
        trovate.append((m.start(), int(m.group(1)), MESI_LUNGHI[m.group(2).lower()], int(m.group(3))))
    out = []
    for _, g, mm, a in sorted(trovate):
        try:
            out.append(datetime(a, mm, g))
        except ValueError:
            pass
    return out


def estrai_periodo(text: str):
    for riga in text.splitlines():
        if not RE_PERIODO_LINEA.search(riga) or RE_ENTRO.search(riga):
            continue
        date = _date_in(riga)
        if not date:
            continue
        fine_anno = date[-1].month in (6, 8) and date[-1].day in (30, 31)
        if len(date) == 1:
            s = f"fino al {date[0]:%d/%m/%Y}"
            return s + (" · fine anno" if fine_anno else "")
        da, a = date[0], date[1]
        if da == a:
            return f"il {da:%d/%m/%Y} · 1 giorno"
        s = (f"dal {da:%d/%m} al {a:%d/%m/%Y}" if da.year == a.year
             else f"dal {da:%d/%m/%Y} al {a:%d/%m/%Y}")
        giorni = (a - da).days + 1
        if fine_anno:
            durata = "fine anno"
        elif giorni <= 60:
            durata = f"{giorni} giorni"
        else:
            durata = f"circa {round(giorni / 30)} mesi"
        return f"{s} · {durata}"
    return None


def estrai_email(text: str):
    m = RE_EMAIL.search(text)
    return m.group(0).rstrip(".") if m else None


# 21 comuni della provincia di Ferrara + principali frazioni/ex comuni che le scuole
# usano come indirizzo. I nomi lunghi prima: "Jolanda di Savoia" prima di eventuali parti.
COMUNI = sorted([
    "Argenta", "Bondeno", "Cento", "Codigoro", "Comacchio", "Copparo", "Ferrara",
    "Fiscaglia", "Goro", "Jolanda di Savoia", "Lagosanto", "Masi Torello", "Mesola",
    "Ostellato", "Poggio Renatico", "Portomaggiore", "Riva del Po", "Terre del Reno",
    "Tresignana", "Vigarano Mainarda", "Voghiera",
    "Tresigallo", "Formignana", "Mirabello", "Sant'Agostino", "Berra", "Migliarino",
    "Massa Fiscaglia", "Migliaro", "Porto Garibaldi", "Lido degli Estensi",
    "Pontelagoscuro", "Bosco Mesola", "Casumaro", "Consandolo", "Filo",
], key=len, reverse=True)
RE_COMUNE_I = re.compile(r"\b(" + "|".join(re.escape(c) for c in COMUNI) + r")\b", re.IGNORECASE)
RE_COMUNE = re.compile(r"\b(" + "|".join(re.escape(c) for c in COMUNI if c != "Ferrara") + r")\b")


def estrai_comune(scuola, sede, text: str):
    """Comune della sede: prima da sede/scuola, poi dal testo (lì "Ferrara" no:
    compare sempre in "Ambito Territoriale di Ferrara" e simili)."""
    for s in (sede, scuola):
        m = RE_COMUNE_I.search(s or "")
        if m:
            return next(c for c in COMUNI if c.lower() == m.group(1).lower())
    m = RE_COMUNE.search(text)
    return m.group(1) if m else None


PREPOSIZIONI = {"di", "del", "della", "dello", "dei", "degli", "delle", "e", "a", "in", "da", "per", "con"}


def bella_maiuscola(s):
    """'ISTITUTO COMPRENSIVO “G. BASSANI” DI ARGENTA (FE)' ->
    'Istituto Comprensivo “G. Bassani” di Argenta (FE)'. Sigle fino a 4 lettere intatte."""
    if not s or not re.search(r"[A-ZÀ-Ý]{5,}", s):
        return s
    out = []
    for parola in s.split(" "):
        lettere = re.sub(r"[^\wÀ-ÿ]", "", parola)
        if lettere.lower() in PREPOSIZIONI and lettere.isupper() and out:
            out.append(parola.lower())
        elif lettere.isupper() and len(lettere) > 4 and lettere.isalpha():
            out.append(re.sub(r"[A-ZÀ-Ý]+", lambda m: m.group(0)[0] + m.group(0)[1:].lower(), parola))
        else:
            out.append(parola)
    return " ".join(out)


def ripara_url(u: str) -> str:
    """Errori visti negli avvisi reali: spazi dentro l'URL, testo da OCR
    ('spaqqiari', 'sdq2', 'lnterpelIi')."""
    u = re.sub(r"\s+", "", u or "")
    if "spaqqiari" in u:
        u = (u.replace("spaqqiari", "spaggiari").replace("/sdq2/", "/sdg2/")
             .replace("lnterpelIi", "Interpelli"))
    return u


def estrai_link(links):
    """Ritorna (candidatura, modulo). Candidatura = form online esterno
    (Spaggiari, Nuvola/Madisoft, Google Forms...). Modulo = allegato modulistica."""
    candidatura = modulo = None
    for href, testo in links:
        u = ripara_url(href)
        if not re.match(r"https?://", u):
            continue
        host = urllib.parse.urlsplit(u).netloc.lower()
        nome = (testo + " " + u.rsplit("/", 1)[-1]).lower()
        if "istruzioneer.gov.it" in host:
            if not modulo and re.search(r"modul|domanda|istanza|allegat", nome):
                modulo = u
        elif not candidatura and re.search(
                r"spaggiari|madisoft|nuvola|argo|axios|forms|docs\.google|interpell|candidat", u.lower()):
            candidatura = u
    return candidatura, modulo


RE_PREAMBOLO = re.compile(r"\A.{0,500}?caratteristiche\s*:\s*", re.DOTALL | re.IGNORECASE)


def testo_pulito(text: str, links) -> str:
    """Testo per il riquadro: senza preambolo normativo, senza nomi dei file allegati."""
    t = re.sub(r"Continua a leggere.*$", "", text, flags=re.S).strip()
    t = RE_PREAMBOLO.sub("", t, count=1)
    allegati = {testo for href, testo in links if "/wp-content/uploads/" in href}
    righe = [r for r in t.splitlines() if r.strip() not in allegati]
    return "\n".join(righe).strip()


def descrizione_classe(title: str) -> str:
    # separatore: trattino lungo, oppure "-" tra spazi (non quello di "A-22")
    m = re.search(r"concorso\s+\S+?\s*(?:[–—]|\s-\s)\s*(.+)$", title)
    if not m:
        return ""
    parole = []
    for p in m.group(1).split():
        if re.fullmatch(r"[IVX]+", p):  # numeri romani: "II grado"
            parole.append(p)
        elif p.isupper() or p in ("E", "DI", "DEL", "IN"):
            parole.append(p.lower())
        else:
            parole.append(p)
    s = " ".join(parole)
    return _accorcia(s[:1].upper() + s[1:], 45)


def urgenza(scadenza_dt, now):
    """(emoji, etichetta) in base al tempo che manca alla scadenza."""
    if scadenza_dt is None:
        return "⚪", "SCADENZA DA VERIFICARE"
    sec = (scadenza_dt - now).total_seconds()
    if sec <= 0:
        return "⚫", "GIÀ SCADUTO"
    ore = int(sec // 3600)
    if ore < 1:
        return "🔴", f"SCADE TRA {max(1, int(sec // 60))} MIN"
    if ore < 24:
        return "🔴", "SCADE TRA 1 ORA" if ore == 1 else f"SCADE TRA {ore} ORE"
    if ore < 48:
        if scadenza_dt.astimezone(TZ).date() == (now + timedelta(days=1)).astimezone(TZ).date():
            return "🟠", "SCADE DOMANI"
        return "🟠", f"SCADE TRA {ore} ORE"
    return "🟢", f"SCADE TRA {ore // 24} GIORNI"


def data_breve(dt, con_ora: bool, now) -> str:
    dt = dt.astimezone(TZ)
    s = f"{GIORNI[dt.weekday()]} {dt.day} {MESI[dt.month - 1]}"
    if dt.year != now.year:
        s += f" {dt.year}"
    if con_ora:
        s += f" · ore {dt:%H:%M}"
    return s


def fetch(url: str) -> bytes:
    if url.startswith("http"):
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}_={int(time.time())}"  # evita copie in cache
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_feed(xml_bytes: bytes):
    root = ET.fromstring(xml_bytes)
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link).strip()
        pub = it.findtext("pubDate") or ""
        body = it.findtext("content:encoded", namespaces=NS) or it.findtext("description") or ""
        text, links = html_to_text_links(body)
        scad_txt, scad_dt = estrai_scadenza(text)
        candidatura, modulo = estrai_link(links)
        try:
            pub_dt = parsedate_to_datetime(pub).astimezone(TZ)
        except Exception:
            pub_dt = None
        scuola, sede = estrai_scuola(text)
        yield {
            "id": guid,
            "title": title,
            "link": link,
            "pub": pub_dt,
            "text": text,
            "classi": estrai_classi(title, text),
            "descrizione": descrizione_classe(title),
            "scadenza": scad_txt,
            "scadenza_dt": scad_dt,
            "scuola": bella_maiuscola(scuola),
            "sede": bella_maiuscola(sede),
            "comune": estrai_comune(scuola, sede, text),
            "ore": estrai_ore(text),
            "periodo": estrai_periodo(text),
            "email": estrai_email(text),
            "candidatura": candidatura,
            "modulo": modulo,
            "testo": testo_pulito(text, links),
        }


def matches(item, classi_filtro):
    if not classi_filtro:
        return True
    return any(c in classi_filtro for c in item["classi"])


def format_message(item, now=None) -> str:
    def esc(s):
        return html.escape(s, quote=False)

    now = now or datetime.now(TZ)
    classi = "/".join(item["classi"])
    emoji, etichetta = urgenza(item.get("scadenza_dt"), now)

    # 1a riga = anteprima della notifica: urgenza + classe + comune, si capisce tutto subito
    prima = " · ".join(x for x in (etichetta, classi, item.get("comune")) if x)
    head = [f"{emoji} <b>{esc(prima)}</b>", ""]
    desc = item.get("descrizione") or ("" if classi else item["title"])
    if classi or desc:
        head.append("📚 " + " · ".join(x for x in (f"<b>{esc(classi)}</b>" if classi else "", esc(desc)) if x))
    if item.get("scuola"):
        head.append(f"🏫 {esc(item['scuola'])}")
    if item.get("sede"):
        head.append(f"📍 {esc(item['sede'])}")
    dettagli = [x for x in (item.get("ore"), item.get("periodo")) if x]
    if dettagli:
        head.append("🕐 " + esc(" · ".join(dettagli)))
    head.append("")
    if item.get("scadenza_dt"):
        con_ora = " ore " in (item.get("scadenza") or "")
        head.append(f"⏰ <b>{data_breve(item['scadenza_dt'], con_ora, now)}</b>")
    else:
        head.append("⏰ <b>Scadenza non trovata: controlla l'avviso</b>")
    if item.get("email"):
        head.append(f"✉️ <code>{esc(item['email'])}</code>")

    testo = item.get("testo") or re.sub(r"Continua a leggere.*$", "", item["text"], flags=re.S).strip()
    limite = 3000
    while True:
        s = testo
        if len(s) > limite:
            s = s[:limite].rsplit(" ", 1)[0] + "…"
        # niente riga vuota prima del riquadro: Telegram aggiunge gia' il suo margine
        parts = head + ([f"<blockquote expandable>{esc(s)}</blockquote>"] if s else [])
        msg = "\n".join(parts)
        # il taglio avviene sul testo prima dell'escape: i tag HTML restano integri
        if len(msg) <= MAX_MSG or limite <= 0:
            return msg
        limite -= 300


def bottoni(item):
    """Righe di bottoni: azioni per candidarsi in alto, avviso completo sotto."""
    riga = []
    if item.get("candidatura"):
        riga.append({"text": "✍️ Candidati", "url": item["candidatura"]})
    if item.get("modulo"):
        riga.append({"text": "📝 Modulo", "url": item["modulo"]})
    righe = [riga] if riga else []
    if item.get("link"):
        righe.append([{"text": "📄 Apri l'avviso", "url": item["link"]}])
    return righe


def is_silenzioso(item, now=None) -> bool:
    """Avvisi gia' scaduti: arrivano senza suono."""
    dt = item.get("scadenza_dt")
    return dt is not None and dt < (now or datetime.now(TZ))


def send_telegram(token, chat_ids, message, righe_bottoni=None, silenzioso=False):
    api = os.getenv("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
    url = f"{api}/bot{token}/sendMessage"
    campi = {
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if silenzioso:
        campi["disable_notification"] = "true"
    varianti = [righe_bottoni or []]
    if righe_bottoni and len(righe_bottoni) > 1:
        # se un link estratto dal testo non piace a Telegram (400), riprova solo con "Apri l'avviso"
        varianti.append(righe_bottoni[-1:])
    for chat in chat_ids:
        for righe in varianti:
            try:
                _post_telegram(url, chat, campi, righe)
                break
            except urllib.error.HTTPError as e:
                if e.code == 400 and righe is not varianti[-1]:
                    print(f"[AVVISO] bottoni rifiutati da Telegram, riprovo senza: "
                          f"{e.read().decode('utf-8', 'replace')[:200]}", file=sys.stderr)
                    continue
                dettaglio = e.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"Telegram HTTP {e.code}: {dettaglio}") from None


def _post_telegram(url, chat, campi, righe):
    dati = {"chat_id": chat, **campi}
    if righe:
        dati["reply_markup"] = json.dumps({"inline_keyboard": righe}, ensure_ascii=False)
    data = urllib.parse.urlencode(dati).encode()
    for tentativo in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
                r.read()
            return
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativo == 0:  # troppi messaggi: aspetta e riprova
                try:
                    attesa = json.load(e)["parameters"]["retry_after"]
                except Exception:
                    attesa = 5
                time.sleep(min(int(attesa), 30))
                continue
            raise


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save_state(path, seen_ids, feeds_init):
    # tieni solo gli ultimi MAX_SEEN id: i feed ne mostrano al massimo qualche decina
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"feeds": sorted(feeds_init), "seen": seen_ids[-MAX_SEEN:]},
                  f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main():
    token = os.getenv("TELEGRAM_TOKEN", "")
    chats = [c.strip() for c in os.getenv("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    classi = {normalizza_classe(c.strip()) for c in os.getenv("CLASSI", "").split(",") if c.strip()}
    dry = os.getenv("DRY_RUN") == "1"
    state_file = os.getenv("STATE_FILE", "seen.json")

    feeds = [f.strip() for f in os.getenv("FEEDS", "").split(",") if f.strip()]
    if not feeds:
        feeds = [FEED_DOCENTI] + ([FEED_ATA] if os.getenv("INCLUDI_ATA") == "1" else [])

    if not dry and (not token or not chats):
        sys.exit("Imposta TELEGRAM_TOKEN e TELEGRAM_CHAT_ID (oppure DRY_RUN=1).")

    def invia(msg, item=None):
        righe = bottoni(item) if item else None
        silenzioso = bool(item) and is_silenzioso(item)
        if dry:
            extra = "".join("\n" + "  ".join(f"[ {b['text']} ] → {b['url']}" for b in r)
                            for r in righe or [])
            print(msg + extra + ("\n(senza suono)" if silenzioso else ""), "\n" + "-" * 60)
        else:
            send_telegram(token, chats, msg, righe, silenzioso)

    prova = os.getenv("PROVA", "").strip()
    if prova.isdigit() and int(prova) >= 1:
        # messaggio di prova: l'N-esimo avviso dal piu' recente (1 = ultimo), stato invariato
        items = [i for url in feeds for i in parse_feed(fetch(url))]
        if not items:
            sys.exit("Nessun avviso nel feed.")
        items.sort(key=lambda i: i["pub"].timestamp() if i["pub"] else 0, reverse=True)
        it = items[min(int(prova), len(items)) - 1]
        invia("🧪 <b>PROVA</b>\n" + format_message(it), it)
        print(f"Messaggio di prova inviato: {it['title']}")
        return

    state = load_state(state_file)
    seen = list((state or {}).get("seen", []))
    seen_set = set(seen)
    # feed gia' "inizializzati": per un feed mai letto con successo (primo avvio,
    # oppure INCLUDI_ATA attivato dopo) gli avvisi esistenti si segnano come visti
    # senza inviarli, per non mandare una raffica di notifiche vecchie.
    if state is None:
        feeds_init = set()
    elif "feeds" in state:
        feeds_init = set(state["feeds"])
    else:  # stato vecchio formato: tutti i feed attuali erano gia' attivi
        feeds_init = set(feeds)

    errori_feed, errori_invio = 0, 0
    tot_nuovi, inviati, silenziati = 0, 0, 0
    cambiato = False

    for url in feeds:
        try:
            items = list(parse_feed(fetch(url)))
        except Exception as e:
            errori_feed += 1
            print(f"[ERRORE] feed {url}: {e}", file=sys.stderr)
            continue

        nuovo_feed = url not in feeds_init
        nuovi = [i for i in items if i["id"] not in seen_set]
        nuovi.sort(key=lambda i: i["pub"].timestamp() if i["pub"] else 0)
        tot_nuovi += len(nuovi)

        if nuovo_feed:
            for it in nuovi:
                seen.append(it["id"])
                seen_set.add(it["id"])
            silenziati += len(nuovi)
            feeds_init.add(url)
            cambiato = True
            print(f"Feed nuovo {url}: segnati come gia' visti {len(nuovi)} avvisi, nessun invio.")
            continue

        # tutti gli avvisi del feed sono nuovi: probabilmente ne abbiamo persi altri
        # (il feed mostra solo gli ultimi N); meglio avvisare.
        if len(items) >= 10 and len(nuovi) == len(items):
            try:
                invia("⚠️ Tutti gli avvisi del feed risultano nuovi: alcuni interpelli "
                      "potrebbero essere sfuggiti. Controlla il sito:\n"
                      + html.escape(url.replace("/feed/", "/")))
            except Exception as e:
                print(f"[ERRORE] invio avviso buchi: {e}", file=sys.stderr)

        for it in nuovi:
            if matches(it, classi):
                try:
                    invia(format_message(it), it)
                    inviati += 1
                except Exception as e:
                    # non segnato come visto: verra' ritentato al prossimo giro
                    errori_invio += 1
                    print(f"[ERRORE] invio {it['id']}: {e}", file=sys.stderr)
                    continue
            seen.append(it["id"])
            seen_set.add(it["id"])
            cambiato = True
            save_state(state_file, seen, feeds_init)  # salva subito: mai doppi invii

    if cambiato:
        save_state(state_file, seen, feeds_init)

    print(f"Nuovi: {tot_nuovi}, inviati: {inviati}, silenziati (feed nuovo): {silenziati}, "
          f"errori feed: {errori_feed}, errori invio: {errori_invio}")

    if errori_feed == len(feeds) or errori_invio:
        sys.exit(1)


if __name__ == "__main__":
    main()
