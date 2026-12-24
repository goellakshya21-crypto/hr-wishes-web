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

insert into public.members (user_id, role)
select id, 'laptop' from auth.users
where lower(email) = 'your.name+laptop@your-company.com'
on conflict (user_id) do update set role = excluded.role;

-- Shows who has access now. To take access away, delete the person under Authentication > Users.
select u.email, m.role from public.members m join auth.users u on u.id = m.user_id order by m.role, u.email;
