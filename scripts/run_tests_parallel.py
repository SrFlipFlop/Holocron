"""Run the unittest suite with each test module in its own process.

Usage, from the repository root:

    python3 scripts/run_tests_parallel.py            # every tests/test_*.py
    python3 scripts/run_tests_parallel.py -j 4       # at most four processes
    python3 scripts/run_tests_parallel.py test_capture test_review

Each module runs as ``python -m unittest <module>`` with the repository root
and ``tests/`` on ``PYTHONPATH``, so it sees the same imports as
``python -m unittest discover -s tests``. Output is shown only for modules
that fail. The exit status is non-zero if any module fails, errors, or runs
no tests. The serial command remains the reference run.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
STATUS = re.compile(r"^(OK|FAILED)(?: \((.*)\))?\s*$", re.MULTILINE)


def discover_modules():
    # Start the largest modules first so a slow one does not run alone at the end.
    paths = sorted(TESTS.glob("test_*.py"), key=lambda path: (-path.stat().st_size, path.name))
    return [path.stem for path in paths]


def run_module(module, verbose):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), str(TESTS)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    command = [sys.executable, "-m", "unittest"] + (["-v"] if verbose else []) + [module]
    started = time.monotonic()
    completed = subprocess.run(
        command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return module, completed.returncode, completed.stdout, time.monotonic() - started


def summarize(output):
    ran = RAN.findall(output)
    status = STATUS.findall(output)
    counts = {"failures": 0, "errors": 0, "skipped": 0, "expected failures": 0,
              "unexpected successes": 0}
    if status:
        for part in filter(None, (status[-1][1] or "").split(", ")):
            key, _, value = part.partition("=")
            if key in counts and value.isdigit():
                counts[key] = int(value)
    return (int(ran[-1]) if ran else 0), counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("modules", nargs="*", help="test module names (default: all)")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 2,
                        help="parallel processes (default: CPU count)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="pass -v to unittest and print every module's output")
    args = parser.parse_args(argv)

    modules = args.modules or discover_modules()
    if not modules:
        print("No test modules found.", file=sys.stderr)
        return 1

    started = time.monotonic()
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    failed = []
    durations = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(run_module, module, args.verbose) for module in modules]
        for future in as_completed(futures):
            module, returncode, output, elapsed = future.result()
            durations.append((elapsed, module))
            ran, counts = summarize(output)
            totals["tests"] += ran
            for key in ("failures", "errors", "skipped"):
                totals[key] += counts[key]
            ok = returncode == 0 and ran > 0
            print(f"{'ok  ' if ok else 'FAIL'} {module} ({ran} tests, {elapsed:.1f}s)", flush=True)
            if not ok:
                failed.append(module)
            if args.verbose or not ok:
                print(output, flush=True)

    elapsed = time.monotonic() - started
    slowest = ", ".join(f"{name} {seconds:.1f}s" for seconds, name in sorted(durations, reverse=True)[:3])
    print(f"\nRan {totals['tests']} tests in {len(modules)} modules in {elapsed:.1f}s "
          f"with {args.jobs} processes (slowest: {slowest})")
    if failed:
        print(f"FAILED (failures={totals['failures']}, errors={totals['errors']}, "
              f"skipped={totals['skipped']}) in: {', '.join(sorted(failed))}")
        return 1
    print(f"OK (skipped={totals['skipped']})" if totals["skipped"] else "OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
