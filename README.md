# HR Wishes

A small web app that lets an HR team write or schedule emails from any device. The emails go out through Outlook on an office laptop. If the laptop is off, they wait and go out when it is on again.

## How it works

```
Web page (Vercel)  -->  Database and logins (Supabase)  <--  Laptop app (Python)  -->  Outlook
```

1. Someone logs in, chooses people or a department, and sends a message now or schedules it.
2. The message waits in a Postgres database.
3. The laptop collects it when it is due and sends it through Outlook.
4. The page shows the result: scheduled, sending, sent, or what went wrong.

The laptop only makes outgoing connections, so nothing on it is open to the internet.

## Features

- Log in, change password, and optionally stay logged in
- **Today** and **Upcoming**: everyone who has a birthday, work anniversary or festival in the next 90 days. Change the text, the day or the time, send now, schedule, skip or cancel
- **People**: upload an Excel file and the laptop cleans and checks it before anything is saved: columns in any order, misspelled titles, mixed date formats, duplicates and mistyped emails. Add, edit, remove and undo
- **Templates**: change the texts of the mails that go out by themselves
- Send your own message, a birthday wish, a work anniversary wish or a festival greeting
- Put everyone, a department or chosen people in CC
- Ready-made texts for birthdays, anniversaries and 21 festivals: use one as it is, edit it, or clear it and write your own
- Send to everyone, one department, or chosen people
- Send now or schedule; edit or cancel a scheduled mail, and "Send again" if something went wrong
- Shows whether the laptop is on, and whether mails go to a test address or to the employees
- Works on phones

## Design choices

- **The database enforces the rules.** Row-level security decides what each login may do: senders can write mails, and only the laptop can report on them. The page's code and key are public, and that is safe.
- **No duplicate emails.** A mail is claimed in the database before it is sent, and progress is saved per person. After a crash or a lost connection, "Send again" reaches only the people who have not had it.
- **One wish per day.** If someone sends a birthday wish by hand, the automatic one for that day does not go out as well.
- **The laptop decides.** The website only asks for a wish to be sent, changed or skipped. The laptop checks that against what it has already sent, so an outdated page can never cause a second email.
- **Little personal data online.** Names, departments and employee IDs are stored online, and for the next 90 days who gets which wish on which day. The employee list itself is kept on the laptop. The People page asks the laptop for it: the request and the answer pass through the database, the request is cleared as soon as the laptop has it, and the answer is deleted once the page has it, or after 15 minutes at the latest while the laptop is on. Only the person who asked can read it.
- **Test mode first.** Every mail goes to one test address until someone switches that off on the laptop itself, after seeing who will get mail and what is still scheduled. The website cannot change it.
- **No framework or build step.** The page is plain HTML, CSS and JavaScript with a strict content security policy.

## What is in this repository

| Path | What it is |
|---|---|
| `public/` | The web page |
| `public/people.js`, `public/templates.js` | The People and Templates pages, which the laptop app uses too |
| `public/texts.js` | The ready-made texts |
| `supabase/setup.sql` | Tables, functions and access rules |
| `supabase/add_logins.sql` | Gives logins access |
| `vercel.json` | Hosting settings and security headers |

The laptop app is a separate Python program and is not included here.

## Built with

JavaScript, HTML, CSS, PostgreSQL (Supabase), Vercel, Python, Outlook
