-- ─────────────────────────────────────────────────────────────
-- CHECK-iO Lead Finder — il bot senza server (Vercel a chiamata)
--
-- Railway si è fermato il 4/12/2026. Il bot ora gira su Vercel solo quando
-- serve: Telegram lo chiama a ogni messaggio (webhook) e Supabase lo sveglia
-- ogni 5 minuti (pg_cron) per giri programmati, segnale di vita e avvisi.
-- Tra una chiamata e l'altra il bot non ricorda nulla: quello che teneva in
-- memoria sta qui.
--   • bot_runtime: giri già fatti oggi, giro richiesto con /cerca, giro da
--     continuare, turno di lavoro in corso (per non sovrapporre due giri),
--     ultime impostazioni viste (per avvisare delle modifiche).
--   • bot_user_state: modifiche in corso di ogni persona (testo da cambiare,
--     recensioni da incollare).
-- Le legge e scrive solo il bot (utente del database): nessun accesso dal web.
-- ─────────────────────────────────────────────────────────────

create table public.bot_runtime (
  key        text primary key check (length(key) between 1 and 80),
  value      jsonb,
  expires_at timestamptz,
  updated_at timestamptz not null default now()
);
alter table public.bot_runtime enable row level security;

create table public.bot_user_state (
  telegram_user_id bigint primary key,
  data             jsonb not null default '{}'::jsonb,
  updated_at       timestamptz not null default now()
);
alter table public.bot_user_state enable row level security;
