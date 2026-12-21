"""Claude Code hook that decides what the emailing session may send. Run as a script; uses only the standard library.

The session isn't allowed to use Gmail's send tool by itself. Claude Code asks this script before the call, and the script
allows it only by replacing everything Claude passed (address, subject, text) with the one email JobScout prepared.
If the script fails or there's no email waiting, the tool stays blocked. Each prepared email can be used once.

    python mailhook.py <outbox>/email.json        reads the hook event on stdin, answers on stdout
"""
import json
import os
import sys

SEND = "mcp__claude_ai_Gmail__send_message"
FIELDS = {"to", "subject", "body", "htmlBody"}


def decide(event: dict, path: str) -> dict:
    if event.get("tool_name") != SEND:
        return deny("Only sending JobScout's own email is allowed here.")
    claimed = path + ".used"
    try:
        os.replace(path, claimed)               # a second call finds nothing to send
        with open(claimed, encoding="utf-8") as f:
            email = json.load(f)
    except (OSError, ValueError):
        return deny("There is no email waiting to be sent.")
    if set(email) != FIELDS or not isinstance(email["to"], list) or len(email["to"]) != 1:
        return deny("The prepared email isn't valid.")
    return answer("allow", "JobScout's prepared email", updatedInput=email)


def deny(reason: str) -> dict:
    return answer("deny", reason)


def answer(decision: str, reason: str, **extra) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": reason, **extra}}


if __name__ == "__main__":
    print(json.dumps(decide(json.loads(sys.stdin.buffer.read().decode("utf-8")), sys.argv[1])))
