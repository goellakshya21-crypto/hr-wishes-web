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
- Send your own message, a birthday wish, a work anniversary wish or a festival greeting
- Send to everyone, one department, or chosen people
- Send now or schedule, with cancel and "Send again"
- Shows whether the laptop is on
- Works on phones

## Design choices

- **The database enforces the rules.** Row-level security decides what each login may do: senders can write mails, and only the laptop can report on them. The page's code and key are public, and that is safe.
- **No duplicate emails.** A mail is claimed in the database before it is sent, and progress is saved per person. After a crash or a lost connection, "Send again" reaches only the people who have not had it.
- **One wish per day.** If someone sends a birthday wish by hand, the automatic one for that day does not go out as well.
- **Little personal data online.** Names, departments and employee IDs are stored online. Email addresses and birthdays never leave the laptop.
- **No framework or build step.** The page is plain HTML, CSS and JavaScript with a strict content security policy.

## What is in this repository

| Path | What it is |
|---|---|
| `public/` | The web page |
| `supabase/setup.sql` | Tables, functions and access rules |
| `supabase/add_logins.sql` | Gives logins access |
| `vercel.json` | Hosting settings and security headers |

The laptop app is a separate Python program and is not included here.

## Built with

JavaScript, HTML, CSS, PostgreSQL (Supabase), Vercel, Python, Outlook
