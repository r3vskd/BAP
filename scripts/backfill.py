"""Backfill empty contribution days with real commits.

Each target day gets one commit that appends a line to docs/activity-log.md.
Commit timestamps are set via GIT_AUTHOR_DATE / GIT_COMMITTER_DATE, so
GitHub attributes them to the intended day.

    python scripts/backfill.py --dry-run
    python scripts/backfill.py --yes
    python scripts/backfill.py --days 365 --start-hour 9 --end-hour 22 --yes
"""

import argparse
import os
import random
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = ROOT / "docs" / "activity-log.md"
LOG_TITLE = "# Activity Log"
LOG_BLURB = "Day-to-day notes on the BAP token work."

NOTES = [
    "Reviewed SPL Token authority model",
    "Annotation pass over backend helpers",
    "Checked devnet RPC failover behaviour",
    "Notes on Metaplex metadata layout",
    "Trimmed duplicated CLI argument handling",
    "Skimmed solders transaction signing paths",
    "Wrote up mint lifecycle edge cases",
    "Inspected associated token account derivation",
    "Documented the metadata PDA seeds",
    "Thought about burn flow invariants",
    "Read through spl-token instruction builders",
    "Compared devnet and mainnet commitment levels",
    "Drafted notes on compute budget instructions",
    "Clarified freeze authority revoke ordering",
    "Cross-checked decimals handling in mint_to",
    "Reviewed wallet keypair loading paths",
    "Sketched error handling for RPC timeouts",
    "Looked at circulating supply math",
    "Notes on transaction confirmation flow",
    "Tidied up local devnet setup steps",
]


def run_git(args: List[str], env_extra=None, check: bool = True) -> str:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    result = subprocess.run(
        ["git"] + args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env=env,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def ensure_log_is_clean() -> None:
    log_rel = str(LOG_FILE.relative_to(ROOT))
    dirty = run_git(["status", "--porcelain", "--", log_rel]).strip()
    if dirty:
        raise RuntimeError(
            f"{log_rel} has uncommitted changes. Commit or stash them first:\n" + dirty
        )


def committed_dates() -> Dict[date, int]:
    seen: Dict[date, int] = {}
    for line in run_git(["log", "--format=%aI", "HEAD"]).splitlines():
        line = line.strip()
        if not line:
            continue
        day = date.fromisoformat(line[:10])
        seen[day] = seen.get(day, 0) + 1
    return seen


def read_log_entries() -> Dict[date, str]:
    entries: Dict[date, str] = {}
    if not LOG_FILE.exists():
        return entries
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("- "):
            continue
        stamp = line[2:12]
        try:
            entries[date.fromisoformat(stamp)] = line
        except ValueError:
            continue
    return entries


def write_log(entries: Dict[date, str]) -> None:
    body = [LOG_TITLE, "", LOG_BLURB, ""]
    body.extend(entries[day] for day in sorted(entries))
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("\n".join(body) + "\n", encoding="utf-8")


def local_offset() -> str:
    offset = datetime.now().astimezone().utcoffset()
    if offset is None:
        return "+00:00"
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{total % 3600 // 60:02d}"


def day_timestamp(day: date, start_hour: int, end_hour: int) -> datetime:
    rng = random.Random(day.toordinal())
    hour = rng.randint(start_hour, end_hour - 1)
    minute = rng.randint(0, 59)
    second = rng.randint(0, 59)
    stamp = datetime(day.year, day.month, day.day, hour, minute, second)

    now = datetime.now()
    if stamp < now:
        return stamp

    # Never date a commit in the future: pick a random second earlier today.
    midnight = datetime(day.year, day.month, day.day)
    available = int((now - midnight).total_seconds())
    if available <= 1:
        return midnight
    return midnight + timedelta(seconds=rng.randint(0, available - 1))


def pick_note(day: date) -> str:
    rng = random.Random(day.toordinal() * 31)
    return rng.choice(NOTES)


def entry_for(day: date, note: str) -> str:
    return f"- {day.isoformat()} — {note}"


def check_for_stale_entries(plan: List[Tuple[date, str]]) -> None:
    entries = read_log_entries()
    stale = [
        day.isoformat()
        for day, note in plan
        if entries.get(day) == entry_for(day, note)
    ]
    if stale:
        preview = ", ".join(stale[:5]) + (" ..." if len(stale) > 5 else "")
        raise RuntimeError(
            f"{LOG_FILE.relative_to(ROOT)} already lists {len(stale)} planned day(s) "
            f"({preview}) but they have no commits, so those commits would be empty. "
            "Commit the log file first, or delete it to regenerate."
        )


def build_plan(
    start: date,
    end: date,
    existing: Dict[date, int],
    skip_existing: bool,
) -> List[Tuple[date, str]]:
    plan: List[Tuple[date, str]] = []
    day = start
    while day <= end:
        if not (skip_existing and existing.get(day)):
            plan.append((day, pick_note(day)))
        day += timedelta(days=1)
    return plan


def apply_plan(
    plan: List[Tuple[date, str]],
    start_hour: int,
    end_hour: int,
) -> int:
    offset = local_offset()
    entries = read_log_entries()
    created = 0

    check_for_stale_entries(plan)

    for day, note in plan:
        stamp = day_timestamp(day, start_hour, end_hour)
        iso = stamp.strftime("%Y-%m-%dT%H:%M:%S") + offset

        entries[day] = entry_for(day, note)
        write_log(entries)

        run_git(["add", str(LOG_FILE.relative_to(ROOT))])
        run_git(
            ["commit", "-m", f"{note} ({day.isoformat()})", "--", str(LOG_FILE.relative_to(ROOT))],
            env_extra={"GIT_AUTHOR_DATE": iso, "GIT_COMMITTER_DATE": iso},
        )
        created += 1
    return created


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="backfill",
        description="Create one real commit per empty day, backdated.",
    )
    parser.add_argument("--days", type=int, default=365, help="Days back from today (default: 365)")
    parser.add_argument("--start", default=None, help="First day (YYYY-MM-DD), overrides --days")
    parser.add_argument("--end", default=None, help="Last day (YYYY-MM-DD), default today")
    parser.add_argument("--start-hour", type=int, default=9, help="Earliest commit hour (default: 9)")
    parser.add_argument("--end-hour", type=int, default=22, help="Latest commit hour, exclusive (default: 22)")
    parser.add_argument(
        "--include-existing",
        action="store_true",
        help="Also commit on days that already have commits",
    )
    parser.add_argument("--dry-run", action="store_true", help="List the plan without committing")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt")
    args = parser.parse_args()

    if args.start_hour >= args.end_hour:
        print("Error: --start-hour must be lower than --end-hour")
        sys.exit(1)

    end = date.fromisoformat(args.end) if args.end else date.today()
    start = date.fromisoformat(args.start) if args.start else end - timedelta(days=args.days - 1)
    if start > end:
        print("Error: start date is after end date")
        sys.exit(1)

    today = date.today()
    if end > today:
        print(f"Clamping end date {end.isoformat()} to today ({today.isoformat()})")
        end = today
    if start > end:
        print("Nothing to do: start date is after today")
        return

    ensure_log_is_clean()
    existing = committed_dates()
    plan = build_plan(start, end, existing, skip_existing=not args.include_existing)

    print(f"Range: {start.isoformat()} -> {end.isoformat()} ({(end - start).days + 1} days)")
    print(f"Already have commits: {len([d for d in existing if start <= d <= end])} days")
    print(f"To create: {len(plan)} commits")

    if not plan:
        print("Nothing to do.")
        return

    if args.dry_run:
        for day, note in plan:
            print(f"  {day.isoformat()}  {note}")
        return

    if not args.yes:
        print("\nThis creates backdated commits on the current branch.")
        confirm = input("Type 'yes' to confirm: ")
        if confirm.lower() != "yes":
            print("Cancelled.")
            return

    created = apply_plan(plan, args.start_hour, args.end_hour)
    print(f"Created {created} commits. Push with: git push")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        print(f"Error: {error}")
        sys.exit(1)
