# Issue #18 Verification & Handoff — Safe Social Post Resolution

Date: 2026-12-13
Branch: `issue-18-social-resolution`
Worktree: `/tmp/holocron-spec15-issue18`
Base integration at start: `20defda`
Latest merged `spec-15-integration`: `0b00b9a` (merged via `fe5534d`; concurrent unreviewed `#20` branch not merged)

## Delivered Vertical Slices

1. **Validated public connection transport (`3c9abf6`)**
   - Added [`holocron/public_fetch.py`](../../holocron/public_fetch.py) using direct `http.client.HTTPConnection` / `HTTPSConnection` subclasses pinned to single-lookup DNS addresses validated as globally routable unicast IPs (rejecting loopback, RFC1918/private, link-local, multicast, reserved, unspecified, and IPv4-mapped private IPv6 addresses before any socket connect).
   - Preserves `Host` header (including non-default ports), TLS SNI (`server_hostname`), and default certificate verification (`CERT_REQUIRED`, `check_hostname=True`).
   - Explicitly avoids `urllib.request.ProxyHandler` and environment proxies (`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`).
   - Enforces hop-by-hop bounded redirects (max 5 hops, cycle detection, approved host + `robots.txt` validation at every hop, route-specific size limits including exact `arxiv.org/html/...` 4 MiB bound vs 512 KiB generic and 128 KiB robots), streaming chunk size limits without relying on `Content-Length`, and a shared monotonic elapsed deadline across redirects, headers, and chunked body reads.
   - Updated [`holocron/worker.py`](../../holocron/worker.py) and deterministic lower network-boundary tests in [`tests/test_public_source.py`](../../tests/test_public_source.py).

2. **Accessible social post resolution, commentary attribution, and convergence (`15b7546`)**
   - Added [`holocron/social.py`](../../holocron/social.py) (`social_post_contexts` table, public X/LinkedIn HTML inspection, login/JS-wall detection, candidate external link extraction, and shared atomic convergence helper).
   - Extended [`holocron/source_links.py`](../../holocron/source_links.py) and [`holocron/app.py`](../../holocron/app.py) to treat `social_post_resolution` alongside `direct_source_recovery` across transitive chains, terminal-item guards, and discovery/worker exclusions.
   - Updated [`holocron/worker.py`](../../holocron/worker.py) so social resolution runs independently of inference pause (`acquire_only=True`), records honest `source_acquisition` / `local_no_inference` (`not_applicable`) activity without dangling leases, keeps social post commentary completely out of underlying article analyzer payloads, analyzes substantive standalone posts directly with `fetched-social-post` provenance, and converges multiple social posts + direct captures onto one committed analysis per source version.
   - Updated [`holocron/reader_ui.py`](../../holocron/reader_ui.py), [`holocron/workspace.py`](../../holocron/workspace.py), and [`tests/test_analysis_pause_ui.py`](../../tests/test_analysis_pause_ui.py) to surface attributed post commentary separately from underlying source claims, index linked commentary in library search, and replace obsolete "LinkedIn posts and short links are not supported" copy.

3. **Ambiguous multi-link owner selection & worker network-boundary tests (`fe65573`)**
   - Added `select_social_source` and `POST /items/<id>/select-source` in [`holocron/app.py`](../../holocron/app.py) with owner auth, same-origin CSRF checks, candidate allowlist verification, active-lease and already-resolved guards, and optional standalone-post selection when retained post text is substantive.
   - Added durable `#select-source` selection UI in [`holocron/reader_ui.py`](../../holocron/reader_ui.py) and inbox action link in [`holocron/workspace.py`](../../holocron/workspace.py).
   - Added HTTP/worker/restart acceptance tests in [`tests/test_social_resolution.py`](../../tests/test_social_resolution.py) covering single-link resolution while inference paused, standalone posts, multi-post + direct convergence, inaccessible/login/JS/robots fallbacks, ambiguous multi-link selection + standalone override, social short-link redirect convergence, and worker network-boundary failure handling.

4. **Integration sync (`fe5534d`)**
   - Merged latest `spec-15-integration` (`0b00b9a`) into `issue-18-social-resolution` with zero conflicts.

## Verification Checks Run

All checks executed against isolated temporary SQLite databases with deterministic localhost HTTP, socket/TLS/DNS, clock, and provider fixtures. No live network requests, no live inference calls, no owner data edits, no serving checkout edits, and no pushes were performed.

- `python3 -m unittest discover -s tests -p test_public_source.py -v` — **14/14 OK** (re-verified post-merge)
- `python3 -m unittest discover -s tests -p test_social_resolution.py -v` — **7/7 OK**
- `python3 -m unittest discover -s tests -p test_analysis_pause_ui.py -v` — **5/5 OK**
- `python3 -m unittest discover -s tests -p test_batch_recovery.py -v` — **10/10 OK**
- `python3 -m unittest discover -s tests -p test_source_library.py -v` — **8/8 OK**
- `python3 -m unittest discover -s tests -p test_processing_usage.py -v` — **11/11 OK**
- `python3 -m unittest discover -s tests -p test_reader_ui.py -v` — **7/7 OK**
- `python3 -m unittest discover -s tests -p test_workspace.py -v` — **6/6 OK**
- `python3 -m unittest discover -s tests -p test_analysis.py -v` — **7/7 OK**
- `python3 -m unittest discover -s tests -p test_capture.py -v` — **4/4 OK**
- `python3 -m unittest discover -s tests -p test_mvp_app.py -v` — **3/3 OK**
- `python3 -m unittest discover -s tests -p test_backlog.py -v` — **8/8 OK** (verified before handoff commit)
- `python3 -m unittest discover -s tests -p test_runtime.py -v` — **14/14 OK** (verified after Slice 1)
- `python3 -m py_compile ...` and `git diff --check 0b00b9a..HEAD` — **0 issues**

## Honest Limitations & Notes

- **OS DNS lookup timeout**: Python's `socket.getaddrinfo` is a synchronous OS resolver call without a kernel timeout parameter. Elapsed monotonic deadlines are checked immediately before and after DNS resolution and enforced via decreasing `sock.settimeout(remaining)` across TCP connect, TLS handshake, HTTP request send, response header parsing, and every bounded body read chunk; a stalled OS DNS resolver itself remains bounded by the OS resolver rather than preemptively interrupted by Python.
- **Unrun unrelated test modules**: Discovery connector suites (`test_discovery.py`, `test_arxiv.py`, `test_hn.py`, `test_kev.py`, `test_review.py`, `test_retrieval.py`, `test_live_contract_repro.py`) were not run in this session; all directly affected ingestion, transport, recovery, accounting, reader, workspace, analysis, capture, backlog, runtime, and MVP suites passed (104 targeted tests total across 13 files).
- **Concurrent `#20` scheduling branch**: Not merged because `#20` is not yet landed in `spec-15-integration`. When `#20` lands, reconcile worker claim/reservation queries in `holocron/worker.py` (which keeps `social.py` and `public_fetch.py` cleanly modularized to minimize merge surface).
- **Owner live trial (`#21`)**: Still gated on explicit owner-selected live batch, bounded live budget authorization, and desktop/mobile browser walkthrough.
