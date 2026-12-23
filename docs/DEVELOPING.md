# Developing JobScout

## Layout

```
src/jobscout/
  __main__.py   CLI: (none) opens the app · run · import · setup
  ui.py         NiceGUI pages: dashboard, pipeline board, jobs table, runs, settings, job detail panel
  theme.py      dark theme CSS and small visual helpers
  db.py         SQLite schema and queries (jobs, resumes, events, runs)
  ingest.py     imports skill output (inbox/*.json), the old tracker.csv, and manual jobs
  apply.py      the Apply steps: résumé file per job, Google Docs to PDF, what was sent
  sources.py    job sources the user adds (websites, connectors, alert senders); written to sources.json per run
  mailer.py     the results email; mailhook.py is the hook that limits what its session can send
  letters.py    cover letters: the user's own, Claude's drafts, and PDFs
  importer.py   work-history import: draft, review, apply, backups
  runner.py     runs `claude -p "/job-scout ..."` in the background and streams its progress
  safe.py       sanitizes posting text and links before display
  pinned.py     résumés pinned for reuse: the copies here and on Drive, and using one for a job
  schedule.py   when scheduled searches run, and the Windows tasks that start them
  system.py     Task Scheduler, skill install, setup check
  paths.py      where everything lives
skill/job-scout/   the Claude Code skill (copied to ~/.claude/skills/job-scout by `jobscout setup`)
templates/         starter requirements.md and profile.md for new users
install.ps1        Windows installer (uv, Git, Claude Code, app, shortcuts)
```

## How the app and the skill talk

The app never calls Gmail, Drive or Upwork itself; Claude Code does, through the user's claude.ai connectors.

1. The app writes `seen.txt` (keys already tracked) and, for a résumé build, `requests/build-*.json`.
2. It starts `claude -p "/job-scout ..." --output-format stream-json --tools <built-ins> --allowedTools <list>` with the data home as the
   working directory, and shows the streamed events on the Runs page.
3. The skill writes résumé HTML to `resumes/` (for previews), uploads it to Drive, and writes one
   `inbox/*.json` per run (format in `src/jobscout/ingest.py` and the skill).
4. When the run ends (and at every app start) the app imports the inbox into SQLite and moves the files to
   `inbox/processed/`. Imports never overwrite the user's status or notes.

Scheduled runs use Windows Task Scheduler: `pythonw -m jobscout run --scheduled`. Days that share a plan are one task
(`JobScout run (Mon-Fri)`) that repeats with the task's own repetition; Save schedule replaces every `JobScout*` task.
A scheduled run looks back to the start of the last search plus two hours (`--after`). `run.lock` in the data folder
keeps the app and a scheduled run from searching at the same time.

## Run from source

```powershell
uv sync
uv run jobscout --help
$env:JOBSCOUT_HOME = "$PWD\.devhome"   # optional: use a throwaway data folder
uv run jobscout gui --browser          # http://localhost:8765
uv run jobscout                        # app window
```

## Tests

```powershell
uv run pytest
```

The tests use a temporary data home and never call Claude, Gmail, Drive or Upwork.

## Before publishing

Personal data must never be committed. `.gitignore` excludes the data files, and the data home lives outside the repo.
Run a secret scan before pushing, e.g. `gitleaks detect --source .`.
