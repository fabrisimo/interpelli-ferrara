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
"""

import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

BASE = "https://fe.istruzioneer.gov.it/category"
FEED_DOCENTI = f"{BASE}/interpelli_docenti/feed/"
FEED_ATA = f"{BASE}/interpelli-personale-ata/feed/"

NS = {"content": "http://purl.org/rss/1.0/modules/content/"}
UA = "Mozilla/5.0 (compatible; interpelli-ferrara-monitor/1.0)"

# Codici classe di concorso: A022, B015, AB24, ADMM, ADEE, AAAA, EEEE...
RE_CLASSE = re.compile(r"\b(?:[A-Z]{2}\d{2}|[AB]-?\d{2,3}|AD[A-Z]{2}|AAAA|EEEE)\b")
RE_SCADENZA = re.compile(
    r"(entro[^.]{0,80}?\d{1,2}[/.]\d{1,2}[/.]\d{2,4}[^.]{0,30})", re.IGNORECASE
)


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)

    def text(self):
        raw = "".join(self.parts)
        lines = [re.sub(r"\s+", " ", l).strip() for l in raw.splitlines()]
        return "\n".join(l for l in lines if l)


def html_to_text(s: str) -> str:
    p = _TextExtractor()
    p.feed(s or "")
    return p.text()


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
        text = html_to_text(body)
        classi = sorted(set(RE_CLASSE.findall(title)) | set(RE_CLASSE.findall(text[:400])))
        m = RE_SCADENZA.search(text)
        try:
            pub_dt = parsedate_to_datetime(pub).astimezone()
        except Exception:
            pub_dt = None
        yield {
            "id": guid,
            "title": title,
            "link": link,
            "pub": pub_dt,
            "text": text,
            "classi": [c.replace("-", "") for c in classi],
            "scadenza": m.group(1).strip() if m else None,
        }


def matches(item, classi_filtro):
    if not classi_filtro:
        return True
    return any(c in classi_filtro for c in item["classi"])


def format_message(item) -> str:
    def esc(s):
        return html.escape(s, quote=False)

    lines = [f"🔔 <b>{esc(item['title'])}</b>"]
    if item["pub"]:
        lines.append(f"🗓 Pubblicato: {item['pub']:%d/%m/%Y %H:%M}")
    if item["scadenza"]:
        lines.append(f"⏰ <b>{esc(item['scadenza'])}</b>")
    snippet = item["text"]
    snippet = re.sub(r"Continua a leggere.*$", "", snippet, flags=re.S).strip()
    if len(snippet) > 1200:
        snippet = snippet[:1200].rsplit(" ", 1)[0] + "…"
    if snippet:
        lines.append("")
        lines.append(esc(snippet))
    lines.append("")
    lines.append(f'👉 <a href="{esc(item["link"])}">Apri l\'avviso</a>')
    return "\n".join(lines)[:4000]


def send_telegram(token, chat_ids, message):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for chat in chat_ids:
        data = urllib.parse.urlencode({
            "chat_id": chat,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        req = urllib.request.Request(url, data=data)
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save_state(path, seen_ids):
    # tieni solo gli ultimi 500 id: i feed ne mostrano al massimo qualche decina
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"seen": seen_ids[-500:]}, f, ensure_ascii=False, indent=1)


def main():
    token = os.getenv("TELEGRAM_TOKEN", "")
    chats = [c.strip() for c in os.getenv("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    classi = {c.strip().upper() for c in os.getenv("CLASSI", "").split(",") if c.strip()}
    dry = os.getenv("DRY_RUN") == "1"
    state_file = os.getenv("STATE_FILE", "seen.json")

    feeds = [f.strip() for f in os.getenv("FEEDS", "").split(",") if f.strip()]
    if not feeds:
        feeds = [FEED_DOCENTI] + ([FEED_ATA] if os.getenv("INCLUDI_ATA") == "1" else [])

    if not dry and (not token or not chats):
        sys.exit("Imposta TELEGRAM_TOKEN e TELEGRAM_CHAT_ID (oppure DRY_RUN=1).")

    state = load_state(state_file)
    first_run = state is None
    seen = list((state or {}).get("seen", []))
    seen_set = set(seen)

    items, errors = [], 0
    for url in feeds:
        try:
            items.extend(parse_feed(fetch(url)))
        except Exception as e:
            errors += 1
            print(f"[ERRORE] {url}: {e}", file=sys.stderr)

    nuovi = [i for i in items if i["id"] not in seen_set]
    nuovi.sort(key=lambda i: i["pub"].timestamp() if i["pub"] else 0)

    inviati = 0
    for it in nuovi:
        if not first_run and matches(it, classi):
            msg = format_message(it)
            if dry:
                print(msg, "\n" + "-" * 60)
            else:
                send_telegram(token, chats, msg)
            inviati += 1
        seen.append(it["id"])
        seen_set.add(it["id"])

    save_state(state_file, seen)

    if first_run:
        print(f"Primo avvio: segnati come gia' visti {len(nuovi)} interpelli esistenti, nessun invio.")
    else:
        print(f"Nuovi: {len(nuovi)}, inviati: {inviati}, errori feed: {errors}")

    if errors == len(feeds):
        sys.exit(1)


if __name__ == "__main__":
    main()
