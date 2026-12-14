# Bot su Vercel (gratis)

Dal 14/12/2026 il bot di CHECK-iO gira su Vercel (piano gratuito) a chiamata, senza una macchina accesa.

## Come funziona
- **Messaggi e pulsanti**: Telegram chiama `https://<dominio>/api/telegram` (webhook). Il bot risponde e
  si spegne. Il segreto del webhook è nel Vault di Supabase (`checkio_bot_webhook`).
- **Controllo ogni 5 minuti**: Supabase (pg_cron + pg_net) chiama `https://<dominio>/api/tick` con il
  segreto `checkio_bot_tick` (Vault). Il controllo:
  1. scrive il segnale di vita (lo vede il gestionale in Panoramica);
  2. registra il webhook su Telegram se manca o è cambiato;
  3. avvisa il team se le impostazioni sono cambiate dal gestionale;
  4. alle 3 di notte cancella i dati scaduti;
  5. fa il giro: programmato (orari del gestionale, recuperato fino a 45 minuti dopo), chiesto con
     /cerca (parte entro 5 minuti) o il seguito di un giro non finito.
- **Tempo massimo**: Vercel ferma ogni chiamata dopo 300 secondi. Il giro lavora al massimo 230
  secondi; se non finisce, il controllo dopo lo continua senza rifare le ricerche, con le
  schede rimaste (solo tra le 7 e le 21).
- **Memoria**: quello che prima stava nella memoria del programma ora è nel database:
  `bot_runtime` (giri chiesti, turno di lavoro, giri fatti oggi, impostazioni viste) e
  `bot_user_state` (modifiche in corso di ogni persona). Tabelle con sicurezza per righe attiva e
  nessun accesso dalle chiavi pubbliche.

## Fonte delle strutture: OpenStreetMap (gratis)
Senza `GOOGLE_MAPS_API_KEY` il bot cerca su OpenStreetMap: nessuna chiave, nessuna carta, nessuna spesa.
- **Elenco mensile**: il 3 di ogni mese GitHub (`.github/workflows/strutture-osm.yml`) scarica da
  Geofabrik le aree delle zone attive (oggi «centro», dove sono le province toscane), tiene B&B,
  affittacamere, case vacanze e chalet con nome e salva `app/data/osm_strutture.json.gz`; il bot si
  ripubblica da solo. Si può far partire anche a mano: GitHub → Actions → «Strutture da OpenStreetMap»
  → Run workflow. Zone fuori dal centro Italia: aggiungere l'area (`nord-ovest`, `nord-est`, `sud`,
  `isole`) alla riga `AREE` del file.
- **Giri**: il bot cerca nell'elenco (istantaneo). Solo se l'elenco manca usa i server pubblici Overpass,
  spesso sovraccarichi.
- **/analizza**: prima l'elenco per nome e comune, poi Nominatim.
- Niente recensioni né voti: il punteggio si basa su sito, annunci, CIN e canali.
- Dicembre 2026, 7 province toscane: 1.349 strutture, 254 con cellulare, 259 con email, 577 con sito.
- La stessa struttura può comparire due volte sulla mappa: se il sito mostra un CIN già in memoria,
  la seconda si archivia come «doppione».
Con `GOOGLE_MAPS_API_KEY` il bot torna a Google Places (a pagamento oltre 1.000 richieste al mese).

## Variabili del progetto Vercel `check-io-bot`
Le stesse che c'erano su Railway (Settings → Environment Variables, ambiente Production), mai in chat:
`TELEGRAM_BOT_TOKEN`, `DATABASE_URL`, `ANTHROPIC_API_KEY` e le facoltative (`CLAUDE_MODEL`, `TIMEZONE`,
`OWNER_SETUP_CODE`, `GOOGLE_MAPS_API_KEY` solo per tornare a Google).
Dopo averle cambiate: Deployments → ultimo → **Redeploy**.

## Controlli
- Gestionale → Panoramica: «Bot acceso» con l'ultimo segnale di meno di 15 minuti.
- Vercel → check-io-bot → Logs: le chiamate a `/api/tick` (ogni 5 minuti) e `/api/telegram`.
- Supabase → Integrations → Cron: il lavoro `checkio-bot-tick` e l'esito delle ultime esecuzioni.
- Supabase SQL: `select status_code, content::text from net._http_response order by created desc limit 5;`

## In caso di problemi
- Il bot non risponde: controlla le variabili su Vercel e che il lavoro Cron sia attivo.
- Giri fermi: `select * from bot_runtime;` (la riga `giro_in_corso` scade da sola dopo 5 minuti).
- Tornare alla modalità sempre accesa: `python -m app.main` su una macchina, dopo aver tolto il
  webhook (`deleteWebhook`) e fermato il lavoro Cron; mai le due modalità insieme.
