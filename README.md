# Interpelli Ferrara → Telegram

Controlla ogni 5 minuti gli interpelli pubblicati dall'Ufficio Scolastico
di Ferrara (https://fe.istruzioneer.gov.it/category/interpelli_docenti/)
e manda un messaggio Telegram per ogni nuovo avviso, con scadenza e link.

## Setup (10 minuti)

1. **Bot Telegram**: su Telegram scrivi a `@BotFather` → `/newbot` → copia il token.
2. **Chat id**: la tua ragazza (e tu, se vuoi) scrive un messaggio qualsiasi al bot,
   poi apri `https://api.telegram.org/bot<TOKEN>/getUpdates` e copia `chat.id`.
3. **Repo GitHub privato** con questi file.
4. In *Settings → Secrets and variables → Actions*:
   - Secrets: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` (più id separati da virgola)
   - Variables (facoltative): `CLASSI` es. `A022,A012` (vuoto = tutte),
     `INCLUDI_ATA` = `1` per gli interpelli ATA
5. *Actions → Monitor interpelli Ferrara → Run workflow*.
   Il primo giro segna come già visti gli avvisi esistenti, senza inviarli.

## Test in locale

```bash
DRY_RUN=1 python3 monitor.py      # stampa invece di inviare
```

## Note

- I cron di GitHub possono ritardare di qualche minuto nelle ore di punta.
  Per avere tempi più stretti, lo stesso script gira su qualsiasi PC/server
  sempre acceso (cron o Utilità di pianificazione ogni 2-3 minuti).
- GitHub sospende i workflow schedulati dopo 60 giorni senza attività nel repo
  (es. d'estate): in quel caso basta riattivarlo dalla tab Actions.
- Fonte: solo il sito dell'UST di Ferrara. Le scuole pubblicano anche sul proprio
  albo; in pratica l'Ufficio li ripubblica, ma con qualche ora di scarto possibile.
