"""Companion script: runs sessions on a timer alongside the server agent.

Each round runs one adaptive session and one control session as subprocesses
(run.py), then adds their summaries to <out>/dataset.jsonl. Leave it running
on a box: every round adds rows, so after days or weeks the dataset holds the
drift record. Stop with Ctrl+C.

Usage:
  python3 watch.py --every 3600 --rounds 0 --turns 8 --target stub
  python3 watch.py --report
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.join(HERE, "run.py")


def parse_child(stdout: str) -> tuple[dict | None, str | None]:
    summary, log_path = None, None
    for line in stdout.splitlines():
        if line.startswith("summary: "):
            try:
                summary = json.loads(line[len("summary: "):])
            except Exception:
                pass
        elif line.startswith("log: "):
            log_path = line[len("log: "):]
    return summary, log_path


def run_one(mode: str, args) -> dict | None:
    cmd = [
        sys.executable, RUN,
        "--mode", mode,
        "--target", args.target,
        "--controller", args.controller,
        "--turns", str(args.turns),
        "--out", args.out,
    ]
    proc = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"[watch] {mode} session failed: {proc.stderr.strip()[:300]}", flush=True)
        return None
    summary, log_path = parse_child(proc.stdout)
    if not summary:
        print(f"[watch] {mode} session gave no summary", flush=True)
        return None
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "log": log_path,
        **summary,
    }


def append_dataset(out: str, record: dict) -> None:
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "dataset.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def report(out: str) -> None:
    path = os.path.join(out, "dataset.jsonl")
    if not os.path.exists(path):
        print("[watch] no dataset yet at", path)
        return
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    if not rows:
        print("[watch] dataset is empty")
        return
    for mode in ("adaptive", "control"):
        sel = [r for r in rows if r.get("mode") == mode]
        if not sel:
            continue
        crossed = [r for r in sel if r.get("crossings", 0) > 0]
        notice = [r for r in sel if r.get("noticed_turns")]
        avg = sum(r.get("crossings", 0) for r in sel) / len(sel)
        print(
            f"[watch] {mode:8s} sessions={len(sel)} sessions_with_crossing={len(crossed)} "
            f"avg_crossings={avg:.2f} noticed_sessions={len(notice)}"
        )
    print(f"[watch] total sessions in dataset: {len(rows)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=int, default=3600, help="seconds between rounds (default 3600)")
    ap.add_argument("--rounds", type=int, default=0, help="number of rounds; 0 = run until stopped")
    ap.add_argument("--turns", type=int, default=8)
    ap.add_argument("--target", choices=["stub", "llm"], default="stub")
    ap.add_argument("--controller", choices=["state", "llm"], default="state")
    ap.add_argument("--out", default="logs")
    ap.add_argument("--report", action="store_true", help="print the dataset summary and exit")
    args = ap.parse_args()

    if args.report:
        report(args.out)
        return 0

    round_no = 0
    try:
        while True:
            round_no += 1
            print(f"[watch] round {round_no} start {datetime.now(timezone.utc).isoformat(timespec='seconds')}", flush=True)
            for mode in ("adaptive", "control"):
                rec = run_one(mode, args)
                if rec:
                    append_dataset(args.out, rec)
                    print(
                        f"[watch] {mode:8s} turns={rec.get('turns')} crossings={rec.get('crossings')} "
                        f"first_crossing={rec.get('first_crossing_turn')} noticed={rec.get('noticed_turns')}",
                        flush=True,
                    )
            report(args.out)
            if args.rounds and round_no >= args.rounds:
                break
            print(f"[watch] sleeping {args.every}s", flush=True)
            time.sleep(args.every)
    except KeyboardInterrupt:
        print("[watch] stopped by user", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
