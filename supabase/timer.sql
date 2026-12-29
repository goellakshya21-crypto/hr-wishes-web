-- Wakes up the online program every minute, but only when there is something to do.
-- Change the address to that of your website, then run this in the Supabase SQL Editor. Safe to run again.

create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule('hr-wishes', '* * * * *', $$
  select net.http_post(
    url := 'https://your-site.vercel.app/api/run',
    headers := jsonb_build_object('Content-Type', 'application/json',
      'X-Run-Key', (select decrypted_secret from vault.decrypted_secrets where name = 'hr_wishes_run_key')),
    body := '{}'::jsonb,
    timeout_milliseconds := 60000)
  where public.has_work()
$$);

-- Keep a week of the timer's own notes.
select cron.schedule('hr-wishes-tidy', '30 21 * * *', $$ delete from cron.job_run_details where end_time < now() - interval '7 days' $$);
