# Issue #18 elapsed public acquisition deadline

Assigned worktree: `/tmp/holocron-spec15-issue18-deadline`; branch `issue-18-transport-deadline-fix`. Baseline transport checkpoint: `3c9abf6`. Scope is transport cancellation; social discovery/fallback remains separately owned. TDD seams were owner-preconfirmed HTTP/worker and lower network boundaries.

## Reproduction and change

The new AF_UNIX body-trickle regression failed on the baseline: a 0.15-second budget returned only after **1.516 seconds**. The first fixed run returned in **0.154 seconds** and the wire peer observed cleanup. Stalled DNS failed the new regression because it called the uncancellable in-process resolver; the fixed real sleeping-child fixture returned in **0.152 seconds**, with the child killed, reaped and its pipe closed.

DNS now executes the stdlib OS resolver in a disposable isolated Python interpreter, with argument arrays and no shell. The child receives only host/port, emits at most 256 records, and makes no HTTP connection. Parent communication uses the remaining shared budget, kills and reaps on expiration, then validates every returned address exactly as before. No abandoned resolver thread or accumulating children are used. Existing DNS fixtures now substitute the `_resolve_dns` external resolver boundary; patching the parent's `socket.getaddrinfo` cannot exercise an exec child. A separate actual-helper IPC test installs a child-side resolver fixture and prohibits network creation in both processes.

Once connected, a joined deadline timer shuts down the owned socket at the remaining deadline. Shutdown interrupts the real stdlib header parser and buffered body reads, whose individual socket waits previously permitted indefinite trickles. The request thread alone closes responses/connections; the timer is cancelled and joined before cleanup/return. Deadline-triggered EOF/parser/socket errors become the existing readable TimeoutError. An elapsed check after headers also prevents accepting a completed redirect after the shared budget expires.

Connect attempts, TLS handshakes and `sendall` continue using the remaining socket timeout. Their stdlib APIs already apply timeout to the complete connect/handshake/send operation rather than each successful byte. The new tests exercise a real stalled TLS handshake and saturated send queue. A real verified TLS body trickle also proves socket shutdown interrupts encrypted buffered reads. Its checked-in PEM contains an intentionally public **test-only** key/certificate for `publisher.example`, trusted only by the fixture's client context; production continues using the unchanged default verifying context.

Pinned numeric addresses, public-address validation, original Host/SNI/certificate verification, proxy exclusion, approved hosts, robots policy, redirect cycles/hop counts, per-URL sizes and the shared robots/redirect budget remain intact.

## Checks

- `python3 -m unittest discover -s tests -p test_public_source.py`: **14 passed** after the DNS boundary update.
- `python3 -m unittest discover -s tests -p test_public_fetch_deadline.py`: **8 passed**, including HTTP header/body trickles, verified TLS body trickle, stalled TLS handshake, blocked send, shared robots/redirect wire budget, DNS helper IPC and stalled DNS kill/reap.
- Socket tests prohibit AF_INET/AF_INET6 creation and substitute vetted resolver/connect results. DNS children either sleep or execute a child-side resolver fixture with socket creation forbidden. No live DNS, public HTTP, provider or owner-data calls occurred. Sandbox escalation was needed to send bytes on local socket pairs; the tests' explicit guards remain active during escalated execution.
- The timing assertion allows 0.65 seconds for a 0.15-second deadline; finite trickles last over 1.5 seconds without interruption. This asserts prompt release with scheduling grace, not a production latency SLO. Fixtures join feeders and close endpoints even when assertions fail.

## Limits and review notes

Python documents that process creation cannot be interrupted on some operating systems. Child termination/reaping and timer scheduling also depend on a functioning OS scheduler/kernel. This is bounded cancellation of network/resolver work rather than a hard real-time guarantee under kernel stalls. Isolated interpreter startup is included in the elapsed budget, and no new budget is granted at subsequent robots/document/redirect hops.

A full AF_UNIX accept queue returns EAGAIN immediately on this Linux host, so that discarded exploratory fixture did not establish a blocked TCP-connect timeout. Native connect retains its existing remaining socket timeout; no public TCP request was used to claim stronger evidence. There is no full-suite or complete social-flow acceptance claim here. Coordinator must independently review and consolidate with the other issue #18 branch before integration.

API basis: [Python 3.12 subprocess timeouts](https://docs.python.org/3.12/library/subprocess.html#subprocess.Popen.communicate), [socket sendall/timeout behavior](https://docs.python.org/3.12/library/socket.html#socket.socket.sendall), and [SSL handshake total timeout](https://docs.python.org/3.12/library/ssl.html#ssl.SSLSocket.do_handshake).
