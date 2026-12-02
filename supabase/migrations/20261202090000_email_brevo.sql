-- ─────────────────────────────────────────────────────────────
-- CHECK-iO Lead Finder — email di primo contatto con Brevo
--
-- Il radar mette in coda le strutture con email (affitto breve provato,
-- senza cellulare: quelle col cellulare vanno su WhatsApp). Il titolare
-- legge ogni email nel gestionale e la invia con un pulsante: parte da
-- Brevo (info@check-io.it). Regole:
--   • un indirizzo riceve il primo contatto una volta sola (indice unico);
--   • massimo N invii al giorno (Impostazioni, 0–300: il piano gratuito
--     di Brevo arriva a 300 al giorno);
--   • chi si disiscrive, rimbalza o segnala spam finisce in opt_out e
--     non viene più contattato da nessun canale.
-- Il web legge il registro (solo il titolare) e lo modifica solo con le
-- funzioni qui sotto, che controllano chi chiede.
-- ─────────────────────────────────────────────────────────────

alter table public.finder_settings
  add column email_daily_limit smallint not null default 20 check (email_daily_limit between 0 and 300);

create table public.email_sends (
  id                uuid primary key default gen_random_uuid(),
  property_id       uuid references public.properties(id) on delete set null,
  property_name     text not null check (length(property_name) between 1 and 200),
  to_email          text not null check (length(to_email) between 3 and 320),
  email_normalized  text not null check (email_normalized = lower(email_normalized)),
  note              text not null default '' check (length(note) <= 600),
  subject           text check (length(subject) <= 200),
  body              text check (length(body) <= 8000),
  status            text not null default 'in_coda' check (status in (
                      'in_coda', 'invio', 'inviata', 'consegnata', 'aperta', 'cliccata',
                      'rimbalzata', 'spam', 'disiscritto', 'errore', 'scartata')),
  -- 64 caratteri esadecimali da due UUID casuali: link di disiscrizione non indovinabile
  unsubscribe_token text not null unique
                      default replace(gen_random_uuid()::text, '-', '') || replace(gen_random_uuid()::text, '-', ''),
  brevo_message_id  text,
  error             text check (length(error) <= 500),
  sent_by           uuid references public.lead_finders(id) on delete set null,
  sent_by_name      text,
  queued_at         timestamptz not null default now(),
  sent_at           timestamptz,
  last_event_at     timestamptz,
  unsubscribed_at   timestamptz,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now()
);
create unique index email_sends_email_key on public.email_sends (email_normalized);
create unique index email_sends_message_key on public.email_sends (brevo_message_id) where brevo_message_id is not null;
create index email_sends_status_idx on public.email_sends (status, queued_at);
create index email_sends_sent_idx on public.email_sends (sent_at) where sent_at is not null;
create trigger email_sends_updated_at before update on public.email_sends
  for each row execute function public.set_updated_at();

alter table public.email_sends enable row level security;
grant select on public.email_sends to authenticated;
create policy "email: le vede solo il titolare" on public.email_sends for select to authenticated
  using ((select private.is_owner()));

-- ── Invii di oggi (giorno italiano) ──────────────────────────
create or replace function private.email_sent_today() returns integer
language sql stable security definer set search_path = '' as $$
  select count(*)::integer from public.email_sends
  where sent_at >= (date_trunc('day', now() at time zone 'Europe/Rome') at time zone 'Europe/Rome')
     or status = 'invio'
$$;
revoke all on function private.email_sent_today() from public, anon;

create or replace function public.email_oggi() returns table (inviate integer, limite integer)
language sql stable security definer set search_path = '' as $$
  select private.email_sent_today(), (select email_daily_limit from public.finder_settings where id = 1)::integer
  where private.is_owner()
$$;

-- ── 1. Prenota l'invio (prima di chiamare Brevo) ─────────────
-- Controlla titolare, stato della riga, esclusioni e limite del giorno; segna la riga «invio».
-- Nessuna riga restituita = l'indirizzo ha chiesto di non essere contattato: l'email viene scartata.
create or replace function public.email_prenota(p_id uuid, p_subject text, p_body text)
returns table (to_email text, unsubscribe_token text, property_name text)
language plpgsql security definer set search_path = '' as $$
declare
  me uuid := private.current_member_id();
  me_name text;
  row_ record;
  daily integer;
begin
  if not private.is_owner() then
    raise exception 'Solo il titolare invia le email' using errcode = '42501';
  end if;
  if length(trim(coalesce(p_subject, ''))) not between 3 and 200 or length(trim(coalesce(p_body, ''))) not between 50 and 8000 then
    raise exception 'Oggetto o testo non validi' using errcode = '22023';
  end if;
  -- un invio alla volta: il conteggio del giorno resta giusto anche con due clic insieme
  perform pg_advisory_xact_lock(hashtext('checkio_email_invio'));
  select e.* into row_ from public.email_sends e where e.id = p_id for update;
  if row_.id is null or row_.status not in ('in_coda', 'errore') then
    raise exception 'Email non più da inviare' using errcode = 'P0002';
  end if;
  if exists (select 1 from public.opt_out o where o.email_normalized = row_.email_normalized) then
    update public.email_sends set status = 'scartata', error = 'Ha chiesto di non essere contattato' where id = p_id;
    return;
  end if;
  select email_daily_limit into daily from public.finder_settings where id = 1;
  if private.email_sent_today() >= daily then
    raise exception 'Limite di email di oggi raggiunto' using errcode = '54000';
  end if;
  select name into me_name from public.lead_finders where id = me;
  update public.email_sends
     set status = 'invio', subject = trim(p_subject), body = p_body, error = null,
         sent_by = me, sent_by_name = me_name
   where id = p_id;
  return query select row_.to_email, row_.unsubscribe_token, row_.property_name;
end;
$$;

-- ── 2. Esito della chiamata a Brevo ──────────────────────────
create or replace function public.email_esito(p_id uuid, p_message_id text, p_error text default null)
returns void
language plpgsql security definer set search_path = '' as $$
declare
  me uuid := private.current_member_id();
  me_name text;
  row_ record;
  prop record;
begin
  if not private.is_owner() then
    raise exception 'Solo il titolare invia le email' using errcode = '42501';
  end if;
  select e.* into row_ from public.email_sends e where e.id = p_id and e.status = 'invio' for update;
  if row_.id is null then
    raise exception 'Invio non prenotato' using errcode = 'P0002';
  end if;
  if p_error is not null or nullif(trim(coalesce(p_message_id, '')), '') is null then
    update public.email_sends set status = 'errore', error = left(coalesce(p_error, 'Brevo non ha confermato'), 500)
     where id = p_id;
    return;
  end if;
  select name into me_name from public.lead_finders where id = me;
  update public.email_sends
     set status = 'inviata', sent_at = now(), brevo_message_id = left(trim(p_message_id), 300)
   where id = p_id;
  select id, status into prop from public.properties where id = row_.property_id;
  if prop.id is not null then
    update public.properties
       set status = 'contattato', channel = 'email', contacted_at = now(), assigned_to = coalesce(assigned_to, me)
     where id = prop.id;
    insert into public.property_events (property_id, actor_id, actor_label, source, event_type, from_status, to_status, details)
    values (prop.id, me, coalesce(me_name, 'gestionale'), 'gestionale', 'email_inviata', prop.status, 'contattato',
            jsonb_build_object('a', row_.to_email));
  end if;
end;
$$;

-- ── 3. Il titolare scarta un'email in coda ───────────────────
create or replace function public.email_scarta(p_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare
  me uuid := private.current_member_id();
  me_name text;
  row_ record;
  prop record;
begin
  if not private.is_owner() then
    raise exception 'Solo il titolare gestisce le email' using errcode = '42501';
  end if;
  select e.* into row_ from public.email_sends e where e.id = p_id and e.status in ('in_coda', 'errore') for update;
  if row_.id is null then
    raise exception 'Email non più in coda' using errcode = 'P0002';
  end if;
  update public.email_sends set status = 'scartata' where id = p_id;
  select id, status into prop from public.properties where id = row_.property_id;
  if prop.id is not null and prop.status = 'proposto' then
    select name into me_name from public.lead_finders where id = me;
    update public.properties set status = 'scartato', discard_reason = 'email_scartata' where id = prop.id;
    insert into public.property_events (property_id, actor_id, actor_label, source, event_type, from_status, to_status, details)
    values (prop.id, me, coalesce(me_name, 'gestionale'), 'gestionale', 'email_scartata', prop.status, 'scartato', '{}'::jsonb);
  end if;
end;
$$;

-- ── 4. Esiti che arrivano da Brevo (consegna, apertura, rimbalzo…) ──
-- p_events: [{"messageId": "<…>", "event": "delivered", "date": "2026-12-02T10:00:00+01:00"}, …]
-- Lo stato sale solo (inviata < consegnata < aperta < cliccata < rimbalzata/spam/disiscritto).
create or replace function private.email_rank(p_status text) returns integer
language sql immutable set search_path = '' as $$
  select case p_status
    when 'inviata' then 1 when 'consegnata' then 2 when 'aperta' then 3 when 'cliccata' then 4
    when 'rimbalzata' then 5 when 'spam' then 6 when 'disiscritto' then 7 else 0 end
$$;

create or replace function public.email_eventi(p_events jsonb) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  ev jsonb;
  new_status text;
  row_ record;
  changed integer := 0;
begin
  if not private.is_owner() then
    raise exception 'Solo il titolare gestisce le email' using errcode = '42501';
  end if;
  if jsonb_typeof(p_events) <> 'array' or jsonb_array_length(p_events) > 5000 then
    raise exception 'Esiti non validi' using errcode = '22023';
  end if;
  for ev in select * from jsonb_array_elements(p_events) loop
    new_status := case ev ->> 'event'
      when 'delivered' then 'consegnata'
      when 'opened' then 'aperta' when 'uniqueOpened' then 'aperta'
      when 'clicks' then 'cliccata'
      when 'hardBounces' then 'rimbalzata' when 'invalid' then 'rimbalzata' when 'blocked' then 'rimbalzata'
      when 'spam' then 'spam'
      when 'unsubscribed' then 'disiscritto'
      else null end;
    continue when new_status is null;
    select e.* into row_ from public.email_sends e where e.brevo_message_id = ev ->> 'messageId' for update;
    continue when row_.id is null or private.email_rank(row_.status) = 0
               or private.email_rank(new_status) <= private.email_rank(row_.status);
    update public.email_sends set status = new_status, last_event_at = now() where id = row_.id;
    changed := changed + 1;
    if new_status in ('rimbalzata', 'spam', 'disiscritto') then
      insert into public.opt_out (email_normalized, reason)
      values (row_.email_normalized, 'email ' || new_status)
      on conflict (email_normalized) where email_normalized is not null do nothing;
      if new_status in ('spam', 'disiscritto') and row_.property_id is not null then
        update public.properties set status = 'perso', discard_reason = 'opt_out' where id = row_.property_id;
        insert into public.property_events (property_id, actor_label, source, event_type, to_status, details)
        values (row_.property_id, 'Brevo', 'gestionale', 'email_' || new_status, 'perso', '{}'::jsonb);
      end if;
    end if;
  end loop;
  return changed;
end;
$$;

-- ── 5. Disiscrizione dal link nell'email (chi riceve non ha un account) ──
-- La chiama solo il server del gestionale (chiave segreta), mai il browser.
create or replace function public.email_disiscrivi(p_token text) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  row_ record;
begin
  if coalesce(p_token, '') !~ '^[0-9a-f]{64}$' then
    return false;
  end if;
  select e.* into row_ from public.email_sends e where e.unsubscribe_token = p_token for update;
  if row_.id is null then
    return false;
  end if;
  insert into public.opt_out (email_normalized, reason)
  values (row_.email_normalized, 'disiscrizione dal link nell''email')
  on conflict (email_normalized) where email_normalized is not null do nothing;
  if row_.status <> 'disiscritto' then
    update public.email_sends set status = 'disiscritto', unsubscribed_at = now() where id = row_.id;
    if row_.property_id is not null then
      update public.properties set status = 'perso', discard_reason = 'opt_out' where id = row_.property_id;
      insert into public.property_events (property_id, actor_label, source, event_type, to_status, details)
      values (row_.property_id, 'destinatario', 'gestionale', 'email_disiscritto', 'perso', '{}'::jsonb);
    end if;
  end if;
  return true;
end;
$$;

revoke all on function public.email_oggi(), public.email_prenota(uuid, text, text), public.email_esito(uuid, text, text),
  public.email_scarta(uuid), public.email_eventi(jsonb), public.email_disiscrivi(text) from public, anon;
grant execute on function public.email_oggi(), public.email_prenota(uuid, text, text), public.email_esito(uuid, text, text),
  public.email_scarta(uuid), public.email_eventi(jsonb) to authenticated;
revoke all on function public.email_disiscrivi(text) from authenticated;
grant execute on function public.email_disiscrivi(text) to service_role;
revoke all on function private.email_rank(text) from public, anon;
revoke all on function private.email_sent_today() from authenticated;

-- ── Strutture scartate solo perché senza cellulare ma con email ──
-- Tornano «nuove»: il radar le analizza e, se adatte, le mette in coda email.
insert into public.property_events (property_id, actor_label, source, event_type, from_status, to_status, details)
select id, 'bot', 'bot', 'rimessa_in_ricerca', status, 'nuovo', '{"motivo": "canale email"}'::jsonb
from public.properties
where status = 'scartato' and discard_reason = 'senza_cellulare' and email_normalized is not null and archived_at is null;
update public.properties set status = 'nuovo', discard_reason = null
where status = 'scartato' and discard_reason = 'senza_cellulare' and email_normalized is not null and archived_at is null;
