# HR Wishes

A small web app that sends birthday, work anniversary and festival mails to the people of a company. An HR team can also write or schedule its own mails, from any device. Everyone's mails go out from their own Microsoft 365 mailbox.

## How it works

```
Web page  -->  Database and logins (Supabase)  <--  Program (Python on Vercel)  -->  Microsoft 365
                        |                                     ^
                        +----- timer, every minute -----------+
```

1. Someone logs in, chooses people or a department, and sends a message now or schedules it. Birthdays, anniversaries and festivals are planned by themselves.
2. Everything waits in a Postgres database.
3. Every minute the database checks whether there is something to do. If so, it wakes up the program, which sends what is due through Microsoft Graph.
4. The page shows the result: scheduled, sending, sent, or what went wrong.

## Features

- **Today** and **Upcoming**: everyone who has a birthday, work anniversary or festival in the next 90 days. Change the text, the day or the time, send now, schedule, skip or cancel
- **New mail**: your own message, a wish or a festival greeting, to everyone, one department or chosen people, with others in CC
- **Birthday card**: each person's name is written on the picture, in the lettering of the card
- **People**: upload an Excel file and it is cleaned and checked before anything is saved: columns in any order, misspelled titles, mixed date formats, duplicates and mistyped emails. Add, edit, remove and undo
- **Templates**: change the texts of the mails that go out by themselves
- **Your own mailbox**: each person connects theirs once, with one click and Microsoft's own sign-in, and what they send goes out from it
- **Settings**, for owners only: test mode, the time and the mailbox of the automatic wishes, and the list of festivals
- Works on phones

## Design choices

- **The database enforces the rules.** Row-level security decides what each login may do. The page's code and key are public, and that is safe.
- **No duplicate emails.** A mail is written down as "sending" before it goes to Microsoft. After a crash or a lost connection it is shown as "not certain" and never sent again by itself. Only one run works at a time: it holds a lease in the database, and every save checks that it still does.
- **Certainly not sent, or not certain.** When Microsoft is busy or cannot be reached, the mail waits and is tried again. When the answer gets lost after everything was handed over, a person decides.
- **Test mode first.** Every mail goes to one test address until an owner switches that off, after seeing who will get mail and what is still scheduled. A copy of the data in another database is always in test mode.
- **The app never sees a password.** A mailbox is connected on Microsoft's own page (authorization code flow with PKCE). The app may only send mail and read whose mailbox it is. Each sign-in is kept encrypted in the database's vault.
- **The employee list is locked away.** Birthdays, addresses and history are in a table that no login can read directly. The People page gets the list from the program, only for whoever asked, and the answer is deleted right after.
- **Almost nothing runs when there is nothing to do.** The timer asks the database one short question a minute, and the program only starts when there is work.
- **No framework, no build step, one package.** Plain HTML, CSS and JavaScript with a strict content security policy, and Python with its standard library. Only Pillow is added, which writes the name on the card.

## What is in this repository

| Path | What it is |
|---|---|
| `public/` | The web page |
| `api/` | The three addresses of the program: run, connect a mailbox, and back from Microsoft |
| `engine/app.py` | Who gets which mail and when, and the answers for the website |
| `engine/mailer.py`, `engine/templates/`, `engine/images/` | What a mail looks like |
| `engine/card.py`, `engine/fonts/` | The name on the birthday card. The font is Libre Baskerville, under the SIL Open Font License |
| `engine/cleaning.py`, `engine/employees.py` | Reading and cleaning Excel files, and the employee list |
| `engine/cloud.py`, `engine/database.py` | One run: get the files, work, save |
| `engine/microsoft.py` | Sending through Microsoft Graph |
| `supabase/setup.sql` | Tables, functions and access rules |
| `supabase/timer.sql` | The timer |
| `supabase/add_logins.sql` | Gives logins access |

## Setting it up

1. **Supabase**: run `setup.sql`. Under Authentication > Users add a login for each person and one for the program itself, then run `add_logins.sql` with their addresses. Put your birthday card, without a name on it, in the table `files` as `pictures/birthday.jpg` (in base64), and write in `engine/config.json` where the name goes.
2. **Microsoft Entra**: register an app (single tenant) with the delegated permissions `Mail.Send`, `User.Read` and `offline_access`, the redirect address `https://<your site>/api/callback`, and a client secret.
3. **Vercel**: fill in `public/config.js`, and set these environment variables: `SUPABASE_URL`, `SUPABASE_KEY` (the publishable one), `SERVER_EMAIL`, `SERVER_PASSWORD`, `MICROSOFT_TENANT`, `MICROSOFT_CLIENT`, `MICROSOFT_SECRET` and `SITE_URL`. Never put them in a file here.
4. Run `timer.sql` with your address, and switch the program on: `update public.engine set is_on = true;`
5. Log in on the website, press Connect my mailbox, and fill in the test address on Settings. Everyone else connects their own mailbox the first time they log in.

## Built with

JavaScript, HTML, CSS, Python, PostgreSQL (Supabase), Vercel, Microsoft Graph
