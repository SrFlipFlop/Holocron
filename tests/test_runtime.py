"""Durable background runtime settings, rendering, and supervision."""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from holocron import app, runtime
from holocron.worker import fetch_public_source


class FetchPublicSourceAllowedHostsTest(unittest.TestCase):
    def test_per_call_allowed_hosts_overrides_env_without_mutating_globals(self):
        pages = {
            "https://publisher.example/robots.txt": "User-agent: *\nAllow: /\n",
            "https://publisher.example/article": (
                "<html><head><title>Approved Article</title></head>"
                "<body><p>" + ("Source passage text. " * 10) + "</p></body></html>"
            ),
        }

        def fake_read(url, max_bytes, *, html_only=True):
            return pages[url]

        with patch.dict(os.environ, {"HOLOCRON_ALLOWED_HOSTS": "other.example"}, clear=False):
            with patch("holocron.worker._read_public", side_effect=fake_read):
                source = fetch_public_source(
                    "https://publisher.example/article",
                    allowed_hosts={"publisher.example"},
                )
            self.assertEqual(source["title"], "Approved Article")
            self.assertEqual(os.environ.get("HOLOCRON_ALLOWED_HOSTS"), "other.example")

            with self.assertRaises(ValueError):
                fetch_public_source(
                    "https://other.example/article",
                    allowed_hosts={"publisher.example"},
                )


class RuntimeSettingsSchemaTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        app.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_existing_database_defaults_disabled_and_initialize_is_idempotent(self):
        with app.connect(self.database) as connection:
            runtime.initialize(connection)
            runtime.initialize(connection)
            current = runtime.settings(connection)

        self.assertFalse(current["analysis_enabled"])
        self.assertFalse(current["discovery_enabled"])
        self.assertEqual(current["model"], "gpt-6.2-sol")
        self.assertEqual(current["allowed_hosts"], "")
        self.assertIsNone(current["last_analysis_error"])
        self.assertIsNone(current["last_discovery_error"])

        # Survives reopening connection on the same database.
        with app.connect(self.database) as reopened:
            runtime.initialize(reopened)
            again = runtime.settings(reopened)
        self.assertEqual(again["model"], "gpt-6.2-sol")
        self.assertFalse(again["analysis_enabled"])
        self.assertFalse(again["discovery_enabled"])


class RuntimeSaveValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        app.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_enabling_analysis_requires_credentials_plan_consent_and_host_approval(self):
        with app.connect(self.database) as connection:
            # Missing credentials file
            with self.assertRaisesRegex(ValueError, "credential"):
                runtime.save(
                    connection,
                    {
                        "analysis_enabled": "yes",
                        "plan_consent": "yes",
                        "model": "gpt-6.2-sol",
                        "allowed_hosts": "",
                    },
                    self.credentials,
                )

            # Create unreadable credential file to prove save() never opens it.
            self.credentials.write_text("SECRET_SHOULD_NEVER_BE_READ")
            os.chmod(self.credentials, 0o000)
            try:
                # Missing plan_consent
                with self.assertRaisesRegex(ValueError, "consent"):
                    runtime.save(
                        connection,
                        {
                            "analysis_enabled": "yes",
                            "model": "gpt-6.2-sol",
                            "allowed_hosts": "",
                        },
                        self.credentials,
                    )

                # Changing allowed_hosts to nonempty without hosts_consent
                with self.assertRaisesRegex(ValueError, "host"):
                    runtime.save(
                        connection,
                        {
                            "analysis_enabled": "yes",
                            "plan_consent": "yes",
                            "model": "gpt-6.2-sol",
                            "allowed_hosts": "Publisher.Example, docs.example.org",
                        },
                        self.credentials,
                    )

                # Valid explicit opt-in with both consents
                saved = runtime.save(
                    connection,
                    {
                        "analysis_enabled": "yes",
                        "discovery_enabled": "yes",
                        "plan_consent": "yes",
                        "hosts_consent": "yes",
                        "model": "gpt-6.2-sol",
                        "allowed_hosts": "Publisher.Example, docs.example.org, publisher.example",
                    },
                    self.credentials,
                )
            finally:
                os.chmod(self.credentials, 0o600)

        self.assertTrue(saved["analysis_enabled"])
        self.assertTrue(saved["discovery_enabled"])
        self.assertEqual(saved["model"], "gpt-6.2-sol")
        self.assertEqual(saved["allowed_hosts"], "publisher.example,docs.example.org")
        self.assertIsNotNone(saved["plan_consented_at"])
        self.assertIsNotNone(saved["hosts_approved_at"])

        # Survives restart (new connection)
        with app.connect(self.database) as reopened:
            loaded = runtime.settings(reopened)
        self.assertTrue(loaded["analysis_enabled"])
        self.assertEqual(loaded["allowed_hosts"], "publisher.example,docs.example.org")

    def test_pause_preserves_consent_record_and_reenable_requires_checkbox_again(self):
        self.credentials.write_text("{}")
        with app.connect(self.database) as connection:
            enabled = runtime.save(
                connection,
                {
                    "analysis_enabled": "yes",
                    "plan_consent": "yes",
                    "model": "gpt-6.2-sol",
                    "allowed_hosts": "",
                },
                self.credentials,
            )
            consented_at = enabled["plan_consented_at"]
            self.assertIsNotNone(consented_at)

            # Pause analysis
            paused = runtime.save(
                connection,
                {"model": "gpt-6.2-sol", "allowed_hosts": ""},
                self.credentials,
            )
            self.assertFalse(paused["analysis_enabled"])
            self.assertEqual(paused["plan_consented_at"], consented_at)

            # Re-enabling requires explicit plan_consent=yes again
            with self.assertRaisesRegex(ValueError, "consent"):
                runtime.save(
                    connection,
                    {
                        "analysis_enabled": "yes",
                        "model": "gpt-6.2-sol",
                        "allowed_hosts": "",
                    },
                    self.credentials,
                )

    def test_rejects_invalid_model_hosts_and_arbitrary_credential_fields(self):
        self.credentials.write_text("{}")
        with app.connect(self.database) as connection:
            for bad_model in ("", "   ", "gpt 6.2", "../etc/passwd", "a" * 101, "<script>"):
                with self.subTest(model=bad_model):
                    with self.assertRaises(ValueError):
                        runtime.save(
                            connection,
                            {"model": bad_model, "allowed_hosts": ""},
                            self.credentials,
                        )

            for bad_host in (
                "localhost",
                "sub.localhost",
                "printer.local",
                "127.0.0.1",
                "10.0.0.1",
                "8.8.8.8",
                "::1",
                "https://example.com",
                "example.com/path",
                "example.com:443",
                "*.example.com",
                "intranet",
                "bad..example.com",
            ):
                with self.subTest(host=bad_host):
                    with self.assertRaises(ValueError):
                        runtime.save(
                            connection,
                            {
                                "model": "gpt-6.2-sol",
                                "allowed_hosts": bad_host,
                                "hosts_consent": "yes",
                            },
                            self.credentials,
                        )

            with self.assertRaises(ValueError):
                runtime.save(
                    connection,
                    {
                        "model": "gpt-6.2-sol",
                        "allowed_hosts": "",
                        "credentials": "/etc/passwd",
                    },
                    self.credentials,
                )


class RuntimeRenderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        app.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_render_shows_presence_only_form_fields_and_escapes_status(self):
        with app.connect(self.database) as connection:
            body = runtime.render(connection, self.credentials)

        self.assertIn('action="/settings"', body)
        self.assertIn('method="post"', body)
        self.assertIn("not configured", body.lower())
        for name in (
            'name="model"',
            'name="allowed_hosts"',
            'name="analysis_enabled"',
            'name="discovery_enabled"',
            'name="plan_consent"',
            'name="hosts_consent"',
        ):
            self.assertIn(name, body)
        self.assertIn("private notes", body.lower())
        self.assertIn("retention", body.lower())

        # Create unreadable credential file with fake secret and email to verify never read/exposed.
        self.credentials.write_text('{"access_token":"secret-tok-123","email":"owner@private.test"}')
        os.chmod(self.credentials, 0o000)
        try:
            with app.connect(self.database) as connection:
                runtime.save(
                    connection,
                    {
                        "analysis_enabled": "yes",
                        "discovery_enabled": "yes",
                        "plan_consent": "yes",
                        "hosts_consent": "yes",
                        "model": "gpt-6.2-sol",
                        "allowed_hosts": "publisher.example",
                    },
                    self.credentials,
                )
                connection.execute(
                    "UPDATE runtime_settings SET last_analysis_error = ? WHERE id = 1",
                    ("<script>alert(1)</script>",),
                )
                body_connected = runtime.render(connection, self.credentials)
        finally:
            os.chmod(self.credentials, 0o600)

        self.assertIn("connected", body_connected.lower())
        self.assertNotIn("secret-tok-123", body_connected)
        self.assertNotIn("owner@private.test", body_connected)
        self.assertNotIn("<script>alert(1)</script>", body_connected)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body_connected)
        self.assertIn("publisher.example", body_connected)
        self.assertIn("gpt-6.2-sol", body_connected)


class SupervisorRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "holocron.sqlite3"
        self.credentials = Path(self.temp.name) / "chatgpt-auth.json"
        app.initialize(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def _enable_runtime(self, *, analysis=True, discovery=False, allowed_hosts=""):
        self.credentials.write_text("{}")
        fields = {
            "model": "gpt-6.2-sol",
            "allowed_hosts": allowed_hosts,
        }
        if analysis:
            fields["analysis_enabled"] = "yes"
            fields["plan_consent"] = "yes"
        if discovery:
            fields["discovery_enabled"] = "yes"
        if allowed_hosts:
            fields["hosts_consent"] = "yes"
        with app.connect(self.database) as connection:
            runtime.save(connection, fields, self.credentials)

    def test_disabled_by_default_never_invokes_analysis_or_discovery(self):
        app.capture(self.database, "https://publisher.example/article", "private note")
        analysis_calls = []
        discovery_calls = []

        def spy_analyzer(database, *, model, credentials, allowed_hosts):
            analysis_calls.append((database, model, credentials, allowed_hosts))
            return "proposed"

        def spy_poller(database):
            discovery_calls.append(database)
            return "polled"

        supervisor = runtime.Supervisor(
            self.database,
            self.credentials,
            interval=0.02,
            discovery_interval=0.02,
            analyzer=spy_analyzer,
            pollers=[spy_poller],
        )
        with patch(
            "holocron.worker._read_public",
            return_value="<html><head><title>Paused</title></head><body><p>" + ("Saved public text. " * 6) + "</p></body></html>",
        ):
            self.assertEqual(supervisor.tick_analysis(), "disabled")
            self.assertEqual(supervisor.tick_discovery(), "disabled")
            supervisor.start()
            try:
                threading.Event().wait(0.08)
            finally:
                supervisor.stop()
        self.assertEqual(analysis_calls, [])
        self.assertEqual(discovery_calls, [])

    def test_stopped_supervisor_admits_no_analysis_even_when_enabled(self):
        self._enable_runtime()
        admitted = []

        def analyzer(database, **options):
            admitted.append(database)
            return "proposed"

        supervisor = runtime.Supervisor(self.database, self.credentials, analyzer=analyzer)
        supervisor.stop()
        self.assertEqual(supervisor.tick_analysis(), "stopped")
        self.assertEqual(admitted, [])

    def test_discovery_disable_during_poll_prevents_next_poller(self):
        self._enable_runtime(analysis=False, discovery=True)
        admitted = []

        def first_poller(database):
            admitted.append("first")
            with app.connect(database) as connection:
                runtime.save(connection, {}, self.credentials)
            return "polled"

        def second_poller(database):
            admitted.append("second")
            return "polled"

        supervisor = runtime.Supervisor(
            self.database, self.credentials, pollers=[first_poller, second_poller])
        self.assertEqual(supervisor.tick_discovery(), "polled")
        self.assertEqual(admitted, ["first"])

    def test_stop_during_manual_discovery_prevents_later_pollers_and_ticks(self):
        self._enable_runtime(analysis=False, discovery=True)
        admitted = []

        def first_poller(database):
            admitted.append("first")
            supervisor.stop()
            return "polled"

        def second_poller(database):
            admitted.append("second")
            return "polled"

        supervisor = runtime.Supervisor(
            self.database, self.credentials, pollers=[first_poller, second_poller])
        self.assertEqual(supervisor.tick_discovery(), "polled")
        supervisor.tick_discovery()
        self.assertEqual(admitted, ["first"])

    def test_enabled_queued_public_source_reaches_proposal_through_real_worker(self):
        app.capture(self.database, "https://publisher.example/advisory", "private strategy note")
        self._enable_runtime(analysis=True, discovery=False, allowed_hosts="publisher.example")

        pages = {
            "https://publisher.example/robots.txt": "User-agent: *\nAllow: /\n",
            "https://publisher.example/advisory": (
                "<html><head><title>Advisory 42</title></head>"
                "<body><p>" + ("Affected versions are 1.0 through 1.4. " * 4) + "</p></body></html>"
            ),
        }
        seen_payloads = []

        def fake_chatgpt(payload, credentials, model):
            seen_payloads.append((payload, credentials, model))
            return {
                "brief_summary": "Versions 1.0 through 1.4 are affected.",
                "detailed_summary": "Advisory 42 reports versions 1.0 through 1.4 are affected.",
                "takeaways": [{"text": "Upgrade past 1.4", "kind": "application"}],
                "claims": [{"text": "Versions 1.0 through 1.4 are affected.", "passage_id": 1}],
                "topic": "Security advisories",
                "page_change": "Record Advisory 42 affecting versions 1.0 through 1.4.",
            }

        supervisor = runtime.Supervisor(self.database, self.credentials)
        with patch.dict(os.environ, {"HOLOCRON_ALLOWED_HOSTS": ""}, clear=False), patch(
            "holocron.worker._read_public", side_effect=lambda url, max_bytes, *, html_only=True: pages[url]
        ), patch("holocron.worker.chatgpt_analysis", side_effect=fake_chatgpt):
            outcome = supervisor.tick_analysis()
            second = supervisor.tick_analysis()

        self.assertEqual(outcome, "proposed")
        self.assertEqual(second, "idle")
        self.assertEqual(len(seen_payloads), 1)
        payload, creds, model = seen_payloads[0]
        self.assertEqual(creds, self.credentials)
        self.assertEqual(model, "gpt-6.2-sol")
        self.assertNotIn("private strategy note", str(payload))
        with app.connect(self.database) as connection:
            proposals = connection.execute("SELECT status FROM proposals").fetchall()
            current = runtime.settings(connection)
        self.assertEqual(proposals, [("pending",)])
        self.assertEqual(current["last_analysis_status"], "idle")
        self.assertIsNone(current["last_analysis_error"])

    def test_discovery_runs_independently_while_analysis_blocks_and_stop_is_clean(self):
        self._enable_runtime(analysis=True, discovery=True)
        analysis_entered = threading.Event()
        release_analysis = threading.Event()
        discovery_ran = threading.Event()
        analysis_count = 0
        discovery_count = 0

        def blocking_analyzer(database, *, model, credentials, allowed_hosts):
            nonlocal analysis_count
            analysis_count += 1
            analysis_entered.set()
            release_analysis.wait(timeout=5)
            return "idle"

        def fast_poller(database):
            nonlocal discovery_count
            discovery_count += 1
            discovery_ran.set()
            return "polled"

        supervisor = runtime.Supervisor(
            self.database,
            self.credentials,
            interval=0.02,
            discovery_interval=0.02,
            analyzer=blocking_analyzer,
            pollers=[fast_poller],
        )
        supervisor.start()
        try:
            self.assertTrue(analysis_entered.wait(timeout=2), "analysis did not start")
            self.assertTrue(discovery_ran.wait(timeout=2), "discovery was blocked by analysis")
            # Active analysis blocks a second concurrent claim.
            self.assertEqual(supervisor.tick_analysis(), "busy")
            # Request stop while active call is in flight; release active call to finish cleanly.
            stopper = threading.Thread(target=supervisor.stop)
            stopper.start()
            release_analysis.set()
            stopper.join(timeout=3)
            self.assertFalse(stopper.is_alive(), "supervisor.stop() did not finish cleanly")
        finally:
            release_analysis.set()
            supervisor.stop()

        self.assertEqual(analysis_count, 1)
        self.assertGreaterEqual(discovery_count, 1)
        self.assertFalse(supervisor.running)

    def test_tick_failures_survive_in_loops_and_redact_sensitive_tokens(self):
        self._enable_runtime(analysis=True, discovery=True)
        analysis_recovered = threading.Event()
        discovery_recovered = threading.Event()
        analysis_attempts = 0
        discovery_attempts = 0

        def flaky_analyzer(database, *, model, credentials, allowed_hosts):
            nonlocal analysis_attempts
            analysis_attempts += 1
            if analysis_attempts == 1:
                raise RuntimeError("Upstream failure Bearer eyJhbGciOiJIUzI1NiJ9.secret.sig")
            analysis_recovered.set()
            return "idle"

        def flaky_poller(database):
            nonlocal discovery_attempts
            discovery_attempts += 1
            if discovery_attempts == 1:
                raise RuntimeError("Feed timeout on upstream")
            discovery_recovered.set()
            return "polled"

        supervisor = runtime.Supervisor(
            self.database,
            self.credentials,
            interval=0.02,
            discovery_interval=0.02,
            analyzer=flaky_analyzer,
            pollers=[flaky_poller],
        )
        self.assertEqual(supervisor.tick_analysis(), "error")
        self.assertEqual(supervisor.tick_discovery(), "error")
        with app.connect(self.database) as connection:
            failed = runtime.settings(connection)
        self.assertEqual(failed["last_analysis_status"], "error")
        self.assertIsNotNone(failed["last_analysis_error"])
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", failed["last_analysis_error"])
        self.assertEqual(failed["last_discovery_status"], "error")
        self.assertIn("Feed timeout", failed["last_discovery_error"])

        # Background loops continue and recover after a failure.
        supervisor.start()
        try:
            self.assertTrue(analysis_recovered.wait(timeout=2), "analysis loop did not survive")
            self.assertTrue(discovery_recovered.wait(timeout=2), "discovery loop did not survive")
        finally:
            supervisor.stop()

        with app.connect(self.database) as connection:
            recovered = runtime.settings(connection)
        self.assertEqual(recovered["last_analysis_status"], "idle")
        self.assertIsNone(recovered["last_analysis_error"])
        self.assertEqual(recovered["last_discovery_status"], "polled")
        self.assertIsNone(recovered["last_discovery_error"])

    def test_provider_pause_does_not_block_default_discovery_pollers(self):
        self._enable_runtime(analysis=True, discovery=True)
        with app.connect(self.database) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO provider_pause (id, reason, retry_at) VALUES (1, ?, NULL)",
                ("Provider reported usage_limit_reached; owner retry required.",),
            )
        supervisor = runtime.Supervisor(self.database, self.credentials)
        # Provider pause keeps analysis idle without retrying or clearing the pause.
        self.assertEqual(supervisor.tick_analysis(), "idle")
        # Default official pollers (feed/arxiv/kev/hn) run independently and return idle when no sources are due.
        self.assertEqual(supervisor.tick_discovery(), "idle")
        with app.connect(self.database) as connection:
            pause = connection.execute("SELECT reason FROM provider_pause WHERE id = 1").fetchone()
            body = runtime.render(connection, self.credentials, supervisor=supervisor)
        self.assertIsNotNone(pause)
        self.assertIn("usage_limit_reached", body)
        self.assertIn("Stopped", body)


if __name__ == "__main__":
    unittest.main()
