#!/usr/bin/env python3
"""Decide whether an event may start the build agent (PLAN.md F1.2, rule S7).

Runs as the first job of a project's agent.yml, from the project's .factory/. Only the
owner (approver) and the factory bot named in .factory/agent.json can start a run, and
only through these doors:
  - the `agent:build` label is added to an issue (the factory adds it to the build issue);
  - a comment containing "@claude" on an issue, or on a pull request written by the
    agent (`claude[bot]`) or the owner. The agent runs tests on a pull request's code,
    so a stranger's pull request must never start it;
  - workflow_dispatch with an issue number (GitHub already requires write access).

Every event value arrives through environment variables, never interpolated into a
shell. Writes run/issue/bot to $GITHUB_OUTPUT. Stdlib only.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys

TRIGGER = "@claude"
AGENT = "claude[bot]"


def decide(cfg: dict, event: str, actor: str, label: str, body: str, issue: str,
           is_pr: bool = False, pr_author: str = "") -> tuple[bool, str]:
    allowed = {cfg["approver"], cfg["factory_bot"]}
    if actor not in allowed:
        return False, f"actor {actor!r} may not start the agent (allowed: {sorted(allowed)})"
    if not re.fullmatch(r"[1-9][0-9]{0,6}", issue or ""):
        return False, f"no valid issue or pull request number ({issue!r})"
    if event == "issues":
        if label == cfg["label"]:
            return True, f"label {label!r} added by {actor}"
        return False, f"label {label!r} is not {cfg['label']!r}"
    if event == "issue_comment":
        if TRIGGER not in (body or ""):
            return False, f"comment has no {TRIGGER}"
        if is_pr and pr_author not in {cfg["approver"], AGENT}:
            return False, f"pull request by {pr_author!r} is not the agent's or the owner's"
        return True, f"{TRIGGER} comment by {actor}"
    if event == "workflow_dispatch":
        return True, f"started by hand by {actor}"
    return False, f"event {event!r} never starts the agent"


def main() -> int:
    here = pathlib.Path(__file__).resolve().parent
    cfg = json.loads((here / "agent.json").read_text())
    e = os.environ
    run, why = decide(cfg, e.get("EVENT", ""), e.get("ACTOR", ""), e.get("LABEL", ""),
                      e.get("BODY", ""), e.get("ISSUE", ""),
                      is_pr=e.get("IS_PR", "") == "true", pr_author=e.get("PR_AUTHOR", ""))
    print(("RUN: " if run else "SKIP: ") + why)
    out = e.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"run={'true' if run else 'false'}\n")
            f.write(f"issue={e.get('ISSUE', '') if run else ''}\n")
            f.write(f"bot={cfg['factory_bot']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
