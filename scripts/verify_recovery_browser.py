#!/usr/bin/env python3
"""Deterministic #24 guided manual recovery browser verification (desktop + mobile).

Uses isolated SQLite, source transport/provider fixtures, and dummy credentials.
Does not contact live external sources or model providers or publish knowledge.
Run with the same Playwright installation as scripts/verify_browser.py.
"""
from __future__ import annotations

import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch
import urllib.error

from verify_browser import (
    VIEWPORTS,
    assert_layout_and_controls,
    start_loopback_server,
    stop_loopback_server,
)
from verify_ingestion_browser import PRIVATE, await_text, require_text
from holocron import runtime, worker

POST_COMMENT = 'https://x.com/alice/status/2401'
POST_URL_ONLY = 'https://x.com/bob/status/2402'
ROBOTS_BLOCKED = 'https://robots.example/disallowed-article'
COMMENT_ARTICLE = 'https://publisher.example/comment-article'
DIRECT_ARTICLE = 'https://publisher.example/direct-only-article'


def run_flow(browser, name, viewport):
    with tempfile.TemporaryDirectory(prefix='holocron-browser-recovery-') as tmp:
        database = Path(tmp) / 'recovery.sqlite3'
        credentials = Path(tmp) / 'dummy-auth.json'
        credentials.write_text('{}')
        password = 'isolated-recovery-browser-password'
        payloads = []

        def source_transport(url, *_args, **_kwargs):
            if url == 'https://robots.example/robots.txt':
                return 'User-agent: *\nDisallow: /\n'
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            if url == POST_COMMENT:
                return (
                    '<title>Alice thread</title><meta name="author" content="Alice Researcher"/>'
                    '<article><p>Alice commentary: the actual paper link is in the comments.</p>'
                    '<a href="https://publisher.example/alt-1">Alt 1</a>'
                    '<a href="https://publisher.example/alt-2">Alt 2</a></article>'
                )
            if url == POST_URL_ONLY:
                raise urllib.error.HTTPError(url, 401, 'Unauthorized', {}, None)
            if url == DIRECT_ARTICLE:
                return (
                    '<title>Direct Only Article</title>'
                    '<p>Direct article content acquired normally after URL-only guided recovery confirmation.</p>'
                )
            raise AssertionError(f'Unexpected external fetch: {url}')

        def fixture_provider(payload, **_kwargs):
            assert PRIVATE not in repr(payload), 'Private note leaked to provider'
            assert 'Alice commentary' not in repr(payload), 'Social commentary leaked into article payload'
            payloads.append(payload)
            return {
                'brief_summary': 'Guided recovery fixture summary.',
                'detailed_summary': 'Detailed deterministic summary for guided recovery verification.',
                'takeaways': [{'kind': 'claim', 'text': 'Guided recovery retains provenance.'}],
                'claims': [{'text': 'Guided recovery retains provenance.', 'passage_id': 1}],
                'topic': 'Guided Recovery',
            }

        def analyze(db, *, allowed_hosts, **_kwargs):
            return worker.process_next(
                db,
                fetcher=partial(worker.fetch_public_source, allowed_hosts=allowed_hosts),
                analyzer=fixture_provider,
                model='fixture',
                provider='fixture',
                billing_mode='fixture',
                app_managed=True,
            )

        server, thread, base = start_loopback_server(database, password)
        server.credentials = credentials
        supervisor = runtime.Supervisor(database, credentials, interval=0.15, analyzer=analyze)

        def new_session():
            context = browser.new_context(
                viewport=viewport,
                http_credentials={'username': 'owner', 'password': password},
            )
            context.route(
                '**/*',
                lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort(),
            )
            tab = context.new_page()
            tab.set_default_timeout(10000)
            return context, tab

        ctx, page = new_session()

        def layout(label):
            assert_layout_and_controls(page, viewport, f'{name}:recovery-{label}')

        def capture_one(url):
            page.goto(base + '/inbox')
            panel = page.locator('details.capture-panel').first
            if panel.get_attribute('open') is None:
                panel.locator('summary').click()
            form = page.locator('form[action="/capture"]')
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
            supervisor = runtime.Supervisor(database, credentials, interval=0.15, analyzer=analyze)
            ctx, page = new_session()

        try:
            with patch('holocron.worker._read_public', side_effect=source_transport):
                paths = {
                    url: capture_one(url)
                    for url in (POST_COMMENT, POST_URL_ONLY, ROBOTS_BLOCKED)
                }
                page.goto(base + '/settings')
                page.fill('[name="model"]', 'fixture')
                page.fill('[name="allowed_hosts"]', 'x.com,robots.example,publisher.example')
                page.check('[name="hosts_consent"]')
                page.get_by_role('button', name='Save runtime settings').click()

                supervisor.start()
                await_text(page, base + paths[POST_COMMENT], 'Choose underlying source')
                await_text(page, base + paths[POST_URL_ONLY], 'Blocked')
                await_text(page, base + paths[ROBOTS_BLOCKED], 'Publisher robots.txt')
                supervisor.stop()

                # 1. Interrupted recovery: autosave, truthful save error, tab navigation, full restart, restore.
                page.goto(base + paths[POST_COMMENT] + '/recover')
                layout('guide-initial')
                page.fill('[name="target_url"]', COMMENT_ARTICLE)
                page.fill('[name="title"]', 'Comment Linked Article')
                page.fill('[name="attribution"]', 'Dr. Ada')
                page.select_option('[name="coverage"]', 'excerpt')
                page.fill(
                    '[name="source_text"]',
                    'Excerpt copied from the comment-linked article for guided recovery verification.',
                )
                page.fill('[name="note"]', PRIVATE)
                page.locator('#draft-status[data-draft-state="saved"]').wait_for(timeout=5000)
                require_text(page, 'Draft saved locally')
                layout('guide-saved')

                # Simulate a draft-save network failure -> must show truthful error, never claim saved.
                def fail_draft(route):
                    route.fulfill(
                        status=500,
                        content_type='application/json',
                        body='{"saved": false, "error": "Simulated save outage"}',
                    )

                ctx.route('**/recover/draft', fail_draft)
                page.fill('[name="title"]', 'Unsaved edit during outage')
                page.locator('#draft-status[data-draft-state="error"]').wait_for(timeout=5000)
                require_text(page, 'Draft not saved', 'Simulated save outage')
                ctx.unroute('**/recover/draft', fail_draft)

                # Navigate away and restart server -> previously saved durable draft restores cleanly without queuing.
                page.goto(base + '/inbox')
                require_text(page, 'Continue recovery draft')
                restart()
                page.goto(base + paths[POST_COMMENT] + '/recover')
                assert page.input_value('[name="target_url"]') == COMMENT_ARTICLE
                assert page.input_value('[name="title"]') == 'Comment Linked Article'
                assert page.input_value('[name="attribution"]') == 'Dr. Ada'
                assert page.input_value('[name="coverage"]') == 'excerpt'
                assert page.input_value('[name="note"]') == PRIVATE
                assert not payloads, 'Draft autosave/restore must not trigger analysis'
                layout('guide-restored')

                # Review and confirm combined URL + text recovery once.
                page.get_by_role('button', name='Review recovery →').click()
                page.wait_for_url('**/recover/review')
                require_text(
                    page,
                    COMMENT_ARTICLE,
                    'Alice Researcher',
                    'Comment Linked Article',
                    'Owner-supplied (Dr. Ada)',
                    PRIVATE,
                    'Nothing has been retained or queued yet.',
                )
                assert not payloads, 'Review screen must not trigger analysis'
                layout('review-combined')
                page.get_by_role('button', name='Confirm and queue recovery').click()
                page.wait_for_url('**/items/*')
                comment_target_path = page.url.removeprefix(base)
                assert comment_target_path != paths[POST_COMMENT]
                require_text(page, 'Comment Linked Article', 'Alice Researcher', PRIVATE)
                layout('confirmed-combined')

                # 2. Direct URL-only recovery shows truthful pending-acquisition review.
                page.goto(base + paths[POST_URL_ONLY] + '/recover')
                require_text(page, 'Authentication or access denied')
                page.fill('[name="target_url"]', DIRECT_ARTICLE)
                page.get_by_role('button', name='Review recovery →').click()
                page.wait_for_url('**/recover/review')
                require_text(page, 'Content acquisition is still pending', 'NOT fetched this URL yet')
                layout('review-url-only')
                page.get_by_role('button', name='Confirm and queue recovery').click()
                page.wait_for_url('**/items/*')
                direct_target_path = page.url.removeprefix(base)

                # 3. Robots-blocked item: save draft, then discard without deleting original capture; then same-source text.
                page.goto(base + paths[ROBOTS_BLOCKED] + '/recover')
                require_text(page, 'Publisher robots.txt', 'Robots disallow')
                page.fill('[name="source_text"]', 'Temporary draft text that will be discarded cleanly.')
                page.locator('#draft-status[data-draft-state="saved"]').wait_for(timeout=5000)
                page.get_by_role('button', name='Discard draft').click()
                page.wait_for_url('**' + paths[ROBOTS_BLOCKED])
                require_text(page, PRIVATE)
                page.goto(base + paths[ROBOTS_BLOCKED] + '/recover')
                assert page.input_value('[name="source_text"]') == ''
                page.fill(
                    '[name="source_text"]',
                    'Same-source text retained for the robots-disallowed article without inventing a linked item.',
                )
                page.select_option('[name="coverage"]', 'full')
                page.get_by_role('button', name='Review recovery →').click()
                page.wait_for_url('**/recover/review')
                require_text(page, 'Same source item')
                layout('review-same-source')
                page.get_by_role('button', name='Confirm and queue recovery').click()
                page.wait_for_url('**' + paths[ROBOTS_BLOCKED])
                require_text(page, 'Coverage: full')

                # Enable analysis and verify confirmed items process cleanly.
                page.goto(base + '/settings')
                page.check('[name="analysis_enabled"]')
                page.check('[name="plan_consent"]')
                page.get_by_role('button', name='Save runtime settings').click()
                supervisor.start()
                for target_path in (comment_target_path, direct_target_path, paths[ROBOTS_BLOCKED]):
                    await_text(page, base + target_path, 'Guided recovery fixture summary.')
                    layout('analyzed')
                supervisor.stop()
                assert len(payloads) == 3, f'Expected 3 analyses, got {len(payloads)}'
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
                print(f'PASS recovery {name} ({viewport["width"]}x{viewport["height"]})', flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
