# Browser Acceptance Verification Report (2026-12-10)

Status: **Passed** in headless Chromium across `390x844` (mobile viewport) and `1280x800` (desktop viewport) using a reversible user-space shared-library bundle in `/tmp`.

## Scope and boundaries

- **Viewport emulation vs physical phone**: Playwright `390x844` emulation verifies responsive layout, text wrapping, and control geometry in desktop Chromium. It does not validate physical phone touch ergonomics, mobile Safari/Android browser quirks, or OS password managers.
- **Headless auth challenge vs interactive login**: Unauthenticated `GET /` was verified to return `401` with `"Sign in as owner"`. Authenticated navigation used Playwright `http_credentials`, which automatically answers the HTTP Basic `401` challenge without an interactive browser credential dialog.
- **Synthetic fixtures vs live model quality**: `scripts/verify_browser.py` uses an ephemeral loopback server (`127.0.0.1:0`), temporary SQLite databases, and deterministic `holocron.worker.process_next` fixtures. No live fetches, external credentials, or model-quality evaluations were run.

## Environment and user-space setup

- OS / Arch: Ubuntu `24.04 LTS` (`noble`), `x86_64`
- Python: `3.12.3` (`/usr/bin/python3`)
- Isolated Playwright venv (outside repo): `/tmp/holocron-browser-tools` (`playwright==1.65.3`, `greenlet==3.5.6`)
- Browser binaries (`PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries`):
  - `chromium_headless_shell-1255`: Chrome Headless Shell `159.0.8154.6`
  - `chromium-1255`: Chrome for Testing `159.0.8154.6`
- User-space shared libraries (no `sudo`, no system package installs, no global config edits):
  - Downloaded official Ubuntu `noble` `amd64` packages into `/tmp/holocron-browser-libs/packages`:
    - `libnspr4` (`2:4.35-1.1build1`)
    - `libnss3` (`2:3.98-1ubuntu0.3`)
    - `libasound2t64` (`1.2.11-1ubuntu0.6`)
  - Extracted via `dpkg-deb -x` into `/tmp/holocron-browser-libs/root`
  - Rechecked `ldd` on `chrome-headless-shell` with `LD_LIBRARY_PATH=/tmp/holocron-browser-libs/root/usr/lib/x86_64-linux-gnu`: all shared libraries resolved (`0` missing).
- Repo runtime dependencies: unchanged (`requirements.txt` untouched).

## Product defect found and fixed

First real-browser execution failed at `POST /capture` with `403 Cross-site capture rejected.`:

- **Cause**: `holocron/app.py` sent `Referrer-Policy: no-referrer`, which causes Chromium (per Fetch spec) to send `Origin: null` on same-origin form `POST` submissions; Holocron's CSRF check rejects `Origin: null`. Existing HTTP tests manually injected `Origin: self.base` and missed this.
- **Fix**: Changed `Referrer-Policy` to `same-origin` in `holocron/app.py` (still withholds `Referer` on all cross-origin links while allowing browsers to send the same-origin `Origin` header on form POSTs; `Origin: null` remains rejected with `403`).
- **Regression test**: Added `test_referrer_policy_preserves_same_origin_post_origin_header` and an `Origin: null` `403` check in `tests/test_capture.py`.

## Verified flows (`390x844` and `1280x800`)

Both viewports passed every step in `scripts/verify_browser.py`:

1. Unauthenticated `GET /` returns `401` (`Sign in as owner`); credentialed context completes Basic Auth challenge and loads `/`.
2. Long URL + private note capture (`POST /capture` -> `303` -> `/items/1`) displays note and `Waiting for analysis`.
3. Duplicate capture with uppercase host and fragment reuses `/items/1`, preserves both private notes, and keeps `1 waiting job`.
4. Waiting job is visible on `/` and `/backlog`.
5. Deterministic `process_next` creates proposal `/proposals/1`; browser opens proposal, clears owner prose, corrects cited claim wording, acknowledges warning, and submits `Correct` (`Status: correct`).
6. `/search?q=Security` finds and opens `/pages/1` with corrected claim and no uncited owner-contribution label.
7. Citation link opens `/sources/1#passage-1` showing the retained title and passage.
8. Second URL capture + `process_next` + `Accept` on `/proposals/2` updates `/pages/1` to version `#2`, while `/pages/1/versions/1` preserves version `#1` without the second contribution.
9. Server restart against the same SQLite file and a fresh browser context reads back `/search?q=Security`, `/pages/1` (v2), `/pages/1/versions/1` (v1), and `/items/1` (both notes).
10. Layout geometry checks passed on every visited page: `scrollWidth <= innerWidth` and all visible `a, button, input, textarea` bounds within viewport width.

## Visual inspection and screenshots

Screenshots captured under `docs/verification/assets/` and visually inspected:

- Mobile (`390x844`):
  - `docs/verification/assets/mobile-inbox-waiting.png`
  - `docs/verification/assets/mobile-proposal.png`
  - `docs/verification/assets/mobile-page-latest.png`
  - `docs/verification/assets/mobile-page-after-restart.png`
- Desktop (`1280x800`):
  - `docs/verification/assets/desktop-inbox-waiting.png`
  - `docs/verification/assets/desktop-proposal.png`
  - `docs/verification/assets/desktop-page-latest.png`
  - `docs/verification/assets/desktop-page-after-restart.png`

Visual check confirmed readable typography, clean long-URL wrapping inside the card on `390x844`, clear form controls and diff/citation sections, and identical post-restart rendered state. (Minor non-blocking styling note: the review acknowledgement checkbox is horizontally centered due to `input { width: 100%; }`, remains visible and clickable.)

## Commands executed

```bash
mkdir -p /tmp/holocron-browser-libs/packages /tmp/holocron-browser-libs/root
(cd /tmp/holocron-browser-libs/packages && apt-get download libnspr4 libnss3 libasound2t64)
for deb in /tmp/holocron-browser-libs/packages/*.deb; do dpkg-deb -x "$deb" /tmp/holocron-browser-libs/root; done

LD_LIBRARY_PATH=/tmp/holocron-browser-libs/root/usr/lib/x86_64-linux-gnu \
  PLAYWRIGHT_BROWSERS_PATH=/tmp/holocron-browser-binaries \
  /tmp/holocron-browser-tools/bin/python scripts/verify_browser.py \
  --screenshots-dir docs/verification/assets

python3 -m unittest tests/test_capture.py
python3 -m unittest discover -s tests -p 'test_review.py'
```
