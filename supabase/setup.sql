-- HR Wishes: the online database. Paste all of this into Supabase > SQL Editor and press Run.
-- It is safe to run again; nothing that is already saved gets lost.

-- ---------- tables ----------

-- Who may use the website. A login that is not in here can see and do nothing.
create table if not exists public.members (
  user_id uuid primary key references auth.users (id) on delete cascade,
  role text not null check (role in ('sender', 'laptop'))
);

-- Filled by the laptop. No email addresses and no birthdays.
create table if not exists public.people (
  employee_id text primary key,
  name text not null,
  department text not null default ''
);

create table if not exists public.mails (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  created_by uuid references auth.users (id) on delete set null,
  created_by_email text not null default '',
  recipients text[] not null check (cardinality(recipients) between 1 and 20000),
  subject text not null,
  message text not null,
  send_at timestamptz not null default now(),
  status text not null default 'waiting'
    check (status in ('waiting', 'sending', 'sent', 'failed', 'missed', 'cancelled')),
  sent int not null default 0,
  total int not null default 0,
  note text not null default '',
  taken_by text not null default ''  -- the laptop that is sending it, so a second one never sends it too
);
alter table public.mails add column if not exists kind text not null default 'message';
-- A birthday or anniversary wish may be left empty; the laptop then uses the standard text.
alter table public.mails
  drop constraint if exists mails_kind_check, drop constraint if exists mails_subject_check, drop constraint if exists mails_message_check;
alter table public.mails
  add constraint mails_kind_check check (kind in ('message', 'birthday', 'anniversary', 'festival')),
  add constraint mails_subject_check check (length(btrim(subject)) between (kind in ('message', 'festival'))::int and 200),
  add constraint mails_message_check check (length(btrim(message)) between (kind in ('message', 'festival'))::int and 10000);
create index if not exists mails_open on public.mails (send_at) where status in ('waiting', 'sending');

-- One row: when the laptop was last connected.
create table if not exists public.laptop (
  id int primary key default 1 check (id = 1),
  last_seen timestamptz,
  test_mode boolean not null default true
);
insert into public.laptop (id) values (1) on conflict (id) do nothing;

-- ---------- functions ----------

create or replace function public.my_role() returns text
language sql stable security definer set search_path = '' as $$
  select role from public.members where user_id = (select auth.uid())
$$;

-- The website only chooses who, what and when. Everything else is filled in here, so it cannot be faked.
create or replace function public.new_mail() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.created_at := now();
  new.created_by := auth.uid();
  new.created_by_email := coalesce(auth.jwt() ->> 'email', '');
  new.send_at := greatest(new.send_at, now());
  new.status := 'waiting';
  new.sent := 0;
  new.total := cardinality(new.recipients);
  new.note := '';
  new.taken_by := '';
  return new;
end $$;

drop trigger if exists new_mail on public.mails;
create trigger new_mail before insert on public.mails for each row execute function public.new_mail();

create or replace function public.cancel_mail(mail_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'sender' then
    raise exception 'You do not have access.';
  end if;
  update public.mails set status = 'cancelled' where id = mail_id and status in ('waiting', 'failed', 'missed');
  if not found then
    raise exception 'This mail can no longer be cancelled.';
  end if;
end $$;

create or replace function public.send_again(mail_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'sender' then
    raise exception 'You do not have access.';
  end if;
  update public.mails set status = 'waiting', send_at = now(), note = ''
    where id = mail_id and status in ('failed', 'missed');
  if not found then
    raise exception 'This mail cannot be sent again.';
  end if;
end $$;

create or replace function public.laptop_seen(is_test boolean) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'laptop' then
    raise exception 'You do not have access.';
  end if;
  update public.laptop set last_seen = now(), test_mode = is_test where id = 1;
end $$;

-- ---------- who may do what ----------

revoke all on public.members, public.people, public.mails, public.laptop from anon, authenticated;
grant select, insert, update, delete on public.people to authenticated;
grant select on public.mails to authenticated;
grant insert (kind, recipients, subject, message, send_at) on public.mails to authenticated;
grant update (status, sent, total, note, taken_by) on public.mails to authenticated;
grant select on public.laptop to authenticated;

revoke all on function public.my_role(), public.new_mail(), public.cancel_mail(uuid), public.send_again(uuid),
  public.laptop_seen(boolean) from public, anon, authenticated;
grant execute on function public.my_role(), public.cancel_mail(uuid), public.send_again(uuid), public.laptop_seen(boolean)
  to authenticated;

alter table public.members enable row level security;
alter table public.people enable row level security;
alter table public.mails enable row level security;
alter table public.laptop enable row level security;

drop policy if exists "members read people" on public.people;
create policy "members read people" on public.people for select to authenticated
  using ((select public.my_role()) in ('sender', 'laptop'));
drop policy if exists "laptop fills people" on public.people;
create policy "laptop fills people" on public.people for all to authenticated
  using ((select public.my_role()) = 'laptop') with check ((select public.my_role()) = 'laptop');

drop policy if exists "members read mails" on public.mails;
create policy "members read mails" on public.mails for select to authenticated
  using ((select public.my_role()) in ('sender', 'laptop'));
drop policy if exists "senders write mails" on public.mails;
create policy "senders write mails" on public.mails for insert to authenticated
  with check ((select public.my_role()) = 'sender');
drop policy if exists "laptop reports on mails" on public.mails;
create policy "laptop reports on mails" on public.mails for update to authenticated
  using ((select public.my_role()) = 'laptop') with check ((select public.my_role()) = 'laptop');

drop policy if exists "members see the laptop" on public.laptop;
create policy "members see the laptop" on public.laptop for select to authenticated
  using ((select public.my_role()) in ('sender', 'laptop'));
