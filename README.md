# Interpelli Ferrara → Telegram

Controlla ogni 5 minuti gli interpelli pubblicati dall'Ufficio Scolastico
di Ferrara (https://fe.istruzioneer.gov.it/category/interpelli_docenti/)
e manda un messaggio Telegram per ogni nuovo avviso, con classe di concorso,
scadenza e link.

## Setup (10 minuti)

1. **Bot Telegram**: su Telegram scrivi a `@BotFather` → `/newbot` → copia il token.
2. **Canale privato** (consigliato: un'unica destinazione, gli iscritti li gestisci tu):
   - Telegram → *Nuovo canale* → tipo **Privato**.
   - *Amministratori → Aggiungi amministratore* → cerca il bot per username →
     lascia attivo solo **Pubblica messaggi**.
   - *Link d'invito → Crea nuovo link* → attiva **Richiedi approvazione admin**.
     Condividi quel link: chi lo apre manda una richiesta, che approvi o rifiuti
     da *Richieste di iscrizione* nel canale. Puoi rendere admin altre persone
     (solo con il permesso *Aggiungi iscritti*) se vuoi che approvino anche loro.
   - **Id del canale**: pubblica un messaggio qualsiasi nel canale, poi apri
     `https://api.telegram.org/bot<TOKEN>/getUpdates` e copia
     `channel_post.chat.id` (un numero che inizia con `-100…`).

   In alternativa, per una chat personale: scrivi un messaggio al bot e copia
   `message.chat.id` dalla stessa pagina.
3. **Repo GitHub privato** con questi file.
4. In *Settings → Secrets and variables → Actions*:
   - Secrets: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` (id del canale `-100…`;
     più id separati da virgola se servono più destinazioni)
   - Secret facoltativo: `CLASSI` es. `A022,ADMM` (assente = tutte le classi).
     Come secret non compare nei log pubblici; funziona anche come variable.
   - Variable facoltativa: `INCLUDI_ATA` = `1` per gli interpelli ATA
5. *Actions → Monitor interpelli Ferrara → Run workflow*.
   Il primo giro segna come già visti gli avvisi esistenti, senza inviarli.
   Lo stesso vale per un feed attivato dopo (es. `INCLUDI_ATA`).

## Cosa arriva su Telegram

Una scheda per ogni nuovo avviso delle classi scelte (`CLASSI`):

```
🔴 SCADE TRA 18 ORE · EEEE · Bondeno   ← si legge già dall'anteprima della notifica

📚 EEEE · Posto comune primaria
🏫 IC “T. Bonati” di Bondeno (FE)
📍 scuola Primaria “C. Battisti” di Bondeno
🕐 24/24 h · dal 01/12 al 17/12/2026 · 17 giorni

⏰ mar 1 dic · ore 12:00
✉️ femm07000r@istruzione.it        ← tocca per copiare
▸ dettagli dell'avviso (tocca per espandere)

[ ✍️ Candidati ]  [ 📝 Modulo ]     ← solo se presenti nell'avviso
[ 📄 Apri l'avviso ]
```

Colori: 🔴 scade entro 24 ore · 🟠 entro 48 ore · 🟢 più avanti ·
⚫ già scaduto · ⚪ scadenza non trovata (controllare l'avviso).
Le righe che lo script non riesce a ricavare dal testo vengono omesse.

- **Candidati** apre direttamente il modulo online della scuola (Spaggiari,
  Nuvola…), **Modulo** la modulistica allegata. Se un link è scritto male
  dalla scuola e Telegram lo rifiuta, il messaggio parte con il solo "Apri l'avviso".
- Gli avvisi con scadenza già passata (es. dopo un'interruzione) arrivano
  comunque, con ⚫ **GIÀ SCADUTO** e senza suono.
- **Prova grafica**: *Actions → Monitor interpelli Ferrara → Run workflow* con
  la spunta "prova" manda nel canale la scheda dell'avviso più recente, con
  l'etichetta 🧪 PROVA, senza modificare lo stato. Nella casella "avviso" puoi
  scegliere un avviso più vecchio (2 = il penultimo, …).
- Se tutti gli avvisi del feed risultano nuovi insieme, arriva anche un avviso:
  il feed mostra solo gli ultimi 10, quindi qualcuno potrebbe essere sfuggito.
- Se un invio non riesce, l'avviso viene ritentato al giro successivo
  (e la run su GitHub risulta fallita, così arriva una mail).

## Test in locale

```bash
python -m unittest discover -s tests -v   # test sui feed salvati in tests/fixtures
DRY_RUN=1 STATE_FILE=/tmp/seen.json python3 monitor.py   # feed reale, senza inviare
```

## Note

- Il repo è **pubblico** perché le Actions dei repo privati hanno 2.000 minuti
  gratuiti al mese e questo monitor ne usa circa 7.000. Token e chat id stanno
  nei secrets, che non sono visibili; nel repo ci sono solo dati pubblici del sito UST.

- I cron di GitHub possono ritardare di qualche minuto nelle ore di punta.
  Per avere tempi più stretti, lo stesso script gira su qualsiasi PC/server
  sempre acceso (cron o Utilità di pianificazione ogni 2-3 minuti).
- GitHub sospende i workflow schedulati dopo 60 giorni senza attività nel repo
  (es. d'estate). Di norma i commit di `seen.json` tengono vivo il repo, ma se
  non escono interpelli per due mesi il workflow si ferma: riattivalo da
  *Actions → Monitor interpelli Ferrara → Enable workflow* a fine agosto.
- Fonte: solo il sito dell'UST di Ferrara. Le scuole pubblicano anche sul proprio
  albo; in pratica l'Ufficio li ripubblica, ma con qualche ora di scarto possibile.
