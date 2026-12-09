#!/usr/bin/env python3
"""plan-review-gate CLI.

  gate.py prepare  <KEY|plan.json> [--repo <path|folder name>] [--reopen]
  gate.py finalize <KEY>
  gate.py render   <KEY>
  gate.py approve  <KEY> --quote "<user's exact words>" [--auto]
  gate.py abandon  <KEY> --reason "<text>"

prepare binds KEY to one repository; every later command and the hooks use that binding.

Exit codes: 0 ok · 1 fixable errors (JSON list) · 2 environment/IO · 3 needs the user (which repo?, no plan,
blocked, stale, attempts exhausted, risky repo git config).
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gatelib import approve, finalize, prepare, render  # noqa: E402
from gatelib.common import EXIT_ENV, EXIT_INVALID, EXIT_OK, GateError  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gate.py")
    repo = argparse.ArgumentParser(add_help=False)
    repo.add_argument("--repo", help="target repo: absolute path, or a folder name under policy repoSearch.roots")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", parents=[repo])
    p.add_argument("source", help="ticket key or path to a plan JSON file")
    p.add_argument("--reopen", action="store_true", help="reopen an abandoned review")
    sub.add_parser("finalize", parents=[repo]).add_argument("key")
    sub.add_parser("render", parents=[repo]).add_argument("key")
    a = sub.add_parser("approve", parents=[repo])
    a.add_argument("key")
    a.add_argument("--quote", required=True, help="the user's approval words, verbatim")
    a.add_argument("--auto", action="store_true")
    b = sub.add_parser("abandon", parents=[repo])
    b.add_argument("key")
    b.add_argument("--reason", required=True)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "prepare":
            result = prepare.summary(prepare.run(args.source, args.repo, reopen=args.reopen))
        elif args.cmd == "finalize":
            result = finalize.run(args.key, args.repo)
        elif args.cmd == "render":
            print(render.run(args.key, args.repo))
            return EXIT_OK
        elif args.cmd == "approve":
            result = approve.approve(args.key, args.quote, auto=args.auto, repo=args.repo)
        else:
            result = approve.abandon(args.key, args.reason, repo=args.repo)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_OK if result["ok"] else EXIT_INVALID
    except (GateError, ValueError, KeyError) as e:
        # a bare ValueError/KeyError (corrupt context or review) is not fixable by editing the findings
        print(json.dumps({"ok": False, "error": str(e)}, indent=2, ensure_ascii=False))
        return getattr(e, "code", EXIT_ENV)


if __name__ == "__main__":
    sys.exit(main())
