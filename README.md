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
   - Variables (facoltative): `CLASSI` es. `A022,ADMM` (vuoto = tutte),
     `INCLUDI_ATA` = `1` per gli interpelli ATA
5. *Actions → Monitor interpelli Ferrara → Run workflow*.
   Il primo giro segna come già visti gli avvisi esistenti, senza inviarli.
   Lo stesso vale per un feed attivato dopo (es. `INCLUDI_ATA`).

## Cosa arriva su Telegram

- Un messaggio per ogni nuovo avviso che corrisponde alle classi scelte.
- Gli avvisi con scadenza già passata (es. dopo un'interruzione) arrivano
  comunque, marcati **⚠️ GIÀ SCADUTO**.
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

- I cron di GitHub possono ritardare di qualche minuto nelle ore di punta.
  Per avere tempi più stretti, lo stesso script gira su qualsiasi PC/server
  sempre acceso (cron o Utilità di pianificazione ogni 2-3 minuti).
- GitHub sospende i workflow schedulati dopo 60 giorni senza attività nel repo
  (es. d'estate). Di norma i commit di `seen.json` tengono vivo il repo, ma se
  non escono interpelli per due mesi il workflow si ferma: riattivalo da
  *Actions → Monitor interpelli Ferrara → Enable workflow* a fine agosto.
- Fonte: solo il sito dell'UST di Ferrara. Le scuole pubblicano anche sul proprio
  albo; in pratica l'Ufficio li ripubblica, ma con qualche ora di scarto possibile.
