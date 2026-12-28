#!/usr/bin/env python3
"""Controlled-clock browser + normal supervisor acceptance; no live network calls."""
from __future__ import annotations

import io
import json
import tempfile
import threading
from contextlib import ExitStack
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from verify_browser import VIEWPORTS, assert_layout_and_controls, start_loopback_server, stop_loopback_server
from verify_ingestion_browser import PRIVATE, require_text
from holocron import runtime


class Clock(datetime):
    instant = datetime.fromisoformat('2026-12-12T12:00:00+00:00')

    @classmethod
    def set(cls, value):
        cls.instant = datetime.fromisoformat(value)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


class Response(io.BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.headers = Message()


def run_flow(browser, name, viewport):
    with tempfile.TemporaryDirectory(prefix='holocron-browser-schedule-') as tmp, ExitStack() as stack:
        Clock.set('2026-12-12T12:00:00+00:00')
        for module in ('worker', 'runtime', 'scheduling', 'activity', 'app'):
            stack.enter_context(patch(f'holocron.{module}.datetime', Clock))
        database, credentials = Path(tmp) / 'acceptance.sqlite3', Path(tmp) / 'dummy-auth.json'
        password = 'isolated-browser-scheduling-password'
        fixture_credentials = {'client_id': 'fixture', 'scopes': ['chatgpt.tokens.use.direct'],
                               'expires_at': 4102444800, 'access_token': 'fixture-access-token'}

        def repair_credentials():
            credentials.write_text(json.dumps(fixture_credentials))
            credentials.chmod(0o600)

        repair_credentials()
        mode = ['measured']
        requests = []
        entered, release = threading.Event(), threading.Event()
        analysis = {'brief_summary': 'Scheduled source explanation.',
                    'detailed_summary': 'Retained scheduling evidence is readable after restart.',
                    'takeaways': [{'kind': 'application', 'text': 'Inspect the retained evidence.'}],
                    'claims': [{'text': 'Retained scheduling evidence.', 'passage_id': 1}],
                    'topic': 'Scheduling sources', 'page_change': 'Retain scheduling evidence.'}

        def transport(request, **_kwargs):
            assert request.full_url == 'https://api.openai.com/v1/responses', request.full_url
            assert PRIVATE not in request.data.decode(), 'Private note reached provider transport'
            requests.append(mode[0])
            if mode[0] == 'blocking':
                entered.set()
                if not release.wait(40):
                    raise AssertionError('Provider fixture release timed out')
            if mode[0] == 'limited':
                headers = Message()
                headers['Retry-After'] = '3600'
                raise HTTPError(request.full_url, 429, 'fixture limit', headers,
                                io.BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'))
            response = {'status': 'completed'}
            if mode[0] != 'estimated':
                response['usage'] = {'input_tokens': 11, 'output_tokens': 7, 'total_tokens': 18}
            events = ({'type': 'response.output_text.delta', 'delta': json.dumps(analysis)},
                      {'type': 'response.completed', 'response': response})
            return Response(b''.join(('data: ' + json.dumps(event) + '\n\n').encode() for event in events))

        def source(url, *_args, **_kwargs):
            if url.endswith('/robots.txt'):
                return 'User-agent: *\nAllow: /\n'
            assert url.startswith('https://example.com/schedule-'), url
            return '<title>Scheduling article</title><p>' + 'Retained scheduling evidence. ' * 6 + '</p>'

        stack.enter_context(patch('holocron.worker._read_public', side_effect=source))
        stack.enter_context(patch('holocron.worker.urllib.request.urlopen', side_effect=transport))
        stack.enter_context(patch('holocron.chatgpt_auth.urlopen', side_effect=AssertionError('No live OAuth allowed')))
        server, thread, base = start_loopback_server(database, password)
        server.credentials = credentials
        supervisor = runtime.Supervisor(database, credentials)
        ctx = browser.new_context(viewport=viewport, http_credentials={'username': 'owner', 'password': password})
        page = ctx.new_page()
        page.set_default_timeout(10000)
        tick_thread = None

        def layout(label):
            assert_layout_and_controls(page, viewport, name + ':' + label)

        def configure(enabled=True, **policy):
            page.goto(base + '/settings')
            if model := policy.pop("model", None):
                catalog = {"models": [{"slug": model, "visibility": "list"}]}
                with patch("holocron.chatgpt_auth.urlopen", return_value=io.BytesIO(json.dumps(catalog).encode())):
                    page.get_by_role("button", name="Refresh models").click()
                page.locator("#rt-model").select_option(model)
                page.get_by_role("button", name="Save model").click()
            if hosts := policy.pop("allowed_hosts", None):
                page.fill('[name="allowed_hosts"]', hosts)
                page.check('main [name="hosts_consent"]')
                page.get_by_role("button", name="Save approved hosts").click()
            if policy:
                for field, value in policy.items():
                    page.locator(f'main [name="{field}"]').fill(value)
                page.get_by_role("button", name="Save schedule").click()
            if enabled and page.locator('main [name="plan_consent"]').count():
                page.check('main [name="plan_consent"]')
                page.locator('[data-form="analysis"] button').click()
            elif not enabled:
                page.get_by_role("button", name="Pause background analysis").click()
            layout('settings')

        def capture(*numbers):
            page.goto(base + '/inbox')
            panel = page.locator('details.capture-panel').first
            if panel.get_attribute('open') is None:
                panel.locator('summary').click()
            form = page.locator('details.capture-panel form[action="/capture"]')
            form.locator('[name="url"]').fill('\n'.join(f'https://example.com/schedule-{n}' for n in numbers))
            form.locator('[name="note"]').fill(PRIVATE)
            form.locator('button').click()
            if len(numbers) > 1:
                page.get_by_role("button", name="Save batch").click()

        def control(item, action):
            page.goto(base + '/processing')
            page.locator(f'form[action="/jobs/{item}/{action}"] button').click()

        def attempt(item, *expected):
            page.goto(base + '/processing')
            card = page.locator('article.pu-job').filter(has=page.locator(f'a[href="/items/{item}"]'))
            path = card.locator('a[href^="/processing/attempts/"]').get_attribute('href')
            card.locator('a[href^="/processing/attempts/"]').click()
            require_text(page, *expected)
            assert PRIVATE not in page.inner_text('main')
            layout('attempt')
            return path

        def restart():
            nonlocal server, thread, base, supervisor, ctx, page
            ctx.close()
            supervisor.stop()
            stop_loopback_server(server, thread)
            server, thread, base = start_loopback_server(database, password)
            server.credentials = credentials
            supervisor = runtime.Supervisor(database, credentials)
            ctx = browser.new_context(viewport=viewport, http_credentials={'username': 'owner', 'password': password})
            page = ctx.new_page()
            page.set_default_timeout(10000)

        try:
            configure(model='fixture-schedule', allowed_hosts='example.com', timezone='Europe/Madrid',
                      hours_start='22:00', hours_end='06:00', workload_cap='1')
            capture(1, 2)
            for item in (1, 2):
                assert supervisor.tick_analysis() == 'idle'
                page.goto(base + f'/items/{item}')
                require_text(page, 'Retained readable content', 'Scheduled wait', 'Europe/Madrid', '22:00')
                assert 'Scheduled source explanation.' not in page.inner_text('main')
            assert requests == [], 'Outside-hours acquisition invoked inference'
            page.goto(base + '/processing')
            require_text(page, '0 analysis admissions', 'source_acquisition', 'No inference')
            layout('scheduled-wait')
            anon = browser.new_context(viewport=viewport)
            assert anon.request.post(base + '/jobs/2/process-now').status == 401
            anon.close()
            assert ctx.request.post(base + '/jobs/2/process-now', headers={'Origin': 'https://untrusted.example'}).status == 403
            control(2, 'process-now')
            assert supervisor.tick_analysis() == 'proposed'
            measured_path = attempt(2, 'Provider-reported', 'Measured input (tokens)', '11',
                                    'Measured output (tokens)', '7', 'Measured total (tokens)', '18', 'fixture-schedule')
            for label, expected in (('Measured input (tokens)', '11'), ('Measured output (tokens)', '7'), ('Measured total (tokens)', '18')):
                assert page.get_by_text(label, exact=True).locator('xpath=following-sibling::dd[1]').inner_text() == expected
            page.goto(base + '/items/1')
            assert 'Scheduled source explanation.' not in page.inner_text('main')
            control(1, 'process-now')
            assert supervisor.tick_analysis() == 'idle'
            page.goto(base + '/processing')
            require_text(page, 'Workload cap reached', '1 analysis admissions')
            configure(timezone='Pacific/Auckland')
            restart()
            Clock.set('2026-12-13T11:59:00+00:00')
            assert supervisor.tick_analysis() == 'idle'
            page.goto(base + '/processing')
            require_text(page, 'Workload cap reached', 'Pacific/Auckland')
            layout('cap-after-restart')
            Clock.set('2026-12-13T12:00:00+00:00')
            mode[0] = 'estimated'
            assert supervisor.tick_analysis() == 'proposed'
            estimated_path = attempt(1, 'Local estimate', 'Measured provider usage', 'Unavailable')
            # Pause stops admission while an already active provider call can finish.
            configure(timezone='UTC', hours_start='00:00', hours_end='00:00', workload_cap='')
            capture(3, 4)
            mode[0] = 'blocking'
            results = []
            tick_thread = threading.Thread(target=lambda: results.append(supervisor.tick_analysis()))
            tick_thread.start()
            assert entered.wait(20), 'Background supervisor did not reach provider transport'
            configure(enabled=False)
            control(4, 'process-now')
            assert runtime.Supervisor(database, credentials).tick_analysis() == 'disabled'
            page.goto(base + '/processing')
            require_text(page, 'Running; an active call may finish', 'Background analysis paused')
            layout('paused-active-call')
            before = len(requests)
            release.set()
            tick_thread.join(20)
            assert not tick_thread.is_alive() and results == ['proposed'], results
            assert supervisor.tick_analysis() == 'disabled'
            assert len(requests) == before
            # A selected job cannot bypass a provider reset, even after early retry/restart.
            configure()
            mode[0] = 'limited'
            assert supervisor.tick_analysis() == 'error'
            failed_path = attempt(4, 'Unavailable (unknown)', 'Retry', '429')
            control(4, 'process-now')
            control(4, 'retry')
            restart()
            Clock.set('2026-12-13T12:59:00+00:00')
            before = len(requests)
            assert supervisor.tick_analysis() == 'idle'
            assert len(requests) == before
            page.goto(base + '/items/4')
            require_text(page, 'observed reset', '13:00')
            layout('provider-reset')
            Clock.set('2026-12-13T13:00:00+00:00')
            mode[0] = 'measured'
            assert supervisor.tick_analysis() == 'proposed'
            # Actual local credential rejection happens before any model request or cap usage.
            Clock.set('2026-12-14T14:00:00+00:00')
            configure(workload_cap='1')
            capture(5)
            credentials.write_text('{}')
            before = len(requests)
            assert supervisor.tick_analysis() == 'error'
            assert len(requests) == before
            auth_path = attempt(5, 'authenticate', 'No model inference performed', 'No inference')
            page.goto(base + '/processing')
            require_text(page, '0 analysis admissions')
            layout('cap-released-before-auth-retry')
            control(5, 'process-now')
            Clock.set('2026-12-15T14:00:00+00:00')
            restart()
            assert supervisor.tick_analysis() == 'idle'
            page.goto(base + '/items/5')
            require_text(page, 'authentication', 'owner action required')
            page.goto(base + '/processing')
            require_text(page, '0 analysis admissions')
            layout('auth-owner-action')
            repair_credentials()
            control(5, 'retry')
            assert supervisor.tick_analysis() == 'proposed'
            page.goto(base + '/processing')
            require_text(page, '1 analysis admissions', 'Provider-reported', 'Local estimate', 'Unavailable')
            assert PRIVATE not in page.inner_text('main')
            layout('honest-usage')
            restart()
            assert supervisor.tick_analysis() == 'idle'
            for path, label in ((measured_path, 'Provider-reported'), (estimated_path, 'Local estimate'),
                                (failed_path, 'Unavailable (unknown)'), (auth_path, 'No model inference performed')):
                page.goto(base + path)
                require_text(page, label)
            for item in range(1, 6):
                page.goto(base + f'/items/{item}')
                require_text(page, 'Scheduled source explanation.', PRIVATE)
            page.goto(base + '/library?q=Scheduled+source+explanation')
            assert page.locator('a[href="/items/5"]').count() > 0
            assert page.locator('a[href="/pages/1"]').count() == 0
            layout('restart-readback')
        finally:
            release.set()
            if tick_thread is not None:
                tick_thread.join(20)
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
                print(f'PASS scheduling {name} ({viewport["width"]}x{viewport["height"]})', flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
