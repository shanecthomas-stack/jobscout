"""JobScout entry point.

    jobscout                 open the app
    jobscout run             run a job search now (no window; used by the scheduled task)
    jobscout import          import pending skill results and the old tracker.csv
    jobscout chat-tools      what Claude can look up in Ask Claude (started by Claude Code)
    jobscout setup           create the data folder and install the Claude skill
"""
from __future__ import annotations

import argparse
import sys


def main() -> None:
    p = argparse.ArgumentParser(prog="jobscout")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="run a job search now, without the window")
    r.add_argument("--scheduled", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("import", help="import skill results and the old tracker.csv")
    sub.add_parser("setup", help="create the data folder and install the Claude skill (run by the installer)")
    sub.add_parser("chat-tools", help="the lookups Claude uses in Ask Claude (started by Claude Code)")
    g = sub.add_parser("gui", help="open the app (default)")
    g.add_argument("--browser", action="store_true", help="open in a browser tab instead of an app window")
    a = p.parse_args()

    if a.cmd == "chat-tools":           # before db.init(), which is for the app: it marks unfinished runs as interrupted
        from . import chat_tools
        chat_tools.serve()
        return
    from . import config, db, ingest
    db.init()
    if a.cmd == "run":
        from . import runner
        sys.exit(runner.run_blocking("scheduled" if a.scheduled else "manual",
                                     runner.scan_prompt(config.load(), dry_run=a.dry_run, scheduled=a.scheduled)))
    if a.cmd == "setup":
        from . import paths, system
        system.install_skill()
        print(f"Data folder: {paths.DATA}")
        print(f"Skill installed to: {paths.SKILL_DEST}")
        return
    if a.cmd == "import":
        print(f"Old tracker: {ingest.import_legacy_tracker()} new jobs")
        print(f"Inbox: {ingest.import_inbox()}")
        return
    from . import ui
    ui.launch(browser=getattr(a, "browser", False))


if __name__ in ("__main__", "__mp_main__"):
    main()
