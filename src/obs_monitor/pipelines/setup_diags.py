"""
Gather staged diag files for a range of cycles into one flat directory.

Walks INPUT/<run>.YYYYMMDD/HH/analysis/<component>/ for every cycle between START and END
(inclusive). Each directory holding an ``obsmon_staged.json`` marker (written by
obs_monitor.pipelines.stage) has the diag files listed under its "files" key copied to OUTPUT.

    python -m obs_monitor.pipelines.setup_diags -i INPUT -o OUTPUT -s 2024010100 -e 2024013118 [-r gdas] [-c atmos]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("setup_diags")

MARKER = "obsmon_staged.json"
DAY_RX = re.compile(r"^(?P<run>[a-z0-9]+)\.(?P<ymd>\d{8})$")


def parse_date(text: str) -> datetime:
    for fmt in ("%Y%m%d%H", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"invalid date '{text}' (use YYYYMMDD or YYYYMMDDHH)")


def find_staged(src: Path, start: datetime, end: datetime, run: str | None, component: str | None):
    """Yield (cycle, staged_dir) for each analysis/<component> directory in range."""
    logger.info("Searching %s for %s/<HH>/analysis/%s/%s from %s to %s", src,
                f"{run}.YYYYMMDD" if run else "<run>.YYYYMMDD", component or "<component>", MARKER,
                start.strftime("%Y%m%d%H"), end.strftime("%Y%m%d%H"))
    for day in sorted(src.iterdir()):
        m = DAY_RX.match(day.name)
        if not (m and day.is_dir()):
            logger.debug("skip %s: not a <run>.YYYYMMDD directory", day)
            continue
        if run and m["run"] != run:
            logger.debug("skip %s: run is not '%s'", day, run)
            continue
        for hh in sorted(day.iterdir()):
            if not (hh.is_dir() and re.fullmatch(r"\d{2}", hh.name)):
                logger.debug("skip %s: not an HH directory", hh)
                continue
            try:
                cycle = datetime.strptime(m["ymd"] + hh.name, "%Y%m%d%H")
            except ValueError:
                logger.debug("skip %s: invalid cycle", hh)
                continue
            if not start <= cycle <= end:
                logger.debug("skip %s: outside date range", hh)
                continue
            comp_root = hh / "analysis"
            if not comp_root.is_dir():
                logger.warning("%s: missing directory %s", cycle.strftime("%Y%m%d%H"), comp_root)
                continue
            for comp in sorted(comp_root.iterdir()):
                if not comp.is_dir() or (component and comp.name != component):
                    logger.debug("skip %s: component filter", comp)
                    continue
                yield cycle, comp


def copy_staged(staged: Path, dest: Path, overwrite: bool = False) -> tuple[int, int]:
    """Copy the files listed in the marker into dest; returns (copied, problems)."""
    marker = staged / MARKER
    if not marker.is_file():
        logger.warning("%s: no %s (not staged yet?)", staged, MARKER)
        return 0, 1
    try:
        info = json.loads(marker.read_text())
        files = info["files"]
    except (OSError, ValueError, KeyError) as exc:
        logger.error("%s: unreadable marker: %s", marker, exc)
        return 0, 1
    if info.get("missing"):
        logger.warning("%s: obs spaces missing from tarball: %s", staged, ", ".join(info["missing"]))
    copied = problems = 0
    for obs_space, fname in sorted(files.items()):
        name = Path(fname).name  # never let a marker write outside dest
        srcfile = staged / name
        if not srcfile.is_file():
            logger.error("%s: %s listed in marker but not found at %s", obs_space, name, srcfile)
            problems += 1
            continue
        out = dest / name
        if out.exists() and not overwrite:
            logger.debug("skip %s: already exists", out)
            continue
        dest.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(name + ".part")
        shutil.copyfile(srcfile, tmp)
        tmp.replace(out)
        copied += 1
    return copied, problems


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("-i", "--input", required=True, type=Path, help="root containing <run>.YYYYMMDD/")
    ap.add_argument("-o", "--output", required=True, type=Path, help="flat directory to copy diag files into")
    ap.add_argument("-s", "--start", required=True, type=parse_date, help="first cycle (YYYYMMDD[HH])")
    ap.add_argument("-e", "--end", required=True, help="last cycle (YYYYMMDD[HH]); a bare date includes all its cycles")
    ap.add_argument("-r", "--run", default="gdas", help="run to use (default gdas)")
    ap.add_argument("-c", "--component", default="atmos", help="component to use (default atmos)")
    ap.add_argument("--overwrite", action="store_true", help="replace existing files")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every directory skipped and why")
    args = ap.parse_args(argv)
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    try:
        end = parse_date(args.end)
    except argparse.ArgumentTypeError as exc:
        ap.error(str(exc))
    if len(args.end) == 8:
        end = end.replace(hour=23)

    if not args.input.is_dir():
        logger.error("Input is not a directory: %s", args.input)
        return 2
    if end < args.start:
        logger.error("End date is before start date")
        return 2

    total = problems = cycles = 0
    for cycle, staged in find_staged(args.input, args.start, end, args.run, args.component):
        cycles += 1
        n, bad = copy_staged(staged, args.output, args.overwrite)
        logger.info("%s: copied %d file(s) from %s", cycle.strftime("%Y%m%d%H"), n, staged)
        total += n
        problems += bad
    if not cycles:
        logger.warning("No matching directories found; entries in %s: %s", args.input,
                       ", ".join(p.name for p in sorted(args.input.iterdir())[:10]) or "nothing")
    logger.info("Copied %d file(s) from %d cycle(s); %d problem(s)", total, cycles, problems)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
