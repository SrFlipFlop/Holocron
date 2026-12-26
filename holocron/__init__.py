"""Holocron's local capture app."""
# Keep this module parseable by old interpreters so they reach the check below
# instead of failing on newer syntax in the submodules.
import sys

if sys.version_info < (3, 12):
    sys.stderr.write(
        "Holocron requires Python 3.12 or newer; this is Python %d.%d.%d (%s).\n"
        "Create the virtual environment with a newer interpreter, for example:\n"
        "  python3.12 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt\n"
        % (sys.version_info[0], sys.version_info[1], sys.version_info[2], sys.executable)
    )
    raise SystemExit(1)
