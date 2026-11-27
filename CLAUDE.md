# CLAUDE.md — Monitor interpelli Ferrara

## Scopo
Notificare su Telegram, il prima possibile, ogni nuovo **interpello** (avviso di
supplenza docenti) pubblicato per la provincia di Ferrara, così l'utente finale
(una docente) può candidarsi tra i primi. Molti interpelli scadono in meno di 24 ore:
la latenza è il requisito principale.

Ispirazione: tinterpello.it / docenti.it / madscuola.it, ma limitato a Ferrara,
personale e gratuito.

## Fonte dati
Sito WordPress dell'Ufficio Scolastico Territoriale (UST) di Ferrara, che
ripubblica gli interpelli delle scuole della provincia:

- Docenti: `https://fe.istruzioneer.gov.it/category/interpelli_docenti/feed/`
- ATA:     `https://fe.istruzioneer.gov.it/category/interpelli-personale-ata/feed/`

Feed RSS 2.0 standard WordPress. Per ogni `item`: `title`, `link`, `guid`,
`pubDate`, `category`, `description`, `content:encoded` (HTML completo dell'avviso).
I titoli seguono lo schema
`Interpello per (una) supplenza su classe di concorso <CODICE> – <descrizione>`.
Il testo contiene scuola, plesso, periodo, ore e scadenza
(es. "entro le ore 10:00 del 20/11/2026").

Codici classe di concorso: `A022`, `A027`, `B015`, `AB24`, `BB02`, sostegno
`ADAA/ADEE/ADMM/ADSS`, posto comune `AAAA` (infanzia) / `EEEE` (primaria).
Attenzione: a volte titolo e testo riportano classi diverse (errore della scuola):
il filtro considera entrambi.

Alternativa disponibile se serve: REST API WordPress
`/wp-json/wp/v2/posts?categories=<id>` (id da `/wp-json/wp/v2/categories?slug=interpelli_docenti`).

## Struttura
```
monitor.py                      # tutto lo script, solo libreria standard
.github/workflows/monitor.yml   # cron GitHub Actions + commit di seen.json
seen.json                       # stato: guid già visti (creato al primo run)
README.md                       # setup per l'utente
```

Flusso di `monitor.py`: fetch feed (con parametro anti-cache) → parse RSS →
estrazione classi (regex `RE_CLASSE`) e scadenza (`RE_SCADENZA`) → confronto con
`seen.json` → filtro classi → messaggio HTML Telegram (`sendMessage`, max 4096 char)
→ salvataggio stato (ultimi 500 id).

Il **primo avvio** (nessun `seen.json`) segna tutto come visto senza inviare nulla:
non rompere questo comportamento, eviterebbe una raffica di notifiche vecchie.

## Configurazione (env)
| Variabile | Note |
|---|---|
| `TELEGRAM_TOKEN` | secret GitHub |
| `TELEGRAM_CHAT_ID` | secret, più id separati da virgola |
| `CLASSI` | variable, es. `A022,ADMM`; vuoto = tutte |
| `INCLUDI_ATA` | `1` per aggiungere il feed ATA |
| `STATE_FILE` | default `seen.json` |
| `DRY_RUN` | `1` = stampa invece di inviare |
| `FEEDS` | override URL (accetta anche `file://` per i test) |

## Convenzioni
- Python 3.10+, **nessuna dipendenza esterna** (urllib, xml.etree, html.parser):
  deve girare su un runner GitHub senza `pip install`.
- Messaggi, log, README e commenti in italiano.
- Mai inviare due volte lo stesso avviso: l'id è il `guid` del feed.
- Se un feed fallisce, continuare con gli altri; exit code 1 solo se falliscono tutti.
- Niente AI/LLM nel percorso critico: i dati sono già strutturati, serve velocità.

## Test
Non c'è suite di test: si testa con feed finti in locale.
```bash
FEEDS=file:///tmp/feed1.xml DRY_RUN=1 python3 monitor.py   # primo avvio: nessun invio
FEEDS=file:///tmp/feed2.xml DRY_RUN=1 python3 monitor.py   # mostra solo i nuovi
FEEDS=file:///tmp/feed2.xml DRY_RUN=1 CLASSI=A022 python3 monitor.py
DRY_RUN=1 python3 monitor.py                               # feed reale, senza inviare
```
Il codice è stato provato solo su feed sintetici: **al primo lavoro verificare
sul feed reale** che parsing, regex classe e regex scadenza funzionino, e
correggere le regex sui casi veri.

## Deploy
GitHub Actions, repo privato. Cron ogni 5 min 6:00–23:00 ora italiana,
orario di notte. Il workflow committa `seen.json` solo se cambia.
Limiti noti: i cron di GitHub possono ritardare; workflow sospesi dopo 60 giorni
senza attività (es. estate). Per latenze minori, lo stesso script può girare
ogni 2–3 minuti su un PC/server sempre acceso.

## Possibili evoluzioni
- Monitorare anche gli albi online delle singole scuole della provincia
  (pubblicano a volte prima dell'UST; molti usano piattaforme Argo/Spaggiari/Axios).
- Promemoria Telegram poco prima della scadenza.
- Comandi del bot (`/classi A022,ADMM`) per cambiare filtro senza toccare GitHub.
- Riepilogo giornaliero degli interpelli ancora aperti.