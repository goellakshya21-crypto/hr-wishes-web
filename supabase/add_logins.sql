-- Gives logins access. First create them in Supabase > Authentication > Users > Add user.
-- Then paste this into the SQL Editor, change the addresses there and press Run.
-- Do not put real addresses in this file: the repository is public.
-- Run it again whenever you add someone.

insert into public.members (user_id, role)
select id, 'sender' from auth.users
where lower(email) in (
  'first.person@your-company.com',
  'second.person@your-company.com'
)
on conflict (user_id) do update set role = excluded.role;

-- The login of the online program itself. Its password goes into the settings of the website's hosting, nowhere else.
insert into public.members (user_id, role)
select id, 'server' from auth.users
where lower(email) = 'your.name+server@your-company.com'
on conflict (user_id) do update set role = excluded.role;

-- Who may open Settings: change the automatic wishes and the festivals, and switch test mode off.
update public.members set owner = true
where role = 'sender' and user_id in (select id from auth.users where lower(email) in ('first.person@your-company.com'));

-- Shows who has access now. To take access away, delete the person under Authentication > Users.
select u.email, m.role, m.owner from public.members m join auth.users u on u.id = m.user_id order by m.role, u.email;
