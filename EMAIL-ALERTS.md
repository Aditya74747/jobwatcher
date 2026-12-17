# Job alerts by email, forwarded to your phone

Some employers can't be watched automatically: their sites forbid it in robots.txt, block automated
visits, or hide their job lists behind a login. Most of them offer **email job alerts** instead.
Forward those emails to ntfy and they arrive on your phone next to jobwatcher's own alerts.

## 1. The ntfy email address

ntfy turns an email into a phone notification. Send it to:

```
ntfy-<your-topic>@ntfy.sh
```

`<your-topic>` is the same private topic jobwatcher uses (the `JOBWATCHER_NTFY_TOPIC` secret). Never
write it into this repository. The email's subject becomes the notification title, its text the message.

## 2. Forward from Gmail

1. Gmail → Settings (gear) → **See all settings** → **Forwarding and POP/IMAP** → **Add a forwarding address**.
2. Enter `ntfy-<your-topic>@ntfy.sh`. Gmail sends a confirmation email to it, so the **confirmation code
   appears as a notification on your phone**. Enter that code in Gmail.
3. Don't switch on "Forward a copy of incoming mail" for everything. Instead create a **filter**:
   search box → filter icon → in **From**, put the senders of your job alerts, for example
   `jobs-noreply@google.com OR amazon.jobs OR dfki.de OR interamt.de`, → **Create filter** →
   tick **Forward it to** and choose the ntfy address.
4. Optional: tick **Skip the inbox** if you only want them on your phone.

Check a sender address by opening one alert email and looking at "From".

## 3. Alerts worth setting up

Set each alert to student jobs in Germany or Europe (Werkstudent / working student, internship,
Masterarbeit / thesis) in tech, data and AI, so the alerts stay few and useful.

| Employer or site | Why jobwatcher can't read it | Where to set up the alert |
|---|---|---|
| DFKI (German Research Center for AI) | Job list needs a login | https://jobs.dfki.de (log in, then "Job-Alarm") |
| Google | robots.txt forbids its job search | https://www.google.com/about/careers/applications/jobs/results (search, then "Get job alerts") |
| Amazon | robots.txt disallows the whole site | https://www.amazon.jobs (search, then "Create job alert") |
| Meta | Forbids automated collection | https://www.metacareers.com/jobs (job alerts) |
| Microsoft | Refuses automated visits | https://jobs.careers.microsoft.com (job alerts) |
| IBM, Spotify, ING, IKEA, Tesla | Bot checks or robots.txt | Each careers site has "job alerts" or a "talent community" |
| Deutsche Telekom (main site) | robots.txt forbids its job API | https://careers.telekom.com (job alert) |
| service.bund.de (BSI, BND and other federal employers) | robots.txt forbids its job pages | https://www.service.bund.de/stellenangebote (search, then save as email alert) |
| Interamt (public sector) | No feed | https://www.interamt.de (Suchprofil with email) |
| Stellenwerk (university student job boards) | Refuses automated visits | https://www.stellenwerk.de (Jobmail) |
| HiBob career sites (Volocopter, Deliverect, Choco) | Job API needs a login | Each company's careers page |

Job boards such as LinkedIn, StepStone, XING and academics.de forbid automated reading, but their own
email job alerts are fine to use and forward the same way.

## 4. Things to know

- Forwarded alerts don't go through jobwatcher's filters or duplicate checks: what the alert sends,
  you get. Keep each alert's search narrow.
- ntfy.sh limits how many emails a topic accepts per day; a few dozen alerts a day are fine.
- To stop, delete the Gmail filter (or the forwarding address).
