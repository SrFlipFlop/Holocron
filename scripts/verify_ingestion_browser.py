#!/usr/bin/env python3
"""Deterministic #21 readiness through the real private browser and supervisor.

Uses isolated SQLite, source transport/provider fixtures and dummy credentials.
Does not contact a source or model, publish knowledge, or authorize a live trial.
Run with the same Playwright installation as scripts/verify_browser.py.
"""
from __future__ import annotations

import tempfile
import time
from functools import partial
from pathlib import Path
from unittest.mock import patch

from verify_browser import (VIEWPORTS, assert_layout_and_controls,
                            start_loopback_server, stop_loopback_server)
from holocron import runtime, worker

PRIVATE = 'PRIVATE-BROWSER-CONTEXT-NEVER-SEND'
ARTICLE = 'https://example.com/article'
ABSTRACT = 'https://arxiv.org/abs/2612.02443v1'
PAPER = 'https://arxiv.org/html/2612.02442v1'
BLOCKED_LINK = 'https://example.com/blocked-link'
BLOCKED_TEXT = 'https://example.com/blocked-text'


def require_text(page, *values):
    body = page.inner_text('main')
    for value in values:
        assert value.casefold() in body.casefold(), f'{page.url}: missing {value!r}'
    return body


def await_text(page, url, text):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        page.goto(url)
        if text in page.inner_text('main'):
            return
        page.wait_for_timeout(150)
    raise AssertionError(f'{url}: background worker did not expose {text!r}')


def fixture_transport(url, *_args, **_kwargs):
    if url.endswith('/robots.txt'):
        return 'User-agent: *\nAllow: /\n'
    if url in (BLOCKED_LINK, BLOCKED_TEXT):
        raise ValueError('Fixture source inaccessible; supply a direct source or pasted text.')
    return {
        ARTICLE: '<title>Durable advisory</title><p>Versions 1.0 to 1.4 are affected.</p>'
                 '<p>Upgrade affected installations to version 1.5. Retain the original evidence for later inspection.</p>',
        ABSTRACT: '<title>Archive abstract</title><blockquote class="abstract">' +
                  'Abstract evidence remains available during inference waits. ' * 4 + '</blockquote>',
        PAPER: '<title>Bounded paper</title><p>' + 'Retained paper evidence. ' * 2200 + '</p>',
    }[url]


def run_flow(browser, name, viewport):
    with tempfile.TemporaryDirectory(prefix='holocron-browser-readiness-') as tmp:
        database = Path(tmp) / 'acceptance.sqlite3'
        credentials = Path(tmp) / 'dummy-credentials.json'
        credentials.write_text('{}')
        password = 'isolated-browser-readiness-password'
        payloads = []

        def fixture_provider(payload, **_kwargs):
            assert PRIVATE not in repr(payload), 'Private note reached provider boundary'
            payloads.append(payload)
            return {
                'brief_summary': 'Deterministic source explanation.',
                'detailed_summary': 'Amber compass retrieval phrase. Read the retained scope before applying findings.',
                'takeaways': [{'kind': 'claim', 'text': 'Retained evidence is inspectable.'},
                              {'kind': 'interpretation', 'text': 'Scope limits the explanation.'},
                              {'kind': 'application', 'text': 'Inspect the original passage before acting.'}],
                'claims': [{'text': 'Retained evidence is inspectable.', 'passage_id': 1}],
                'topic': 'Durable sources',
            }

        server, thread, base = start_loopback_server(database, password)
        server.credentials = credentials
        def analyze(database, *, allowed_hosts, **_kwargs):
            return worker.process_next(database,
                fetcher=partial(worker.fetch_public_source, allowed_hosts=allowed_hosts),
                analyzer=fixture_provider, model='fixture', provider='fixture', billing_mode='fixture', app_managed=True)

        supervisor = runtime.Supervisor(database, credentials, interval=.2, analyzer=analyze)
        ctx = browser.new_context(viewport=viewport, http_credentials={'username': 'owner', 'password': password})
        page = ctx.new_page()
        page.set_default_timeout(10000)
        # Browser subresources are restricted to the temporary local application.
        ctx.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort())
        try:
            anon = browser.new_context(viewport=viewport)
            assert anon.new_page().goto(base + '/library').status == 401
            anon.close()
            assert ctx.request.post(base + '/capture', form={'url': ARTICLE},
                                    headers={'Origin': 'https://untrusted.example'}).status == 403
            page.goto(base + '/inbox')
            form = page.locator('details.capture-panel form[action="/capture"]')
            panel = page.locator('details.capture-panel').first
            if panel.get_attribute('open') is None:
                panel.locator('summary').click()
            form.locator('[name="url"]').fill('\n'.join((ARTICLE, ABSTRACT, PAPER, BLOCKED_LINK,
                                                       BLOCKED_TEXT, ARTICLE + '#duplicate', 'not-a-url')))
            form.locator('[name="note"]').fill(PRIVATE)
            form.locator('button').click()
            require_text(page, "Batch preview", "5 new", "1 duplicate", "1 invalid")
            page.get_by_role("button", name="Save batch").click()
            page.wait_for_url('**/inbox?batch=*')
            batch_path = page.url.removeprefix(base)
            require_text(page, 'Batch capture summary', '5 saved', '1 duplicate', '1 invalid', 'not-a-url')
            assert_layout_and_controls(page, viewport, name + ':batch')

            # Approvals below apply only to dummy credentials and the disposable fixture database.
            page.goto(base + '/settings')
            page.fill('[name="model"]', 'fixture')
            page.fill('[name="allowed_hosts"]', 'example.com,arxiv.org')
            page.check('main [name="hosts_consent"]')
            page.get_by_role('button', name='Save runtime settings').click()
            with patch('holocron.worker._read_public', side_effect=fixture_transport):
                supervisor.start()
                for item, coverage in ((1, 'full'), (2, 'abstract-only'), (3, 'truncated')):
                    await_text(page, base + f'/items/{item}', 'Retained readable content')
                    body = require_text(page, 'Coverage: ' + coverage, 'Analysis is paused')
                    assert 'Deterministic source explanation.' not in body
                    assert_layout_and_controls(page, viewport, name + ':retained-' + coverage)
                for item in (4, 5):
                    await_text(page, base + f'/items/{item}', 'Blocked')
                    require_text(page, 'Unblock & analyze', 'More details')
                # Direct recovery converges on the already captured article.
                page.goto(base + '/items/4')
                form = page.locator('main form[data-su-form]')
                form.locator('summary').click()
                form.locator('[name="smart_input"]').fill(ARTICLE + '#recovered')
                form.locator('[name="note"]').fill(PRIVATE)
                with page.expect_navigation(wait_until='domcontentloaded'):
                    form.locator('.su-submit-btn').click()
                page.wait_for_url('**/items/1')
                require_text(page, BLOCKED_LINK, PRIVATE)
                # Pasted excerpt explicitly retains provenance separately from the private note.
                page.goto(base + '/items/5')
                form = page.locator('main form[data-su-form]')
                form.locator('summary').click()
                form.locator('[name="title"]').fill('Recovered excerpt')
                form.locator('[name="attribution"]').fill('Fixture author')
                form.locator('[name="coverage"]').select_option('excerpt')
                form.locator('[name="smart_input"]').fill('Supplied excerpt evidence remains readable.\nA second retained passage describes its scope.')
                form.locator('[name="note"]').fill(PRIVATE)
                with page.expect_navigation(wait_until='domcontentloaded'):
                    form.locator('.su-submit-btn').click()
                require_text(page, 'Owner-supplied source text', 'Coverage: excerpt', 'Fixture author')
                # Standalone supplied post does not invent an underlying article.
                page.goto(base + '/inbox')
                page.locator('details.text-capture-panel summary').click()
                form = page.locator('form[action="/capture/text"]')
                form.locator('[name="title"]').fill('Standalone archive post')
                form.locator('[name="coverage"]').select_option('full')
                form.locator('[name="source_text"]').fill('Standalone post evidence survives local restart without an external article.')
                form.locator('[name="note"]').fill(PRIVATE)
                form.locator('button').click()
                page.wait_for_url('**/items/6')
                assert 'Read original source' not in require_text(page, 'Coverage: full')
                page.goto(base + '/settings')
                page.check('main [name="analysis_enabled"]')
                page.check('main [name="plan_consent"]')
                page.get_by_role('button', name='Save runtime settings').click()
                for item in (1, 2, 3, 5, 6):
                    await_text(page, base + f'/items/{item}', 'Deterministic source explanation.')
                    page.get_by_text('Detailed summary', exact=True).click()
                    require_text(page, 'Brief summary', 'Detailed summary', 'claim', 'interpretation',
                                 'application', 'Exact passage', 'Amber compass', 'Analyzed')
                    assert_layout_and_controls(page, viewport, name + ':analyzed-' + str(item))
                supervisor.stop()
            assert len(payloads) == 5, f'Expected one analysis per retained source version: {len(payloads)}'
            assert {p['coverage'] for p in payloads} == {'full', 'abstract-only', 'truncated', 'excerpt'}
            page.goto(base + '/items/1')
            page.locator('a[href^="/sources/"][href*="#passage-"]').first.click()
            require_text(page, 'Versions 1.0 to 1.4 are affected.')
            assert_layout_and_controls(page, viewport, name + ':exact-evidence')
            for path in ('/library?q=Amber+compass', '/topics?name=Durable+sources', '/'):
                page.goto(base + path)
                require_text(page, 'Durable')
                assert page.locator('a[href="/items/1"]').count() > 0
                assert page.locator('a[href="/pages/1"]').count() == 0
                assert_layout_and_controls(page, viewport, name + ':retrieval')
            page.goto(base + '/processing')
            require_text(page, 'source_analysis', 'source_acquisition', 'Unavailable')
            assert PRIVATE not in page.inner_text('main')
            attempt_path = page.locator('tr').filter(has_text='Durable advisory').locator('a[href^="/processing/attempts/"]').first.get_attribute('href')
            page.locator(f'a[href="{attempt_path}"]').first.click()
            require_text(page, 'Durable', 'fixture')
            assert PRIVATE not in page.inner_text('main')
            assert_layout_and_controls(page, viewport, name + ':attempt')

            # Restart HTTP and supervisor, then read all durable outcomes via a fresh browser session.
            ctx.close()
            stop_loopback_server(server, thread)
            server, thread, new_base = start_loopback_server(database, password)
            server.credentials = credentials
            ctx = browser.new_context(viewport=viewport, http_credentials={'username': 'owner', 'password': password})
            page = ctx.new_page()
            with patch('holocron.worker._read_public', side_effect=AssertionError('Completed source fetched after restart')), patch(
                    'holocron.worker.chatgpt_analysis', side_effect=AssertionError('Completed source analyzed after restart')):
                restarted = runtime.Supervisor(database, credentials)
                assert restarted.tick_analysis() == 'idle'
            page.goto(new_base + batch_path)
            require_text(page, '5 saved', '1 duplicate', '1 invalid')
            for item in (1, 2, 3, 5, 6):
                page.goto(new_base + f'/items/{item}')
                require_text(page, 'Deterministic source explanation.', PRIVATE)
            page.goto(new_base + '/items/4')
            require_text(page, 'Resolved', PRIVATE)
            page.goto(new_base + attempt_path)
            require_text(page, 'fixture')
            page.goto(new_base + '/library?q=Amber+compass')
            assert page.locator('a[href="/items/1"]').count() > 0
            assert_layout_and_controls(page, viewport, name + ':restart')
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
                print(f'PASS ingestion {name} ({viewport["width"]}x{viewport["height"]})', flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
