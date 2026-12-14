-- ─────────────────────────────────────────────────────────────
-- CHECK-iO Lead Finder — controllo del bot ogni 5 minuti (Supabase → Vercel)
--
-- Non è una migrazione (le prove locali non hanno pg_cron): si esegue una volta
-- nell'SQL Editor di Supabase dopo la prima pubblicazione del progetto Vercel
-- check-io-bot. Il segreto si legge dal Vault a ogni chiamata: nessun valore qui.
--
-- Segreti nel Vault (creati dentro il database, nessuno li vede in chiaro):
--   select vault.create_secret(encode(extensions.gen_random_bytes(32), 'hex'), 'checkio_bot_tick');
--   select vault.create_secret(encode(extensions.gen_random_bytes(32), 'hex'), 'checkio_bot_webhook');
-- ─────────────────────────────────────────────────────────────

create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule(
  'checkio-bot-tick',
  '*/5 * * * *',
  $$
  select net.http_post(
    url := 'https://check-io-bot.vercel.app/api/tick',
    headers := jsonb_build_object(
      'content-type', 'application/json',
      'x-tick-secret', (select decrypted_secret from vault.decrypted_secrets where name = 'checkio_bot_tick')
    ),
    body := '{}'::jsonb,
    timeout_milliseconds := 290000
  );
  $$
);

-- Controlli:
--   select jobname, schedule, active from cron.job;
--   select status, return_message, start_time from cron.job_run_details order by start_time desc limit 5;
--   select status_code, left(content::text, 300), created from net._http_response order by created desc limit 5;
-- Fermarlo: select cron.unschedule('checkio-bot-tick');
