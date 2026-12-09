-- ─────────────────────────────────────────────────────────────
-- CHECK-iO Lead Finder — limite giornaliero di Google e segnale di vita del bot
--
-- 1. Il progetto Google Cloud ha una quota di circa 100 ricerche al giorno:
--    il 4/12/2026 è stata superata (giri + /cerca dei commerciali) e Google ha
--    risposto 429 per il resto della giornata. Il bot ora si ferma prima.
-- 2. Il bot scrive qui ogni 5 minuti: il gestionale mostra se è acceso.
--    (Dal 4/12 sera il bot era spento e nessuno se n'è accorto.)
-- ─────────────────────────────────────────────────────────────

alter table public.finder_settings
  add column google_daily_requests integer not null default 100
    check (google_daily_requests between 0 and 100000);

create table public.bot_heartbeat (
  id         smallint primary key default 1 check (id = 1),
  seen_at    timestamptz not null default now(),
  started_at timestamptz
);
alter table public.bot_heartbeat enable row level security;
grant select on public.bot_heartbeat to authenticated;
create policy "segnale del bot: lo vede il team" on public.bot_heartbeat for select to authenticated
  using ((select private.is_member()));
