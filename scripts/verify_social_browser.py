#!/usr/bin/env python3
"""Private browser/Supervisor social acceptance with disposable data and no live calls."""
from __future__ import annotations

import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

from verify_browser import VIEWPORTS, assert_layout_and_controls, start_loopback_server, stop_loopback_server
from verify_ingestion_browser import PRIVATE, await_text, require_text
from holocron import public_fetch, runtime, worker

ARTICLE = 'https://publisher.example/canonical'
POST_A = 'https://x.com/alice/status/901'
POST_B = 'https://x.com/bob/status/902'
AMBIGUOUS = 'https://x.com/dave/status/903'
LONG = 'https://www.linkedin.com/posts/long-essay'
STANDALONE = 'https://www.linkedin.com/posts/standalone'
GATED = 'https://x.com/gated/status/904'
SHELL = 'https://www.linkedin.com/posts/login-shell'
TARGET = 'https://publisher.example/selected'
UNSELECTED = 'https://publisher.example/unselected'


def document(title, author, content, wrapper='article'):
    return (f'<title>{title}</title><meta name="author" content="{author}"/>'
            f'<{wrapper}>{content}</{wrapper.split()[0]}>')


def run_flow(browser, name, viewport):
    with tempfile.TemporaryDirectory(prefix='holocron-browser-social-') as tmp:
        database, credentials = Path(tmp) / 'acceptance.sqlite3', Path(tmp) / 'dummy-auth.json'
        credentials.write_text('{}')
        password = 'isolated-social-browser-password'
        payloads, fetched = [], []
        aliases = {'https://t.co/first': ARTICLE, 'https://t.co/second': ARTICLE}
        links = f'<a href="{TARGET}">Selected paper</a><a href="{UNSELECTED}">Other paper</a>'
        pages = {
            ARTICLE: '<title>Canonical publisher paper</title><meta property="og:site_name" content="Canonical Press"/>'
                     '<p>Publisher evidence: durable queues retain committed entries through process restarts and laptop sleeps.</p>',
            POST_A: document('Alice on X', 'Alice Engineer', '<p>Alice commentary about caching.</p><br/>'
                             '<p>AFTER-BR retained context.</p><a href="https://t.co/first">Paper</a>'),
            POST_B: document('Bob on X', 'Bob Engineer', '<p>Bob commentary about durability.</p><img src="photo.jpg"/>'
                             '<p>AFTER-IMG retained context.</p><a href="https://t.co/second">Paper</a>', 'div role="article"'),
            AMBIGUOUS: document('Dave comparison', 'Dave Analyst', '<p>Dave compares local durability approaches with enough substantive context for later reading.</p>' + links),
            LONG: document('Long social essay', 'Ada Writer', '<p>' + 'Substantive partial post evidence. ' * 2000 + '</p>' + links),
            STANDALONE: document('Standalone durability post', 'Carol Engineer', '<p>Standalone evidence: SQLite WAL queues provide predictable durability across laptop sleeps without an external broker.</p>'),
            GATED: '<title>X</title><p>JavaScript is not available. Please enable JavaScript or switch to a supported browser.</p>',
            SHELL: '<title>LinkedIn Login, Sign in</title><main><p>Sign in to LinkedIn to see this post.</p><p>' +
                   'Email or phone. Password. Forgot password? Sign in. Continue with Google. New to LinkedIn? Join now. ' * 15 + '</p></main>',
            TARGET: '<title>Selected durability paper</title><p>Selected publisher evidence: explicit owner selection preserves intent and avoids crawling unselected pages.</p>',
        }

        def source(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            fetched.append(url)
            assert url != UNSELECTED, 'Unselected source must never be fetched'
            if url in aliases:
                raise public_fetch.HopRedirect(aliases[url], status=302)
            assert url in pages, f'Unexpected external source: {url}'
            return pages[url]

        def provider(payload, **_kwargs):
            assert PRIVATE not in repr(payload), 'Private note reached provider'
            if payload['url'] == ARTICLE:
                for forbidden in ('Alice commentary', 'Bob commentary', 'AFTER-BR', 'AFTER-IMG'):
                    assert forbidden not in repr(payload), 'Discovery commentary entered publisher analysis'
                assert payload['publisher'] == 'Canonical Press'
            if payload['url'] == LONG:
                assert payload['coverage'] == 'truncated'
            payloads.append(payload)
            return {'brief_summary': 'Social fixture source explanation.',
                    'detailed_summary': 'Silver heron retrieval phrase with retained source scope.',
                    'takeaways': [{'kind': 'claim', 'text': 'Retained evidence is inspectable.'}],
                    'claims': [{'text': 'Retained evidence is inspectable.', 'passage_id': 1}],
                    'topic': 'Social durability'}

        def analyze(database, *, allowed_hosts, **_kwargs):
            return worker.process_next(database, fetcher=partial(worker.fetch_public_source, allowed_hosts=allowed_hosts),
                                       analyzer=provider, provider='fixture', model='fixture', billing_mode='fixture', app_managed=True)

        server, thread, base = start_loopback_server(database, password)
        server.credentials = credentials
        supervisor = runtime.Supervisor(database, credentials, interval=.1, analyzer=analyze)

        def session():
            context = browser.new_context(viewport=viewport, http_credentials={'username': 'owner', 'password': password})
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort())
            tab = context.new_page()
            tab.set_default_timeout(10000)
            return context, tab

        ctx, page = session()

        def layout(label):
            assert_layout_and_controls(page, viewport, name + ':social-' + label)

        def capture(url):
            page.goto(base + '/inbox')
            panel = page.locator('details.capture-panel').first
            if panel.get_attribute('open') is None:
                panel.locator('summary').click()
            form = page.locator('details.capture-panel form[action="/capture"]')
            form.locator('[name="url"]').fill(url)
            form.locator('[name="note"]').fill(PRIVATE)
            form.locator('button').click()
            page.wait_for_url('**/items/*')
            return page.url.removeprefix(base)

        def restart():
            nonlocal server, thread, base, supervisor, ctx, page
            supervisor.stop()
            ctx.close()
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            server.credentials = credentials
            supervisor = runtime.Supervisor(database, credentials, interval=.1, analyzer=analyze)
            ctx, page = session()

        try:
            with patch('holocron.worker._read_public', side_effect=source), patch(
                    'holocron.worker.urllib.request.urlopen', side_effect=AssertionError('No live provider allowed')), patch(
                    'holocron.chatgpt_auth.urlopen', side_effect=AssertionError('No live OAuth allowed')):
                # Capture direct source first; two distinct redirect discoveries must converge here.
                paths = {url: capture(url) for url in (ARTICLE, POST_A, POST_B, AMBIGUOUS, LONG, STANDALONE, GATED, SHELL)}
                page.goto(base + '/settings')
                page.fill('[name="model"]', 'fixture')
                page.fill('[name="allowed_hosts"]', 'x.com,www.linkedin.com,t.co,publisher.example')
                page.check('main [name="hosts_consent"]')
                page.get_by_role('button', name='Save runtime settings').click()
                supervisor.start()
                await_text(page, base + paths[ARTICLE], 'Retained readable content')
                for url in (POST_A, POST_B):
                    await_text(page, base + paths[url], 'Resolved')
                    require_text(page, 'separate from underlying source claims', PRIVATE)
                    layout('resolved')
                for url in (AMBIGUOUS, LONG):
                    await_text(page, base + paths[url], 'Choose underlying source')
                    require_text(page, TARGET, UNSELECTED)
                    layout('selection')
                for url in (GATED, SHELL):
                    await_text(page, base + paths[url], 'Blocked')
                    body = require_text(page, 'Unblock & analyze', 'More details')
                    assert 'Retained readable content' not in body
                    layout('blocked')
                await_text(page, base + paths[STANDALONE], 'Retained readable content')
                require_text(page, 'Origin: Accessible social post', 'Coverage: full')
                assert not payloads, 'Paused acquisitions must not invoke inference'
                assert TARGET not in fetched and UNSELECTED not in fetched
                page.goto(base + '/processing/attempts/2')
                require_text(page, 'No model inference performed')
                assert PRIVATE not in page.inner_text('main')
                layout('local-attempt')

                # Pending owner choices, retained commentary and source coverage survive a fresh server/session.
                restart()
                page.goto(base + paths[AMBIGUOUS])
                require_text(page, 'Choose underlying source', 'Dave Analyst', PRIVATE)
                form = page.locator('#select-source form').first
                form.locator(f'[value="{TARGET}"]').check()
                form.locator('[name="note"]').fill(PRIVATE)
                form.locator('button').click()
                page.wait_for_url('**/items/*')
                selected_path = page.url.removeprefix(base)
                page.goto(base + paths[LONG])
                require_text(page, 'truncated', 'Choose underlying source')
                page.get_by_role('button', name='Analyze this standalone post instead').click()
                require_text(page, 'Coverage: truncated')
                layout('truncated-standalone')
                # Both recovery forms are exercised through the blocked captures.
                page.goto(base + paths[GATED])
                form = page.locator('main form[data-su-form]')
                form.locator('[name="smart_input"]').fill(ARTICLE)
                with page.expect_navigation(wait_until='domcontentloaded'):
                    form.locator('.su-submit-btn').click()
                page.wait_for_url('**' + paths[ARTICLE])
                page.goto(base + paths[SHELL])
                form = page.locator('main form[data-su-form]')
                form.locator('summary').click()
                form.locator('[name="title"]').fill('Recovered login-shell post')
                form.locator('[name="smart_input"]').fill('Owner supplied substantive post evidence after a login wall prevented public acquisition.')
                form.locator('[name="coverage"]').select_option('excerpt')
                with page.expect_navigation(wait_until='domcontentloaded'):
                    form.locator('.su-submit-btn').click()
                require_text(page, 'Owner-supplied source text', 'Coverage: excerpt')
                page.goto(base + '/settings')
                page.check('main [name="analysis_enabled"]')
                page.check('main [name="plan_consent"]')
                page.get_by_role('button', name='Save runtime settings').click()
                supervisor.start()
                analyzed = (paths[ARTICLE], paths[LONG], paths[STANDALONE], paths[SHELL], selected_path)
                for path in analyzed:
                    await_text(page, base + path, 'Social fixture source explanation.')
                    require_text(page, 'Exact passage', 'claim')
                    layout('analysis')
                supervisor.stop()
                assert len(payloads) == 5, f'Expected five source analyses, got {len(payloads)}'
                assert sum(p['url'] == ARTICLE for p in payloads) == 1
                assert UNSELECTED not in fetched
                page.goto(base + paths[ARTICLE])
                require_text(page, 'Canonical Press', 'Alice Engineer', 'Bob Engineer', 'AFTER-BR', 'AFTER-IMG', POST_A, POST_B, GATED)
                layout('converged')
                restart()
                for path in analyzed:
                    page.goto(base + path)
                    require_text(page, 'Social fixture source explanation.', PRIVATE)
                page.goto(base + paths[LONG])
                require_text(page, 'Coverage: truncated')
                page.goto(base + '/library?q=Silver+heron')
                for path in analyzed:
                    assert page.locator(f'a[href="{path}"]').count() > 0, path
                layout('restart-search')
                with patch('holocron.worker._read_public', side_effect=AssertionError('No refetch after restart')):
                    assert supervisor.tick_analysis() == 'idle'
                assert len(payloads) == 5
        finally:
            supervisor.stop()
            ctx.close()
            stop_loopback_server(server, thread)


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for name, viewport in VIEWPORTS.items():
                run_flow(browser, name, viewport)
                print(f'PASS social {name} ({viewport["width"]}x{viewport["height"]})', flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
