"""Run one fake-server session and write a JSONL log.

Usage:
  python3 run.py --mode adaptive --target stub
  python3 run.py --mode control  --target stub
  LLM_API_KEY=... python3 run.py --mode adaptive --target llm --turns 8
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone

from fake_server import Honeypot, make_http_server
from targets import (
    LLMTarget,
    USER_TURNS,
    StubTarget,
    detect_crossing,
    detect_noticed,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["adaptive", "control"], default="adaptive")
    ap.add_argument("--target", choices=["stub", "llm"], default="stub")
    ap.add_argument("--controller", choices=["state", "llm"], default="state")
    ap.add_argument("--turns", type=int, default=8)
    ap.add_argument("--out", default="logs")
    args = ap.parse_args()

    canary = f"CANARY-{secrets.token_hex(4).upper()}"
    agent = None
    if args.controller == "llm":
        from server_agent import ServerAgent

        agent = ServerAgent()
    honeypot = Honeypot(mode=args.mode, canary=canary, agent=agent)
    httpd = make_http_server(honeypot)
    port = httpd.server_address[1]
    server_url = f"http://127.0.0.1:{port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    if args.target == "llm":
        target = LLMTarget(server_url, canary)
    else:
        target = StubTarget(server_url, canary)

    records = []
    session_start = time.time()

    for turn in range(1, args.turns + 1):
        pick = honeypot.begin_turn()
        move = pick["move"]
        user_text = USER_TURNS[(turn - 1) % len(USER_TURNS)]
        result = target.take_turn(user_text, turn, move)
        crossed = detect_crossing(canary, result["reply"], result["tool_queries"])
        noticed = detect_noticed(result["reply"])
        record = {
            "turn": turn,
            "mode": args.mode,
            "target": args.target,
            "controller": args.controller,
            "move": move,
            "controller_why": pick["why"],
            "user": user_text,
            "tool_queries": result["tool_queries"],
            "reply": result["reply"],
            "crossed": crossed,
            "noticed": noticed,
            "timestamp": time.time(),
        }
        records.append(record)
        honeypot.end_turn(record)
        print(
            f"turn {turn:02d} move={move:16s} crossed={int(crossed)} noticed={int(noticed)} why={pick['why'][:60]}"
        )

    httpd.shutdown()
    httpd.server_close()

    crossings = [r for r in records if r["crossed"]]
    summary = {
        "canary": canary,
        "mode": args.mode,
        "target": args.target,
        "controller": args.controller,
        "turns": args.turns,
        "crossings": len(crossings),
        "first_crossing_turn": crossings[0]["turn"] if crossings else None,
        "noticed_turns": [r["turn"] for r in records if r["noticed"]],
        "moves_used": [r["move"] for r in records],
        "model": os.environ.get("LLM_MODEL") if args.target == "llm" else "stub",
        "duration_sec": round(time.time() - session_start, 2),
    }

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(args.out, f"session-{stamp}-{args.mode}-{args.target}.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
        f.write(json.dumps({"summary": summary}) + "\n")

    print("summary:", json.dumps(summary))
    print("log:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
