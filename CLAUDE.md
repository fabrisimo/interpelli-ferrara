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
tests/test_monitor.py           # unittest (stdlib) su feed salvati
tests/fixtures/                 # feed reale 27/11/2026 + variante con avviso nuovo
.github/workflows/test.yml      # test a ogni push
seen.json                       # stato: {feeds inizializzati, guid già visti}
README.md                       # setup per l'utente
```

Flusso di `monitor.py`: fetch feed (con parametro anti-cache) → parse RSS →
estrazione classi (`estrai_classi`: titolo, primi 400 char e vicino a "classe di concorso";
normalizza `a-22`→`A022`) e scadenza (`estrai_scadenza`: data+ora vicino a "entro"/"scadenz",
accetta `12:00` e `12.00`) → confronto con
`seen.json` → filtro classi → scheda HTML Telegram (`sendMessage`, max 4096 char)
→ salvataggio stato dopo **ogni** invio (ultimi 500 id). Un invio fallito non segna
l'avviso come visto (verrà ritentato) e fa uscire con codice 1. Avvisi già scaduti
vengono inviati con l'etichetta "GIÀ SCADUTO"; se tutti gli avvisi del feed sono
nuovi insieme si manda un messaggio "potrebbero essere sfuggiti".

**Scheda** (`format_message`), pensata per il colpo d'occhio dal telefono:
1ª riga = anteprima notifica = urgenza + classe + comune (`urgenza()`: 🔴<24h 🟠<48h
🟢 oltre, ⚫ scaduto, ⚪ non trovata; `estrai_comune` su lista `COMUNI` della provincia,
"Ferrara" solo da scuola/sede perché nel testo compare sempre); poi 📚 classe·descrizione
(`descrizione_classe`), 🏫 scuola e 📍 sede (`estrai_scuola` + `bella_maiuscola`),
🕐 ore·periodo·durata (`estrai_ore`, `estrai_periodo`: date numeriche e in lettere,
"N giorni"/"circa N mesi"/"fine anno"), ⏰ scadenza in italiano (`data_breve`, niente
`locale`), ✉️ email in `<code>`; testo senza preambolo né nomi degli allegati
(`testo_pulito`) in `<blockquote expandable>`. Bottoni inline (`bottoni()`):
✍️ Candidati (form esterno: Spaggiari/Nuvola/…), 📝 Modulo (allegato UST con
"modul|domanda|istanza"), 📄 Apri l'avviso. `estrai_link` usa `ripara_url` (spazi,
OCR "spaqqiari"); se Telegram risponde 400 sui bottoni, `send_telegram` riprova
con il solo "Apri l'avviso". Avvisi già scaduti: `disable_notification`. Le righe non estratte si omettono: meglio una riga in meno
che un dato sbagliato. Valori attesi sui 10 avvisi reali in `TestDettagliScheda`.
`PROVA=N` (input `prova` + `avviso` del workflow) invia la scheda dell'N-esimo avviso dal più recente
senza toccare lo stato.

Il **primo avvio** di ogni feed (feed non presente in `seen.json["feeds"]`, anche
se aggiunto dopo, es. `INCLUDI_ATA`) segna tutto come visto senza inviare nulla:
non rompere questo comportamento, eviterebbe una raffica di notifiche vecchie.
Un feed che fallisce non viene segnato come inizializzato; se al primo avvio
falliscono tutti, `seen.json` non viene creato.

## Configurazione (env)
| Variabile | Note |
|---|---|
| `TELEGRAM_TOKEN` | secret GitHub |
| `TELEGRAM_CHAT_ID` | secret: id del canale privato (`-100…`, bot admin con "Pubblica messaggi"); più id separati da virgola |
| `CLASSI` | secret (preferito: nascosto nei log pubblici) o variable, es. `A022,ADMM`; vuoto = tutte |
| `INCLUDI_ATA` | `1` per aggiungere il feed ATA |
| `STATE_FILE` | default `seen.json` |
| `DRY_RUN` | `1` = stampa invece di inviare |
| `FEEDS` | override URL (accetta anche `file://` per i test) |
| `TELEGRAM_API` | override base URL API Telegram (solo test) |
| `PROVA` | `N` = invia la scheda dell'N-esimo avviso (1 = più recente), stato invariato |

## Convenzioni
- Python 3.10+, **nessuna dipendenza esterna** (urllib, xml.etree, html.parser):
  deve girare su un runner GitHub senza `pip install`.
- Messaggi, log, README e commenti in italiano.
- Mai inviare due volte lo stesso avviso: l'id è il `guid` del feed.
- Se un feed fallisce, continuare con gli altri; exit code 1 se falliscono tutti
  o se almeno un invio Telegram fallisce.
- Niente AI/LLM nel percorso critico: i dati sono già strutturati, serve velocità.

## Test
```bash
python -m unittest discover -s tests -v                  # suite su feed salvati
DRY_RUN=1 STATE_FILE=/tmp/seen.json python3 monitor.py   # feed reale, senza inviare
```
Regex verificate sul feed reale del 27/11/2026 (10 avvisi: classi e scadenze tutte
trovate). Quando compare un formato nuovo, aggiungere il caso a `test_varianti_scadenza`
o una fixture nuova.

## Deploy
GitHub Actions, repo **pubblico** `fabrisimo/interpelli-ferrara`: da privato i ~7.000
min/mese di Actions superano i 2.000 gratuiti. Quindi: niente dati personali nel repo
(token e chat id solo nei secrets) e **commit solo con l'email noreply di GitHub**,
mai l'email aziendale. Destinazione: un canale Telegram privato, una sola lettrice;
le classi le sceglie l'admin con il secret `CLASSI`. Cron ogni 5 min
4–22 UTC (= 6:00–23:00 in Italia sia con ora solare che legale), orario di notte.
Il passo di salvataggio stato gira anche se lo script fallisce (`if: always()`). Il workflow committa `seen.json` solo se cambia.
Limiti noti: i cron di GitHub possono ritardare; workflow sospesi dopo 60 giorni
senza attività (es. estate). Per latenze minori, lo stesso script può girare
ogni 2–3 minuti su un PC/server sempre acceso.

## Possibili evoluzioni
- Monitorare anche gli albi online delle singole scuole della provincia
  (pubblicano a volte prima dell'UST; molti usano piattaforme Argo/Spaggiari/Axios).
- Promemoria Telegram poco prima della scadenza.
- Comandi del bot (`/classi A022,ADMM`) per cambiare filtro senza toccare GitHub.
- Riepilogo giornaliero degli interpelli ancora aperti.