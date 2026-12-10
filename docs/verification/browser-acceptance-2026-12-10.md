# Browser Acceptance Verification Report (2026-12-10)

Status: **Blocked on missing system shared libraries** (no browser pages rendered or screenshots captured).

## Scope and boundaries

- **Device emulation vs physical phone**: Playwright `390x844` viewport emulation tests responsive layout, wrapping, and control geometry inside desktop Chromium. It does not validate physical phone touch ergonomics, OS password prompts, or mobile browser quirks.
- **Deterministic fixtures vs live model usefulness**: `scripts/verify_browser.py` drives an ephemeral loopback server (`127.0.0.1:0`), temporary SQLite databases, and deterministic `holocron.worker.process_next` fixtures. It verifies UI flows and durable state transitions without live source fetches, OAuth credentials, or model-quality evaluation.

## Environment and tool provisioning

- Python: `3.12.3` (`/usr/bin/python3`)
- Isolated Playwright virtualenv (outside repo): `/tmp/holocron-browser-tools` (`playwright==1.65.3`, `greenlet==3.5.6`)
- Browser binaries (outside repo, `PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries`):
  - `chromium-1255`: Chrome for Testing `159.0.8154.6` (`chrome-linux64/chrome`)
  - `chromium_headless_shell-1255`: Chrome Headless Shell `159.0.8154.6` (`chrome-headless-shell-linux64/chrome-headless-shell`)
- Repo dependencies and global config: unchanged (`requirements.txt` untouched).

## Observed blocker

Launching Chromium fails immediately with exit code `127` due to missing OS shared libraries (system package installation and `sudo` are prohibited in this run):

```text
/tmp/holocron-browser-binaries/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell: error while loading shared libraries: libnspr4.so: cannot open shared object file: No such file or directory
```

`ldd` on the downloaded binaries reports missing shared libraries:

- `chrome-headless-shell`: `libnspr4.so`, `libnss3.so`, `libnssutil3.so`, `libasound.so.2`
- `chrome`: `libnspr4.so`, `libnss3.so`, `libnssutil3.so`, `libsmime3.so`, `libasound.so.2`

`/tmp/holocron-browser-tools/bin/playwright install-deps --dry-run chromium` reports 31 missing Ubuntu packages: `fonts-freefont-ttf`, `fonts-ipafont-gothic`, `fonts-liberation`, `fonts-noto-color-emoji`, `fonts-tlwg-loma-otf`, `fonts-unifont`, `fonts-wqy-zenhei`, `gir1.2-glib-2.0`, `libasound2-data`, `libasound2t64`, `libcups2t64`, `libegl-mesa0`, `libfontenc1`, `libgbm1`, `libgl1-mesa-dri`, `libglib2.0-0t64`, `libglib2.0-bin`, `libglib2.0-data`, `libglx-mesa0`, `libnspr4`, `libnss3`, `libxfont2`, `mesa-libgallium`, `mesa-vulkan-drivers`, `x11-xkb-utils`, `xfonts-cyrillic`, `xfonts-encodings`, `xfonts-scalable`, `xfonts-utils`, `xserver-common`, `xvfb`.

## Commands executed

1. `python3 -m venv /tmp/holocron-browser-tools`
2. `/tmp/holocron-browser-tools/bin/python -m pip install playwright` (succeeded: `playwright-1.65.3`)
3. `PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries /tmp/holocron-browser-tools/bin/playwright install chromium` (succeeded: `chromium-1255`, `chromium_headless_shell-1255`)
4. `python3 -m py_compile scripts/verify_browser.py` (succeeded)
5. `PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries /tmp/holocron-browser-tools/bin/python scripts/verify_browser.py` (failed at `playwright.chromium.launch()` with `TargetClosedError` / missing `libnspr4.so`)

## Unblocked rerun command

After installing Chromium OS dependencies (for example via `sudo /tmp/holocron-browser-tools/bin/playwright install-deps chromium`), run:

```bash
PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries /tmp/holocron-browser-tools/bin/python scripts/verify_browser.py --screenshots-dir docs/verification/screenshots
```

`scripts/verify_browser.py` covers `390x844` (mobile) and `1280x800` (desktop) viewports for: unauthenticated `401` + Basic Auth sign-in, long URL + private note capture, duplicate capture identity, waiting job visibility on `/` and `/backlog`, deterministic `process_next`, proposal claim correction with empty owner prose, search/open page, source-version/passage anchor link, historical page version after a second accepted contribution, restart + durable read-back, `scrollWidth <= innerWidth` and control bounds checks, and PNG screenshot capture.
