-- HR Wishes: the online database. Paste all of this into Supabase > SQL Editor and press Run.
-- It is safe to run again; nothing that is already saved gets lost.

-- ---------- tables ----------

-- Who may use the website. A login that is not in here can see and do nothing.
create table if not exists public.members (
  user_id uuid primary key references auth.users (id) on delete cascade,
  role text not null check (role in ('sender', 'laptop'))
);

-- Filled by the laptop, for choosing who gets a mail. No email addresses and no birthdays.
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
alter table public.mails
  add column if not exists kind text not null default 'message',
  add column if not exists edited_at timestamptz,
  add column if not exists edited_by_email text not null default '',
  add column if not exists cc text[] not null default '{}';  -- who gets a copy: 'all', 'dept:Sales' or 'id:E001'
-- A birthday or anniversary wish may be left empty; the laptop then uses the standard text.
alter table public.mails
  drop constraint if exists mails_kind_check, drop constraint if exists mails_subject_check, drop constraint if exists mails_message_check,
  drop constraint if exists mails_cc_check;
alter table public.mails
  add constraint mails_kind_check check (kind in ('message', 'birthday', 'anniversary', 'wedding', 'festival')),
  add constraint mails_subject_check check (length(btrim(subject)) between (kind in ('message', 'festival'))::int and 200),
  add constraint mails_message_check check (length(btrim(message)) between (kind in ('message', 'festival'))::int and 10000),
  add constraint mails_cc_check check (cardinality(cc) <= 500);
create index if not exists mails_open on public.mails (send_at) where status in ('waiting', 'sending');

-- Today and Upcoming, filled by the laptop. A festival is one line for everyone. The laptop takes out birth years, email
-- addresses and the number of years at the company; the text says [years] instead.
create table if not exists public.wishes (
  key text primary key,
  day date not null,
  occasion text not null,
  name text not null,
  department text not null default '',
  subject text not null default '',
  message text not null default '',
  status text not null default 'ready' check (status in ('ready', 'cancelled', 'scheduled', 'sent', 'skipped', 'failed')),
  send_at timestamptz,
  note text not null default '',
  request jsonb,  -- what someone asked for on the website; the laptop does it and clears this
  request_id uuid,  -- stays, so nobody overwrites a change they have not seen
  changed_by text not null default ''
);
alter table public.wishes add column if not exists cc text[] not null default '{}';
create index if not exists wishes_day on public.wishes (day);

-- What someone asks for on the People and Templates pages, and the laptop's answer. The employee list itself stays on the
-- laptop. What is asked is cleared as soon as the laptop has it, and the page deletes the row when it has the answer.
create table if not exists public.laptop_requests (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  created_by uuid not null default auth.uid() references auth.users (id) on delete cascade,
  action text not null check (length(action) <= 40),
  body jsonb not null default '{}' check (octet_length(body::text) <= 8000000),
  taken boolean not null default false,
  answer jsonb
);

-- One row: when the laptop was last connected.
create table if not exists public.laptop (
  id int primary key default 1 check (id = 1),
  last_seen timestamptz,
  test_mode boolean not null default true
);
alter table public.laptop add column if not exists auto_at text not null default '';  -- when wishes go out by themselves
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

-- last_edit: edited_at as the page last saw it, so nobody overwrites a change they have not seen.
drop function if exists public.edit_mail(uuid, timestamptz, text, text[], text, text, timestamptz);  -- the older one, without CC
create or replace function public.edit_mail(mail_id uuid, last_edit timestamptz, new_kind text, new_recipients text[],
  new_subject text, new_message text, new_send_at timestamptz, new_cc text[] default null) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'sender' then
    raise exception 'You do not have access.';
  end if;
  update public.mails set kind = new_kind, recipients = new_recipients, total = cardinality(new_recipients),
      subject = new_subject, message = new_message, send_at = greatest(new_send_at, now()), cc = coalesce(new_cc, cc),
      edited_at = clock_timestamp(), edited_by_email = coalesce(auth.jwt() ->> 'email', '')
    where id = mail_id and status = 'waiting' and taken_by = '' and edited_at is not distinct from last_edit;
  if found then
    return;
  end if;
  if exists (select from public.mails where id = mail_id and status = 'waiting' and taken_by = '') then
    raise exception 'Someone has just changed this mail. Press Edit on it again to see the new version.';
  end if;
  raise exception 'This mail can no longer be changed. It was cancelled or has already gone out.';
end $$;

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

drop function if exists public.request_wish(text, uuid, text, text, text, timestamptz);  -- the older one, without CC
create or replace function public.request_wish(wish_key text, last_request uuid, action text, new_subject text,
  new_message text, new_send_at timestamptz, new_cc text[] default null) returns void
language plpgsql security definer set search_path = '' as $$
declare
  has_text boolean := action in ('schedule', 'send');
begin
  if public.my_role() is distinct from 'sender' then
    raise exception 'You do not have access.';
  end if;
  if (action in ('schedule', 'send', 'cancel', 'skip', 'unskip')) is not true then
    raise exception 'Unknown action.';
  end if;
  if has_text and (length(btrim(new_subject)) between 1 and 200 and length(btrim(new_message)) between 1 and 10000) is not true then
    raise exception 'Please fill in both the subject and the message.';
  end if;
  if action = 'schedule' and new_send_at is null then
    raise exception 'Choose a time.';
  end if;
  if cardinality(new_cc) > 500 then
    raise exception 'Too many people in CC.';
  end if;
  update public.wishes set request_id = gen_random_uuid(), changed_by = coalesce(auth.jwt() ->> 'email', ''),
      request = case when has_text then jsonb_build_object('action', action, 'subject', new_subject, 'message', new_message,
        'cc', coalesce(new_cc, cc), 'send_at', case when action = 'send' then now() else greatest(new_send_at, now()) end)
        else jsonb_build_object('action', action) end
    where key = wish_key and status <> 'sent' and request_id is not distinct from last_request;
  if found then
    return;
  end if;
  if exists (select from public.wishes where key = wish_key and status = 'sent') then
    raise exception 'This wish has already been sent.';
  elsif exists (select from public.wishes where key = wish_key) then
    raise exception 'Someone has just changed this wish. Choose it in the list again to see the new version.';
  end if;
  raise exception 'This wish is no longer in the list.';
end $$;

drop function if exists public.laptop_seen(boolean);  -- the older one, which did not know about automatic wishes
create or replace function public.laptop_seen(is_test boolean, auto_time text default '') returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'laptop' then
    raise exception 'You do not have access.';
  end if;
  update public.laptop set last_seen = now(), test_mode = is_test, auto_at = auto_time where id = 1;
end $$;

-- Gives the laptop the next request. Something asked for more than 2 minutes ago is not done any more: whoever asked has given up.
create or replace function public.next_request() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  found_one public.laptop_requests;
begin
  if public.my_role() is distinct from 'laptop' then
    raise exception 'You do not have access.';
  end if;
  delete from public.laptop_requests where created_at < now() - interval '15 minutes';
  select * into found_one from public.laptop_requests where not taken and created_at > now() - interval '2 minutes'
    order by created_at limit 1 for update skip locked;
  if not found then
    return null;
  end if;
  update public.laptop_requests set taken = true, body = '{}' where id = found_one.id;
  return jsonb_build_object('id', found_one.id, 'action', found_one.action, 'body', found_one.body);
end $$;

create or replace function public.answer_request(request_id uuid, new_answer jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'laptop' then
    raise exception 'You do not have access.';
  end if;
  update public.laptop_requests set answer = new_answer where id = request_id and taken;
end $$;

-- ---------- who may do what ----------

revoke all on public.members, public.people, public.mails, public.wishes, public.laptop, public.laptop_requests
  from anon, authenticated;
grant select, insert, update, delete on public.people to authenticated;
grant select, insert, update, delete on public.wishes to authenticated;
grant select on public.mails to authenticated;
grant insert (kind, recipients, cc, subject, message, send_at) on public.mails to authenticated;
grant update (status, sent, total, note, taken_by) on public.mails to authenticated;
grant select on public.laptop to authenticated;
grant select, delete on public.laptop_requests to authenticated;
grant insert (id, action, body) on public.laptop_requests to authenticated;

revoke all on function public.my_role(), public.new_mail(), public.cancel_mail(uuid), public.send_again(uuid),
  public.laptop_seen(boolean, text), public.edit_mail(uuid, timestamptz, text, text[], text, text, timestamptz, text[]),
  public.request_wish(text, uuid, text, text, text, timestamptz, text[]), public.next_request(), public.answer_request(uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.my_role(), public.cancel_mail(uuid), public.send_again(uuid),
  public.laptop_seen(boolean, text), public.edit_mail(uuid, timestamptz, text, text[], text, text, timestamptz, text[]),
  public.request_wish(text, uuid, text, text, text, timestamptz, text[]), public.next_request(), public.answer_request(uuid, jsonb)
  to authenticated;

alter table public.members enable row level security;
alter table public.people enable row level security;
alter table public.mails enable row level security;
alter table public.wishes enable row level security;
alter table public.laptop enable row level security;
alter table public.laptop_requests enable row level security;

drop policy if exists "members read people" on public.people;
create policy "members read people" on public.people for select to authenticated
  using ((select public.my_role()) in ('sender', 'laptop'));
drop policy if exists "laptop fills people" on public.people;
create policy "laptop fills people" on public.people for all to authenticated
  using ((select public.my_role()) = 'laptop') with check ((select public.my_role()) = 'laptop');

drop policy if exists "members read wishes" on public.wishes;
create policy "members read wishes" on public.wishes for select to authenticated
  using ((select public.my_role()) in ('sender', 'laptop'));
drop policy if exists "laptop fills wishes" on public.wishes;
create policy "laptop fills wishes" on public.wishes for all to authenticated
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

drop policy if exists "senders use their own requests" on public.laptop_requests;
create policy "senders use their own requests" on public.laptop_requests for all to authenticated
  using ((select public.my_role()) = 'sender' and created_by = (select auth.uid()))
  with check ((select public.my_role()) = 'sender' and created_by = (select auth.uid()));
