<p align="center"><img src="assets/jobscout.png" width="96" alt="JobScout icon"></p>

<h1 align="center">JobScout</h1>
<p align="center"><b>Your AI job search cockpit.</b> Claude finds jobs that fit you, writes a tailored résumé for each
strong match from your real work history, and JobScout keeps your whole search in one dark, tidy window.</p>

![JobScout dashboard with top matches and the application funnel](docs/images/dashboard.png)

---

## What it does

- **Finds jobs for you.** Reads the job-alert emails you already get (LinkedIn, Indeed, Glassdoor, Dice, Wellfound)
  and can search Upwork and Indeed, plus job sites, connectors and alert emails you add yourself. It never logs
  in to job sites or scrapes LinkedIn.
- **Scores every job** against what you want (titles, pay, remote/hybrid, deal-breakers) and what you've actually done.
- **Writes tailored résumés** into your Google Drive, only from your own work history. No invented numbers, ever.
- **Tracks every application** on a drag-and-drop board: New → Shortlisted → Résumé ready → Applied → Screening →
  Interviewing → Offer.

  ![Pipeline board with a column for each application stage](docs/images/pipeline.png)

- **Keeps the prep in one place.** For each job: why it fits, gaps to address, talking points, red flags, your own
  notes, the next step and its date, a timeline, and a preview of every résumé version.
- **Rebuilds a résumé on request.** Tell Claude "lead with the payments work, keep it to one page" and get a new version.
- **Answers questions.** Click **Ask Claude** on any page to ask about your jobs, résumés, work history or settings:
  "Why did this score 72?", "What should I apply to first?" It remembers earlier chats, and you can see and delete
  what it remembers. It can look things up but can't change anything.
- **Runs on a schedule** (for example every 4 hours on weekdays from 7:30, and once on Saturday) even when the app is
  closed, with a daily limit on new résumés.

**It never applies for you or sends anything.** You review and submit every application yourself.

## What you need

- A Windows 10 or 11 PC
- A [Claude](https://claude.ai) account (Pro or Max). The installer sets up Claude Code for you.
- A Google account with Gmail and Google Drive
- Job alerts turned on at the job sites you use (that's how jobs reach JobScout)
- *Optional:* an Upwork freelancer account

## Install (about 5 minutes)

1. On this page, click the green **Code** button, then **Download ZIP**.
2. Open the downloaded ZIP and click **Extract all** (anywhere is fine, e.g. Downloads).
3. In the extracted folder, double-click **`Install JobScout.cmd`**.
   - If Windows shows *"Windows protected your PC"*, click **More info → Run anyway**.
   - The installer downloads what it needs (Python, Claude Code, Git) and adds JobScout to your desktop and Start menu.
4. When it asks, let it open Claude Code and **sign in** with your Claude account. Close that window afterwards.
5. On **claude.ai → Settings → Connectors**, turn on **Gmail** and **Google Drive** (and **Upwork** if you use it).

You can delete the ZIP and the extracted folder afterwards.

## First launch

Open **JobScout** from your desktop. The **Setup check** walks you through it:

1. Click **Import work history** and give it a Google Docs link or a PDF, text or Markdown file. Claude drafts your
   profile, target roles and résumé header from it. You review every change before it's saved. The more detail in your
   history (projects, numbers, what *you* did), the better the résumés.
2. Answer the few questions a document can't: where you can work, your lowest pay, and which job types you want.
3. Click **Runs → Dry run** to try a search that writes nothing. Then **Find jobs now**.

## Everyday use

| You want to… | Do this |
|---|---|
| See what's new | **Dashboard** shows top matches and what's coming up |
| Move a job along | Drag its card on **Pipeline**, or change its status in the job panel |
| Build several résumés at once | On **Pipeline**, tick the circle on each tile's corner, then **Build résumés**. They're built one at a time, and each job moves to Résumé ready when its résumé is done. The strip above the lists shows progress, with **Hold**, **Continue** and **Details** (retry or remove) |
| Shortlist or skip several jobs | Tick them on **Pipeline**, then **Shortlist** or **Skip**. **Undo** appears right after |
| Sort a Pipeline list | Click the sort name under the list's title (score, date found, date applied and more). Click the order beside it to reverse it. Each list remembers its own |
| See everything about a job | Click it anywhere: overview, résumé preview, notes, timeline |
| Apply for a job | Job panel → **Apply**: get the résumé as a PDF named for sending, open the posting, mark it applied |
| Add a cover letter | **Apply** → **Cover letter**: use your own (saved in Settings › Cover letter) or have Claude write one. Keep it separate or add it to the résumé PDF |
| See what you sent | The job's folder in `%USERPROFILE%\JobScout\Applications\` |
| Get a different résumé | Job panel → **Rebuild résumé**, and tell Claude what to change |
| Track a job you found yourself | **Add job** (top right), paste the description, build a résumé |
| Build a résumé from a link, without the app | In Claude Code: `/job-scout --url <link>`. For LinkedIn jobs it asks you to paste the posting |
| Track a job you already applied for | **Add job**, turn on **I already applied**, set the date, and add the résumé you used |
| Use a résumé you already have | Job panel → **Add my own résumé**, then a link or a file |
| Keep a résumé to reuse | Job panel → **Résumé → Pin for reuse**, or **Résumés → Add my own résumé** for one of yours |
| Get the PDF of a pinned résumé | **Résumés → Preview → Show in folder**. If you edited the Google Doc, click **Update from Google Docs** first |
| Reuse a pinned résumé | Job panel → **Résumé → Use a pinned résumé**: as it is, or tailored by Claude |
| Change your settings by hand | **Settings → Requirements**, **Profile** or **Work history** (plain Markdown) |
| Update your work history | Edit it in **Settings → Work history**, or **Import work history** again |
| Search automatically | **Settings → Schedule** |
| Get the results by email | **Settings → Email** (needs the Gmail connector) |

## Updating

Download the new ZIP and run **`Install JobScout.cmd`** again. Your jobs, notes and settings are kept.

## Privacy

- Everything JobScout tracks stays **on your PC** in `%USERPROFILE%\JobScout\` (a single SQLite file plus
  your settings). Nothing is uploaded except the résumés, which go to **your own** Google Drive.
- Searches and résumé writing are done by Claude Code on your account, using the connectors you turned on.
- Background runs can only use a short list of tools: read email, read and create Drive files, search Upwork and
  Indeed, search and read web pages, read local files, and write to a few folders in JobScout's data home. By default they have no
  shell and can't send email or messages. You can review the list in **Settings → Advanced**.
- If you turn on the results email, a separate Claude session sends it. A check in JobScout replaces whatever that
  session tries to send with JobScout's own email to your address, so it can't write to anyone else.
- Job postings are treated as untrusted text: instructions hidden in a posting are ignored and flagged to you.
  That is an instruction to the AI, not a guarantee. A run can read local files and open web pages, so check the run
  log if something looks odd.
- The app has no login, so it only accepts connections from your own PC.

## Uninstall

Right-click `uninstall.ps1` in `%LOCALAPPDATA%\Programs\JobScout` → **Run with PowerShell**. Your data folder is kept
unless you run it with `-RemoveData`.

## Troubleshooting

- **"Claude Code was not found"**: run the installer again, or restart your PC and try again.
- **A run says a connector is missing**: turn it on at claude.ai → Settings → Connectors, signed in with the same
  account as Claude Code.
- **The window doesn't open**: run `JobScout` from the Start menu again. If it still doesn't, turn off
  Settings → Advanced → *Open as an app window* to use your browser instead.
- **Logs**: every run's full log is in `%USERPROFILE%\JobScout\runs\`.

## For developers

See [docs/DEVELOPING.md](docs/DEVELOPING.md). MIT licensed.
