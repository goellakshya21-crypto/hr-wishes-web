-- HR Wishes: the online database. Paste all of this into Supabase > SQL Editor and press Run.
-- It is safe to run again; nothing that is already saved gets lost.

-- ---------- tables ----------

-- Who may use the website. A login that is not in here can see and do nothing.
create table if not exists public.members (
  user_id uuid primary key references auth.users (id) on delete cascade,
  role text not null
);
alter table public.members add column if not exists owner boolean not null default false;  -- may open Settings
alter table public.members drop constraint if exists members_role_check;
alter table public.members add constraint members_role_check check (role in ('sender', 'laptop', 'server'));

-- "The program" below is what sends the mails: the online one (api/ and engine/), or the older one on a laptop. See engine.

-- Filled by the program, for choosing who gets a mail. No email addresses and no birthdays.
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
  taken_by text not null default ''  -- which program is sending it, so a second one never sends it too
);
alter table public.mails
  add column if not exists kind text not null default 'message',
  add column if not exists edited_at timestamptz,
  add column if not exists edited_by_email text not null default '',
  add column if not exists cc text[] not null default '{}',  -- who gets a copy: 'all', 'dept:Sales' or 'id:E001'
  add column if not exists from_user uuid references auth.users (id) on delete set null;  -- whose mailbox it goes out from: the last one who wrote or changed it
-- A birthday or anniversary wish may be left empty; the program then uses the standard text.
alter table public.mails
  drop constraint if exists mails_kind_check, drop constraint if exists mails_subject_check, drop constraint if exists mails_message_check,
  drop constraint if exists mails_cc_check;
alter table public.mails
  add constraint mails_kind_check check (kind in ('message', 'birthday', 'anniversary', 'wedding', 'festival')),
  add constraint mails_subject_check check (length(btrim(subject)) between (kind in ('message', 'festival'))::int and 200),
  add constraint mails_message_check check (length(btrim(message)) between (kind in ('message', 'festival'))::int and 10000),
  add constraint mails_cc_check check (cardinality(cc) <= 500);
create index if not exists mails_open on public.mails (send_at) where status in ('waiting', 'sending');

-- Today and Upcoming, filled by the program. A festival is one line for everyone. It takes out birth years, email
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
  request jsonb,  -- what someone asked for on the website; the program does it and clears this
  request_id uuid,  -- stays, so nobody overwrites a change they have not seen
  changed_by text not null default ''
);
alter table public.wishes add column if not exists cc text[] not null default '{}';
create index if not exists wishes_day on public.wishes (day);

-- What someone asks for on the People, Templates and Settings pages, and the program's answer. What is asked is cleared as
-- soon as the program has it, and the page deletes the row when it has the answer.
create table if not exists public.laptop_requests (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  created_by uuid not null default auth.uid() references auth.users (id) on delete cascade,
  action text not null check (length(action) <= 40),
  body jsonb not null default '{}' check (octet_length(body::text) <= 8000000),
  taken boolean not null default false,
  answer jsonb
);

-- One row, what the website shows about the program: when it last worked, and what is wrong.
create table if not exists public.laptop (
  id int primary key default 1 check (id = 1),
  last_seen timestamptz,
  test_mode boolean not null default true
);
alter table public.laptop add column if not exists auto_at text not null default '';  -- when wishes go out by themselves
alter table public.laptop
  add column if not exists mailbox text not null default '',  -- the address automatic wishes are sent from
  add column if not exists problem text not null default '';
insert into public.laptop (id) values (1) on conflict (id) do nothing;

-- One row, about the online program. Only one run works at a time: it holds "run" until "until".
create table if not exists public.engine (
  id int primary key default 1 check (id = 1),
  is_on boolean not null default false,  -- false: the laptop sends. true: the online program sends. Never both.
  run uuid,
  until timestamptz,
  next_at timestamptz not null default now()  -- when there is something to do again
);
insert into public.engine (id) values (1) on conflict (id) do nothing;

-- What the online program keeps: the employee list, the texts, the settings, and what was sent. Nobody can read this directly.
-- Also the birthday card, as pictures/birthday.jpg: a picture without a name on it, in base64.
create table if not exists public.files (
  name text primary key,
  content text not null,
  changed_at timestamptz not null default now()
);

-- What was sent long ago.
create table if not exists public.history (
  id bigint generated always as identity primary key,
  saved_at timestamptz not null default now(),
  what text not null,
  content jsonb not null
);

-- The mailbox each person connected, for the website. The sign-in itself is kept in the vault, and goes when the person goes.
create table if not exists public.mailboxes (
  user_id uuid primary key references auth.users (id) on delete cascade,
  address text not null,
  connected boolean not null default true,
  problem text not null default '',
  at timestamptz not null default now()
);

-- Someone is on Microsoft's page to connect a mailbox. Each can be used once, within 10 minutes.
create table if not exists public.sign_ins (
  state text primary key,
  verifier text not null,
  created_at timestamptz not null default now()
);
alter table public.sign_ins add column if not exists user_id uuid references auth.users (id) on delete cascade;

-- The key the database shows when it wakes up the program.
do $$ begin
  if not exists (select from vault.secrets where name = 'hr_wishes_run_key') then
    perform vault.create_secret(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 'hr_wishes_run_key');
  end if;
end $$;

-- ---------- functions ----------

create or replace function public.my_role() returns text
language sql stable security definer set search_path = '' as $$
  select role from public.members where user_id = (select auth.uid())
$$;

create or replace function public.is_owner() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select from public.members where user_id = (select auth.uid()) and role = 'sender' and owner)
$$;

-- The id of whoever asks, if they may send mails.
create or replace function public.sender_id() returns uuid
language sql stable security definer set search_path = '' as $$
  select user_id from public.members where user_id = (select auth.uid()) and role = 'sender'
$$;

-- Whether this is the login of the program that sends at the moment. The other one can do nothing.
create or replace function public.is_program() returns boolean
language sql stable security definer set search_path = '' as $$
  select coalesce(public.my_role() = case when (select is_on from public.engine where id = 1) then 'server' else 'laptop' end, false)
$$;

-- The website only chooses who, what and when. Everything else is filled in here, so it cannot be faked.
create or replace function public.new_mail() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.created_at := now();
  new.created_by := auth.uid();
  new.from_user := auth.uid();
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
      edited_at = clock_timestamp(), edited_by_email = coalesce(auth.jwt() ->> 'email', ''), from_user = auth.uid()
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
  update public.mails set status = 'waiting', send_at = now(), note = '', from_user = auth.uid()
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
      request = case when has_text then jsonb_build_object('action', action, 'by', auth.uid(), 'subject', new_subject, 'message', new_message,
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
  if not public.is_program() then
    raise exception 'You do not have access.';
  end if;
  update public.laptop set last_seen = now(), test_mode = is_test, auto_at = auto_time where id = 1;
end $$;

-- Gives the program the next request. Something asked for more than 2 minutes ago is not done any more: whoever asked has given up.
create or replace function public.next_request() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  found_one public.laptop_requests;
begin
  if not public.is_program() then
    raise exception 'You do not have access.';
  end if;
  delete from public.laptop_requests where created_at < now() - interval '15 minutes';
  select * into found_one from public.laptop_requests where not taken and created_at > now() - interval '2 minutes'
    order by created_at limit 1 for update skip locked;
  if not found then
    return null;
  end if;
  update public.laptop_requests set taken = true, body = '{}' where id = found_one.id;
  return jsonb_build_object('id', found_one.id, 'action', found_one.action, 'body', found_one.body,
    'by', coalesce((select email from auth.users where id = found_one.created_by), ''));
end $$;

create or replace function public.answer_request(request_id uuid, new_answer jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if not public.is_program() then
    raise exception 'You do not have access.';
  end if;
  update public.laptop_requests set answer = new_answer where id = request_id and taken;
end $$;

-- ---------- functions for the online program ----------

-- Asked every minute by the timer (timer.sql), so that the program only starts when there is something to do.
create or replace function public.has_work() returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  e public.engine;
begin
  delete from public.laptop_requests where created_at < now() - interval '15 minutes';
  delete from public.sign_ins where created_at < now() - interval '10 minutes';
  select * into e from public.engine where id = 1;
  if not e.is_on then
    return false;
  end if;
  if e.run is not null then
    return e.until < now();  -- still working, or stopped half way
  end if;
  if e.next_at <= now() or exists (select from public.mails where status = 'waiting' and send_at <= now())
    or exists (select from public.wishes where request is not null)
    or exists (select from public.laptop_requests where not taken and created_at > now() - interval '2 minutes') then
    return true;
  end if;
  update public.laptop set last_seen = now() where id = 1;  -- all is well, there is just nothing to do
  return false;
end $$;

create or replace function public.may_run(given text) returns boolean
language sql stable security definer set search_path = '' as $$
  select coalesce(given = (select decrypted_secret from vault.decrypted_secrets where name = 'hr_wishes_run_key'), false)
$$;

-- Starts a run and gives it the files. The backups of the employee list are only named, because they are rarely needed. Pictures are
-- read one by one when a mail needs them.
create or replace function public.start_run(run_id uuid) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  e public.engine;
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  select * into e from public.engine where id = 1 for update;
  if not e.is_on then
    return '{"state": "off"}';
  end if;
  if e.run is distinct from run_id and e.until > clock_timestamp() then
    return '{"state": "busy"}';
  end if;
  if not public.has_work() and e.run is null then
    return '{"state": "idle"}';
  end if;
  update public.engine set run = run_id, until = clock_timestamp() + interval '3 minutes' where id = 1;
  return jsonb_build_object('state', 'run',
    'files', (select coalesce(jsonb_object_agg(name, content), '{}') from public.files where name not like '%/backups/%' and name not like 'pictures/%'),
    'backups', (select coalesce(jsonb_agg(name order by name), '[]') from public.files where name like '%/backups/%'));
end $$;

-- Saved before each mail goes out. A run that took too long and was replaced by another one is stopped here.
create or replace function public.still_my_run(run_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  update public.engine set until = clock_timestamp() + interval '3 minutes'
    where id = 1 and is_on and run = run_id and public.my_role() = 'server';
  if not found then
    raise exception 'This run has ended.' using errcode = 'HR001';
  end if;
end $$;

create or replace function public.save_files(run_id uuid, changed jsonb, gone text[]) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform public.still_my_run(run_id);
  insert into public.files (name, content) select key, value from jsonb_each_text(changed)
    on conflict (name) do update set content = excluded.content, changed_at = now();
  delete from public.files where name = any(gone);
end $$;

-- Moves what was sent long ago out of the files, in one step.
create or replace function public.keep_history(run_id uuid, old jsonb, changed jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform public.save_files(run_id, changed, '{}');
  insert into public.history (what, content) select key, value from jsonb_each(old);
end $$;

create or replace function public.end_run(run_id uuid, next_run timestamptz, new_problem text default null) returns void
language plpgsql security definer set search_path = '' as $$
begin
  update public.engine set run = null, until = null, next_at = next_run
    where id = 1 and run = run_id and public.my_role() = 'server';
  if found and new_problem is not null then
    update public.laptop set problem = new_problem where id = 1;
  end if;
end $$;

create or replace function public.server_seen(is_test boolean, auto_time text, new_mailbox text, new_problem text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'server' or not public.is_program() then
    raise exception 'You do not have access.';
  end if;
  update public.laptop set last_seen = now(), test_mode = is_test, auto_at = auto_time, mailbox = new_mailbox, problem = new_problem where id = 1;
end $$;

create or replace function public.read_file(file_name text) returns text
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  return (select content from public.files where name = file_name);
end $$;

-- Everyone who may send, with the sign-in of their mailbox if they connected one. The vault keeps those encrypted.
create or replace function public.read_mailboxes() returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  return (select coalesce(jsonb_agg(jsonb_build_object('user', m.user_id, 'email', u.email, 'mailbox', s.decrypted_secret::jsonb) order by m.owner desc, u.email), '[]')
    from public.members m join auth.users u on u.id = m.user_id
    left join vault.decrypted_secrets s on s.name = 'hr_wishes_mailbox:' || m.user_id
    where m.role = 'sender');
end $$;

-- last_id: the one it replaces, so a run never puts back an old sign-in. Empty when someone has just connected the mailbox.
create or replace function public.save_mailbox(for_user uuid, new_mailbox jsonb, last_id text) returns void
language plpgsql security definer set search_path = '' as $$
declare
  secret uuid;
  now_id text;
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  if not exists (select from public.members where user_id = for_user and role = 'sender') then
    return;
  end if;
  select id, decrypted_secret::jsonb ->> 'id' into secret, now_id from vault.decrypted_secrets where name = 'hr_wishes_mailbox:' || for_user;
  if last_id is not null and last_id is distinct from now_id then
    return;
  end if;
  if secret is null then
    perform vault.create_secret(new_mailbox::text, 'hr_wishes_mailbox:' || for_user);
  else
    perform vault.update_secret(secret, new_mailbox::text);
  end if;
  insert into public.mailboxes (user_id, address, connected, problem)
    values (for_user, new_mailbox ->> 'address', coalesce(new_mailbox ->> 'refresh', '') <> '', coalesce(new_mailbox ->> 'problem', ''))
    on conflict (user_id) do update set address = excluded.address, connected = excluded.connected, problem = excluded.problem,
      at = case when last_id is null then now() else public.mailboxes.at end;
  if last_id is null then
    update public.engine set next_at = now() where id = 1;  -- mails may be waiting for it
  end if;
end $$;

create or replace function public.forget_mailbox() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  delete from vault.secrets where name = 'hr_wishes_mailbox:' || old.user_id;
  return old;
end $$;

drop trigger if exists forget_mailbox on public.mailboxes;
create trigger forget_mailbox after delete on public.mailboxes for each row execute function public.forget_mailbox();

create or replace function public.start_sign_in(new_state text, new_verifier text, for_user uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  insert into public.sign_ins (state, verifier, user_id) values (new_state, new_verifier, for_user);
end $$;

create or replace function public.end_sign_in(old_state text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  found_one public.sign_ins;
begin
  if public.my_role() is distinct from 'server' then
    raise exception 'You do not have access.';
  end if;
  delete from public.sign_ins where state = old_state returning * into found_one;
  return case when found_one.user_id is not null and found_one.created_at > now() - interval '10 minutes'
    then jsonb_build_object('verifier', found_one.verifier, 'user', found_one.user_id) end;
end $$;

-- From when there was one mailbox for everyone: it now belongs to the person with that address, or to the only owner.
do $$
declare
  was jsonb := (select decrypted_secret::jsonb from vault.decrypted_secrets where name = 'hr_wishes_mailbox');
  whose uuid;
begin
  if coalesce(was ->> 'refresh', '') = '' or exists (select from public.mailboxes) then
    return;
  end if;
  select m.user_id into whose from public.members m join auth.users u on u.id = m.user_id
    where m.role = 'sender' and (lower(u.email) = lower(was ->> 'address') or m.owner and (select count(*) from public.members where owner) = 1)
    order by lower(u.email) = lower(was ->> 'address') desc limit 1;
  if whose is not null then
    perform vault.create_secret(was::text, 'hr_wishes_mailbox:' || whose);
    insert into public.mailboxes (user_id, address, problem) values (whose, was ->> 'address', coalesce(was ->> 'problem', ''));
  end if;
end $$;

-- ---------- who may do what ----------

revoke all on public.members, public.people, public.mails, public.wishes, public.laptop, public.laptop_requests,
  public.engine, public.files, public.history, public.sign_ins, public.mailboxes from anon, authenticated;
grant select, insert, update, delete on public.people to authenticated;
grant select, insert, update, delete on public.wishes to authenticated;
grant select on public.mails to authenticated;
grant insert (kind, recipients, cc, subject, message, send_at) on public.mails to authenticated;
grant update (status, sent, total, note, taken_by) on public.mails to authenticated;
grant select on public.laptop, public.mailboxes to authenticated;
grant select, delete on public.laptop_requests to authenticated;
grant insert (id, action, body) on public.laptop_requests to authenticated;

revoke all on function public.my_role(), public.new_mail(), public.cancel_mail(uuid), public.send_again(uuid),
  public.laptop_seen(boolean, text), public.edit_mail(uuid, timestamptz, text, text[], text, text, timestamptz, text[]),
  public.request_wish(text, uuid, text, text, text, timestamptz, text[]), public.next_request(), public.answer_request(uuid, jsonb),
  public.is_owner(), public.is_program(), public.start_run(uuid), public.save_files(uuid, jsonb, text[]), public.keep_history(uuid, jsonb, jsonb),
  public.end_run(uuid, timestamptz, text), public.server_seen(boolean, text, text, text), public.read_file(text), public.read_mailboxes(),
  public.save_mailbox(uuid, jsonb, text), public.start_sign_in(text, text, uuid), public.end_sign_in(text), public.sender_id(), public.forget_mailbox(),
  public.has_work(), public.may_run(text), public.still_my_run(uuid) from public, anon, authenticated;
grant execute on function public.my_role(), public.cancel_mail(uuid), public.send_again(uuid),
  public.laptop_seen(boolean, text), public.edit_mail(uuid, timestamptz, text, text[], text, text, timestamptz, text[]),
  public.request_wish(text, uuid, text, text, text, timestamptz, text[]), public.next_request(), public.answer_request(uuid, jsonb),
  public.is_owner(), public.is_program(), public.start_run(uuid), public.save_files(uuid, jsonb, text[]), public.keep_history(uuid, jsonb, jsonb),
  public.end_run(uuid, timestamptz, text), public.server_seen(boolean, text, text, text), public.read_file(text), public.read_mailboxes(),
  public.save_mailbox(uuid, jsonb, text), public.start_sign_in(text, text, uuid), public.end_sign_in(text), public.sender_id() to authenticated;
grant execute on function public.may_run(text) to anon, authenticated;

alter table public.members enable row level security;
alter table public.people enable row level security;
alter table public.mails enable row level security;
alter table public.wishes enable row level security;
alter table public.laptop enable row level security;
alter table public.laptop_requests enable row level security;
alter table public.engine enable row level security;
alter table public.files enable row level security;
alter table public.history enable row level security;
alter table public.sign_ins enable row level security;
alter table public.mailboxes enable row level security;

drop policy if exists "members read people" on public.people;
create policy "members read people" on public.people for select to authenticated
  using (((select public.my_role()) = 'sender' or (select public.is_program())));
drop policy if exists "laptop fills people" on public.people;
create policy "laptop fills people" on public.people for all to authenticated
  using ((select public.is_program())) with check ((select public.is_program()));

drop policy if exists "members read wishes" on public.wishes;
create policy "members read wishes" on public.wishes for select to authenticated
  using (((select public.my_role()) = 'sender' or (select public.is_program())));
drop policy if exists "laptop fills wishes" on public.wishes;
create policy "laptop fills wishes" on public.wishes for all to authenticated
  using ((select public.is_program())) with check ((select public.is_program()));

drop policy if exists "members read mails" on public.mails;
create policy "members read mails" on public.mails for select to authenticated
  using (((select public.my_role()) = 'sender' or (select public.is_program())));
drop policy if exists "senders write mails" on public.mails;
create policy "senders write mails" on public.mails for insert to authenticated
  with check ((select public.my_role()) = 'sender');
drop policy if exists "laptop reports on mails" on public.mails;
create policy "laptop reports on mails" on public.mails for update to authenticated
  using ((select public.is_program())) with check ((select public.is_program()));

drop policy if exists "members see the laptop" on public.laptop;
create policy "members see the laptop" on public.laptop for select to authenticated
  using (((select public.my_role()) = 'sender' or (select public.is_program())));

drop policy if exists "senders see the mailboxes" on public.mailboxes;
create policy "senders see the mailboxes" on public.mailboxes for select to authenticated
  using ((select public.my_role()) = 'sender');

drop policy if exists "senders use their own requests" on public.laptop_requests;
create policy "senders use their own requests" on public.laptop_requests for all to authenticated
  using ((select public.my_role()) = 'sender' and created_by = (select auth.uid()))
  with check ((select public.my_role()) = 'sender' and created_by = (select auth.uid())
    and (action not like 'settings%' or (select public.is_owner())));

-- ---------- from when there was one mailbox for everyone ----------

drop function if exists public.read_mailbox(), public.keep_mailbox(jsonb, text), public.start_sign_in(text, text), public.finish_sign_in(text);
delete from vault.secrets where name = 'hr_wishes_mailbox' and exists (select from public.mailboxes);
