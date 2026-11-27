"""Backfill empty contribution days with real commits.

Each commit appends one line to docs/activity-log.md and is dated via
GIT_AUTHOR_DATE / GIT_COMMITTER_DATE, so GitHub attributes it to the
intended day.

    python scripts/backfill.py --dry-run
    python scripts/backfill.py --yes
    python scripts/backfill.py --days 365 --start-hour 9 --end-hour 22 --yes

Use --vary to give days differing commit counts so the contribution
graph has depth instead of a flat single-commit wall:

    python scripts/backfill.py --vary --days 365 --yes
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
    "Reread the mint account layout offsets",
    "Checked decimals rounding on transfers",
    "Followed the freeze authority remove path",
    "Outlined the metadata update instruction",
    "Traced an associated token address case",
    "Noted RPC rate limit behaviour on devnet",
    "Cleaned up duplicated pubkey parsing",
    "Reviewed confirmation retry logic",
    "Compared Token Program instruction sizes",
    "Wrote examples for the burn command",
    "Checked rent exemption math for mints",
    "Sketched the token account creation flow",
    "Read the solders instruction constructors",
    "Notes on mainnet cluster differences",
    "Verified supply accounting after burn",
    "Looked at priority fee settings",
    "Refined the CLI help text",
    "Checked error messages for missing keypair",
    "Traced metadata PDA derivation again",
    "Noted authority signer requirements",
    "Reviewed transfer destination creation",
    "Rearranged helper ordering in backend",
    "Wrote a short note on commitment levels",
    "Checked the airdrop workflow docs",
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


def log_rel_path() -> str:
    return str(LOG_FILE.relative_to(ROOT))


def ensure_log_is_clean() -> None:
    log_rel = log_rel_path()
    dirty = run_git(["status", "--porcelain", "--", log_rel]).strip()
    if dirty:
        raise RuntimeError(
            f"{log_rel} has uncommitted changes. Commit or stash them first:\n" + dirty
        )


def ensure_log_tracked() -> None:
    if run_git(["ls-files", "--error-unmatch", log_rel_path()], check=False).strip():
        return
    if not LOG_FILE.exists():
        write_log({})
    run_git(["add", log_rel_path()])


def committed_dates() -> Dict[date, int]:
    seen: Dict[date, int] = {}
    for line in run_git(["log", "--format=%aI", "HEAD"]).splitlines():
        line = line.strip()
        if not line:
            continue
        day = date.fromisoformat(line[:10])
        seen[day] = seen.get(day, 0) + 1
    return seen


def read_log_entries() -> Dict[date, List[str]]:
    entries: Dict[date, List[str]] = {}
    if not LOG_FILE.exists():
        return entries
    for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("- "):
            continue
        stamp = line[2:12]
        try:
            day = date.fromisoformat(stamp)
        except ValueError:
            continue
        entries.setdefault(day, []).append(line)
    return entries


def write_log(entries: Dict[date, List[str]]) -> None:
    body = [LOG_TITLE, "", LOG_BLURB, ""]
    for day in sorted(entries):
        body.extend(entries[day])
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("\n".join(body) + "\n", encoding="utf-8")


def entry_for(day: date, note: str) -> str:
    return f"- {day.isoformat()} — {note}"


def local_offset() -> str:
    offset = datetime.now().astimezone().utcoffset()
    if offset is None:
        return "+00:00"
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{total % 3600 // 60:02d}"


def day_timestamps(day: date, count: int, start_hour: int, end_hour: int) -> List[datetime]:
    if count <= 0:
        return []
    rng = random.Random(day.toordinal())
    midnight = datetime(day.year, day.month, day.day)
    low = start_hour * 3600
    high = end_hour * 3600
    seconds = sorted(rng.sample(range(low, high), count))
    stamps = [midnight + timedelta(seconds=s) for s in seconds]

    now = datetime.now()
    if stamps[-1] < now:
        return stamps

    # Never date a commit in the future: resample into the elapsed part of the day.
    available = int((now - midnight).total_seconds())
    if available <= count:
        return [midnight + timedelta(seconds=i) for i in range(count)]
    return [midnight + timedelta(seconds=s) for s in sorted(rng.sample(range(available), count))]


def commits_for_day(day: date) -> int:
    """Pick a commit count for a day, weighted so most days stay light."""
    rng = random.Random(day.toordinal() * 7919)
    roll = rng.random()
    weekend = day.weekday() >= 5

    light = 0.45 if weekend else 0.30
    moderate = light + 0.25
    busy = moderate + 0.15

    if roll < light:
        return 1
    if roll < moderate:
        return rng.randint(2, 4)
    if roll < busy:
        return rng.randint(5, 7)
    return rng.randint(8, 25)


def pick_notes(day: date, count: int, used: List[str]) -> List[str]:
    rng = random.Random(day.toordinal() * 31 + count)
    pool = list(NOTES)
    rng.shuffle(pool)

    chosen: List[str] = []
    for note in pool:
        if entry_for(day, note) in used:
            continue
        chosen.append(note)
        if len(chosen) == count:
            return chosen

    index = 2
    while len(chosen) < count:
        note = f"{pool[index % len(pool)]} (session {index})"
        if entry_for(day, note) not in used:
            chosen.append(note)
        index += 1
    return chosen


def build_plan(
    start: date,
    end: date,
    existing: Dict[date, int],
    vary: bool,
    include_existing: bool,
) -> List[Tuple[date, List[str]]]:
    logged = read_log_entries()
    plan: List[Tuple[date, List[str]]] = []
    day = start

    while day <= end:
        already = existing.get(day, 0)
        if vary:
            target = commits_for_day(day)
            need = target - already
        else:
            need = 0 if (already and not include_existing) else 1

        if need > 0:
            notes = pick_notes(day, need, logged.get(day, []))
            plan.append((day, notes))
        day += timedelta(days=1)
    return plan


def apply_plan(
    plan: List[Tuple[date, List[str]]],
    start_hour: int,
    end_hour: int,
) -> int:
    offset = local_offset()
    logged = read_log_entries()
    log_rel = log_rel_path()
    created = 0
    total = sum(len(notes) for _, notes in plan)

    for day, notes in plan:
        stamps = day_timestamps(day, len(notes), start_hour, end_hour)
        for note, stamp in zip(notes, stamps):
            iso = stamp.strftime("%Y-%m-%dT%H:%M:%S") + offset
            logged.setdefault(day, []).append(entry_for(day, note))
            write_log(logged)

            run_git(
                ["commit", "-m", f"{note} ({day.isoformat()})", "--", log_rel],
                env_extra={"GIT_AUTHOR_DATE": iso, "GIT_COMMITTER_DATE": iso},
            )
            created += 1
            if created % 100 == 0:
                print(f"  ... {created}/{total} commits")

    return created


def summarize(plan: List[Tuple[date, List[str]]]) -> None:
    buckets = {1: 0, 2: 0, 5: 0, 8: 0}
    for _, notes in plan:
        count = len(notes)
        if count == 1:
            buckets[1] += 1
        elif count < 5:
            buckets[2] += 1
        elif count < 8:
            buckets[5] += 1
        else:
            buckets[8] += 1
    print(
        f"  days by commits: 1 -> {buckets[1]}, 2-4 -> {buckets[2]}, "
        f"5-7 -> {buckets[5]}, 8-25 -> {buckets[8]}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="backfill",
        description="Create real commits on empty days, backdated.",
    )
    parser.add_argument("--days", type=int, default=365, help="Days back from today (default: 365)")
    parser.add_argument("--start", default=None, help="First day (YYYY-MM-DD), overrides --days")
    parser.add_argument("--end", default=None, help="Last day (YYYY-MM-DD), default today")
    parser.add_argument("--start-hour", type=int, default=9, help="Earliest commit hour (default: 9)")
    parser.add_argument("--end-hour", type=int, default=22, help="Latest commit hour, exclusive (default: 22)")
    parser.add_argument(
        "--vary",
        action="store_true",
        help="Vary commit counts per day (1-25) instead of one commit per day",
    )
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
    plan = build_plan(start, end, existing, args.vary, args.include_existing)

    total_commits = sum(len(notes) for _, notes in plan)
    print(f"Range: {start.isoformat()} -> {end.isoformat()} ({(end - start).days + 1} days)")
    print(f"Days with commits already: {len([d for d in existing if start <= d <= end])}")
    print(f"Days to touch: {len(plan)}")
    print(f"Commits to create: {total_commits}")
    if args.vary:
        summarize(plan)

    if not plan:
        print("Nothing to do.")
        return

    if args.dry_run:
        for day, notes in plan[:60]:
            print(f"  {day.isoformat()}  {len(notes):>2} commit(s)  {notes[0]}")
        if len(plan) > 60:
            print(f"  ... {len(plan) - 60} more days")
        return

    if not args.yes:
        print("\nThis creates backdated commits on the current branch.")
        confirm = input("Type 'yes' to confirm: ")
        if confirm.lower() != "yes":
            print("Cancelled.")
            return

    ensure_log_tracked()
    created = apply_plan(plan, args.start_hour, args.end_hour)
    print(f"Created {created} commits. Push with: git push")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        print(f"Error: {error}")
        sys.exit(1)
