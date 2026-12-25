# Back up and rehearse a SQLite restore

Before upgrading, keep the current code revision and record a few known examples
from the private app. Include a source version and passage, its explanation,
a reviewed proposal and page, an unfinished recovery draft, an explanation depth
and a waiting job with its priority and attempt count.

Stop the app, workers and scheduled discovery commands. Disable external
network access and leave loopback available for local checks. The usual app
launcher can start background work even with analysis paused.

## Make and verify a copy

From the repository root with the current environment active, substitute the
actual database path and two **new** directory names under an existing private
local directory. Use a filesystem supporting hard links. Keep enough space
for both copies. Protect backups like the original, including private notes.

```sh
umask 077
python3 -m holocron.snapshot /private/library.sqlite3 /private/before-upgrade &&
python3 -m holocron.snapshot /private/before-upgrade/holocron.sqlite3 /private/rehearsal
```

Both commands use SQLite backup to include committed WAL changes. Never copy
just the live main file. The command opens the input read-only, checks the
copy for core tables, SQLite integrity and foreign keys, then publishes
`holocron.sqlite3` inside the new directory. Neither command starts an app,
worker or network request. Existing destinations are refused, even empty
directories. On failure, leave the original intact, investigate the error
and retry with a fresh name. An interrupted or failed run can leave a
directory. Only use successful copies from trusted sources.

## Check the rehearsal offline

Use the same code revision. Start only the private HTTP server with a temporary
password and an absent credential file. Adjust the rehearsal path as needed.

```sh
python3 - <<'PY'
from getpass import getpass
from pathlib import Path
from holocron.app import create_server

db = Path("/private/rehearsal/holocron.sqlite3")
auth = db.with_name("unused-auth.json")
if not db.is_file() or auth.exists():
    raise SystemExit("Check rehearsal paths")
with create_server("127.0.0.1", 8765, db, getpass("Temporary password: "), credentials=auth) as server:
    server.serve_forever()
PY
```

Visit http://127.0.0.1:8765/ in a private window. Verify it prompts for
authentication, then sign in as `owner`. Stop with Ctrl-C and repeat the
server command. Compare the recorded examples after restart in the reader,
Review, Library, guided recovery, Settings and Backlog. Check that credentials
show as unconfigured. Avoid processing actions. If anything differs, keep the
original and backup untouched and investigate before upgrading.

The owner password and ChatGPT credential file are separate from SQLite.
Keep secrets in separate secure storage or reauthorize independently.
For actual recovery, repeat the second command into another new directory.
Point the app's `--database` at that verified file. Review restored permissions,
processing settings and queued work before reconnecting credentials or enabling
network and workers. Run only one active library.

For a synthetic rehearsal with local HTTP and fixture responses, run
`python3 -m unittest discover -s tests -p test_snapshot.py`.
