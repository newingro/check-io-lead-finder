# Il bot su Google Cloud (macchina gratuita)

Dal 4 dicembre 2026 il servizio su Railway si è fermato. Il bot ora gira su una macchina
**e2-micro** di Google Cloud, del livello «Always Free»: gratuita se si rispettano tre regole.

1. **Zona**: solo `us-central1` (Iowa), `us-west1` (Oregon) o `us-east1` (South Carolina).
2. **Disco**: «Disco permanente standard», al massimo 30 GB. Il disco «bilanciato», proposto di
   default, si paga.
3. **Una sola** macchina e2-micro nel conto.

La pagina ufficiale dice che l'indirizzo IP esterno della macchina gratuita non si paga, mentre
alcune fonti dicono il contrario (circa 3,65 $ al mese). Per questo il primo passo è un **avviso
di spesa a 1 €**: se compare un costo, arriva un'email e si decide.

## Passi (una volta sola)

### 1. Avviso di spesa
console.cloud.google.com → **Fatturazione** → **Budget e avvisi** → **Crea budget**:
importo **1 €**, avvisi al 50%, 90% e 100%, email al titolare.

### 2. La macchina
**Compute Engine** → **Istanze VM** (se chiede di attivare l'API, conferma) → **Crea istanza**:

| Campo | Valore |
|---|---|
| Nome | `checkio-bot` |
| Regione | `us-central1 (Iowa)` (zona qualsiasi) |
| Configurazione macchina | serie **E2**, tipo **e2-micro** |
| Disco di avvio → Cambia | **Debian GNU/Linux 12 (bookworm)**, tipo **Disco permanente standard**, **30 GB** |
| Firewall | tutto spento (il bot non riceve visite) |

Poi **Crea**.

### 3. Le variabili da Railway
Railway → progetto → servizio del bot → **Variables** → **Raw Editor**: copia tutto il testo.
Se Railway non le mostra più, si rifanno: token del bot da @BotFather (/mybots → API Token),
`DATABASE_URL` da Supabase (Project Settings → Database → Connection string, «Session pooler»),
chiave Anthropic da console.anthropic.com, chiave Google da Cloud Console → Credenziali.

### 4. Installazione
Nella lista delle istanze, accanto a `checkio-bot`, premi **SSH**. Nella finestra nera incolla:

```bash
curl -fsSL https://raw.githubusercontent.com/newingro/check-io-lead-finder/main/deploy/gcp/setup.sh | sudo bash
```

Alla fine lo script chiede le variabili:

```bash
sudo nano /etc/checkio-bot.env
```

Incolla il testo copiato da Railway **sotto** le righe di commento, salva con `Ctrl+O` e `Invio`,
esci con `Ctrl+X`, poi:

```bash
sudo systemctl restart checkio-bot
```

### 5. Railway
Su Railway **cancella il servizio del bot**: due bot con lo stesso token si contendono i
messaggi di Telegram.

## Come funziona

- `checkio-bot.service`: il bot sempre acceso; se si ferma riparte da solo dopo 15 secondi,
  anche dopo un riavvio della macchina.
- `checkio-bot-update.timer`: ogni 5 minuti controlla GitHub; se c'è codice nuovo lo scarica,
  aggiorna le librerie e riavvia il bot (come faceva Railway a ogni pubblicazione).
- Le variabili stanno solo in `/etc/checkio-bot.env` sulla macchina, leggibile solo da root.
- Il bot scrive un segnale di vita ogni 5 minuti: la Panoramica del gestionale mostra se è
  acceso.

Comandi utili nella finestra SSH:

```bash
sudo systemctl status checkio-bot
```

```bash
sudo journalctl -u checkio-bot -n 100
```

Se un giorno il codice su GitHub diventa privato, prima va data alla macchina una chiave di sola
lettura, altrimenti gli aggiornamenti automatici si fermano.
