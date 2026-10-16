import datetime
from email.message import EmailMessage
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import MagicMock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class InboxTests(unittest.TestCase):
    def setUp(self):
        app._INBOX_CACHE.clear()
        self.settings = {
            "host": "imap.example.com", "port": 993, "security": "SSL",
            "username": "inbox@example.com", "password": "test-password",
        }
        self.mailbox = MagicMock()
        self.mailbox.select.return_value = ("OK", [b"2000"])
        self.state = {}
        self.saved_settings = {}
        self.patches = [
            patch.object(app.imaplib, "IMAP4_SSL", return_value=self.mailbox),
            patch.object(app.st, "session_state", self.state),
            patch.object(app, "load_ordering_imap_settings", return_value=self.settings),
            patch.object(app, "_ordering_rep_addresses", return_value=("rep@example.com",)),
            patch.object(app, "_ordering_rep_keywords", return_value=()),
            patch.object(app, "get_setting", side_effect=lambda pg, key: self.saved_settings.get(key, "")),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def message(self, uid, sender="rep@example.com"):
        msg = EmailMessage()
        msg["From"] = sender
        msg["Subject"] = f"Message {uid}"
        msg["Message-ID"] = f"<{uid}@example.com>"
        msg["Reply-To"] = "reply@example.com"
        msg.set_content("Hello from the inbox")
        return (f"1 (UID {uid} BODY[] {{100}}".encode(), msg.as_bytes())

    def test_recent_search_and_newest_25_batched(self):
        ids = b" ".join(str(uid).encode() for uid in range(1, 51))
        self.mailbox.uid.side_effect = [
            ("OK", [ids]),
            ("OK", [self.message(uid) for uid in range(50, 25, -1)]),
        ]
        messages = app.fetch_ordering_rep_emails(self.settings, ["rep@example.com"])
        cutoff = datetime.date.today() - datetime.timedelta(days=30)
        months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        query = self.mailbox.uid.call_args_list[0].args[2]
        self.assertIn(f"SINCE {cutoff.day:02d}-{months[cutoff.month - 1]}-{cutoff.year}", query)
        self.assertNotIn("(", query)
        self.assertEqual(len(messages), 25)
        self.assertEqual(messages[0]["imap_uid"], "50")
        self.assertEqual(messages[0]["reply_to"], "reply@example.com")
        self.assertIn("Hello", messages[0]["body"])
        self.assertEqual(self.mailbox.uid.call_count, 2)
        self.assertIn("BODY.PEEK", self.mailbox.uid.call_args_list[1].args[2])
        self.mailbox.select.assert_called_once_with("INBOX", readonly=True)

    def test_all_history_opt_in(self):
        self.mailbox.uid.return_value = ("OK", [b""])
        app.fetch_ordering_rep_emails(self.settings, ["rep@example.com"], history_days=0)
        self.assertNotIn("SINCE", self.mailbox.uid.call_args.args[2])

    def test_large_address_list_bounds_headers_and_matches_keywords(self):
        addresses = [f"member{i}@example.com" for i in range(31)] + ["brand"]
        self.mailbox.uid.side_effect = [
            ("OK", [b" ".join(str(i).encode() for i in range(1, 1001))]),
            ("OK", [(b"1 (UID 999)", b"From: updates@brand.com\r\n")]),
            ("OK", []), ("OK", []), ("OK", []),
            ("OK", [self.message(999, "updates@brand.com")]),
        ]
        messages = app.fetch_ordering_rep_emails(self.settings, addresses)
        calls = self.mailbox.uid.call_args_list
        self.assertIn("SINCE", calls[0].args[2])
        header_uids = [uid for call in calls[1:5] for uid in call.args[1].split(",")]
        self.assertEqual(len(header_uids), 400)
        self.assertEqual(header_uids[0], "601")
        self.assertEqual(messages[0]["imap_uid"], "999")

    def test_search_failure_is_not_an_empty_success(self):
        self.mailbox.uid.return_value = ("NO", [b"Search refused"])
        with self.assertRaisesRegex(RuntimeError, "search"):
            app.fetch_ordering_rep_emails(self.settings, ["rep@example.com"])
        self.mailbox.logout.assert_called_once()

    def test_fetch_failure_is_explicit(self):
        self.mailbox.uid.side_effect = [("OK", [b"1"]), ("NO", [])]
        with self.assertRaisesRegex(RuntimeError, "load messages"):
            app.fetch_ordering_rep_emails(self.settings, ["rep@example.com"])

    def test_background_refresh_is_nonblocking_and_keeps_cached_messages(self):
        release = threading.Event()
        started = threading.Event()
        old = [{"uid": "old"}]

        def slow_fetch(*args, **kwargs):
            started.set()
            release.wait(5)
            return [{"uid": "new"}]

        with patch.object(app, "fetch_ordering_rep_emails", return_value=old):
            self.assertEqual(app.get_rep_inbox(None), (old, ""))
        self.state["inbox_nonce"] = 1
        with patch.object(app, "fetch_ordering_rep_emails", side_effect=slow_fetch) as fetch:
            begin = time.monotonic()
            self.assertEqual(app.get_rep_inbox(None, wait=False), (old, ""))
            self.assertLess(time.monotonic() - begin, 0.2)
            self.assertTrue(started.wait(1))
            self.assertEqual(app.get_rep_inbox(None, wait=False), (old, ""))
            thread = next(iter(app._INBOX_CACHE.values()))["thread"]
            try:
                self.assertEqual(fetch.call_count, 1)
                self.assertEqual(len(app._INBOX_CACHE), 1)
            finally:
                release.set()
                thread.join(2)
        self.assertEqual(app.get_rep_inbox(None, wait=False), ([{"uid": "new"}], ""))

    def test_failed_refresh_retains_messages_and_reports_error(self):
        key = ("test",)
        old = [{"uid": "old"}]
        app._INBOX_CACHE[key] = {"result": (old, "")}
        with patch.object(app, "fetch_ordering_rep_emails", side_effect=RuntimeError("Server unavailable")):
            app._inbox_refresh(key, self.settings, ("rep@example.com",), 30)
        self.assertEqual(app._INBOX_CACHE[key]["result"], (old, "Server unavailable"))

    def test_fresh_cache_does_not_scan_and_expiry_refreshes(self):
        with patch.object(app, "fetch_ordering_rep_emails", return_value=[]) as fetch:
            app.get_rep_inbox(None)
            app.get_rep_inbox(None)
            self.assertEqual(fetch.call_count, 1)
            next(iter(app._INBOX_CACHE.values()))["ts"] -= 61
            app.get_rep_inbox(None)
            self.assertEqual(fetch.call_count, 2)

    def test_history_and_credentials_isolate_cache(self):
        with patch.object(app, "fetch_ordering_rep_emails", return_value=[]) as fetch:
            app.get_rep_inbox(None)
            self.saved_settings[app.INBOX_HISTORY_DAYS_KEY] = "90"
            app.get_rep_inbox(None)
            self.settings["password"] = "changed-password"
            app.get_rep_inbox(None)
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(len(app._INBOX_CACHE), 3)
            self.assertEqual(fetch.call_args.kwargs["history_days"], 90)

    def test_member_directory_reused_until_refresh(self):
        with patch.object(app, "fetch_members", return_value=[{"email": "member@example.com"}]) as fetch:
            app._inbox_members(None)
            app._member_inbox_addresses(None)
            self.assertEqual(fetch.call_count, 1)
            self.state["inbox_nonce"] = 1
            app._inbox_members(None)
            self.assertEqual(fetch.call_count, 2)

    def test_saved_history_defaults_and_supported_options(self):
        self.assertEqual(app.load_inbox_history_days(None), 30)
        for raw, expected in (("90", 90), ("365", 365), ("0", 0), ("invalid", 30), ("-1", 30)):
            self.saved_settings[app.INBOX_HISTORY_DAYS_KEY] = raw
            self.assertEqual(app.load_inbox_history_days(None), expected)

    def test_new_ids_notify_even_if_unread_count_does_not_increase(self):
        self.assertEqual(app._inbox_new_messages("reps", [{"uid": "old"}]), set())
        self.assertEqual(app._inbox_new_messages("reps", [{"uid": "new"}]), {"new"})
        self.assertEqual(app._inbox_new_messages("reps", [{"uid": "new"}]), set())
        self.assertEqual(app._inbox_new_messages("reps", [{"uid": "old"}]), set())
        self.assertEqual(app._inbox_new_messages("changed-history", [{"uid": "older"}]), set())

    def test_server_poller_refreshes_without_browser_reruns(self):
        stop = MagicMock()
        stop.wait.side_effect = [False, True]
        job = (("test",), self.settings, ("rep@example.com",), 30)
        state = {
            "stop": stop, "lock": threading.Lock(),
            "jobs": [job], "expires": time.monotonic() + 600,
        }
        with patch.object(app, "_inbox_start_refresh") as refresh:
            app._inbox_poll_loop(state)
            refresh.assert_called_once_with(*job)

    def test_server_poller_expires_after_disconnection(self):
        stop = MagicMock()
        stop.wait.return_value = False
        state = {
            "stop": stop, "lock": threading.Lock(), "jobs": [],
            "expires": time.monotonic() - 1,
        }
        with patch.object(app, "_inbox_start_refresh") as refresh:
            app._inbox_poll_loop(state)
            refresh.assert_not_called()

    def test_server_poller_stops_on_signout(self):
        stop = threading.Event()
        self.state["_inbox_poller"] = {"stop": stop}
        app._stop_inbox_poller()
        self.assertTrue(stop.is_set())
        self.assertNotIn("_inbox_poller", self.state)

    def test_poller_errors_are_recorded_for_display(self):
        stop = MagicMock()
        stop.wait.return_value = False
        state = {
            "stop": stop, "lock": threading.Lock(),
            "jobs": [(("test",), self.settings, ("rep@example.com",), 30)],
            "expires": time.monotonic() + 600, "error": "",
        }
        with patch.object(app, "_inbox_start_refresh", side_effect=RuntimeError("Cannot start refresh")):
            app._inbox_poll_loop(state)
        self.assertEqual(state["error"], "Cannot start refresh")

    def test_smtp_timeout_and_reply_headers(self):
        for security, factory_name in (("SSL", "SMTP_SSL"), ("STARTTLS", "SMTP")):
            with self.subTest(security=security), patch.object(app.smtplib, factory_name) as factory:
                app.send_email(
                    "smtp.example.com", 465, "sender@example.com", "password",
                    "recipient@example.com", "Re: Test", "A reply", security=security,
                    in_reply_to="<original@example.com>",
                )
                factory.assert_called_once_with("smtp.example.com", 465, timeout=20)
                server = factory.return_value.__enter__.return_value
                msg = server.send_message.call_args.args[0]
                self.assertEqual(msg["In-Reply-To"], "<original@example.com>")
                self.assertEqual(msg["To"], "recipient@example.com")
                if security == "STARTTLS":
                    server.starttls.assert_called_once()


def inbox_ui_harness():
    from unittest.mock import patch
    import app

    message = {
        "uid": "ui-test", "imap_uid": "1", "from_email": "rep@example.com",
        "subject": "Inbox UI test", "body": "Test body",
    }
    with (
        patch.object(app, "get_rep_inbox", return_value=([message], "")),
        patch.object(app, "load_inbox_read_ids", return_value=set()),
        patch.object(app, "_inbox_members", return_value=[]),
        patch.object(app, "load_ordering_companies", return_value=[]),
        patch.object(app, "load_ordering_smtp_settings", return_value={}),
        patch.object(app, "load_smtp_settings", return_value={}),
        patch.object(app, "load_ordering_imap_settings", return_value={}),
    ):
        app.page_inbox(None)


def inbox_watcher_ui_harness():
    from unittest.mock import patch
    import app
    import streamlit as st

    scenario = st.selectbox("Scenario", ["baseline", "new", "read", "history", "error", "unauthorized"])
    st.text_input("Unrelated draft", key="unrelated_draft")
    user = {"username": "test", "role": "staff", "pages": [] if scenario == "unauthorized" else ["Inbox"]}
    st.session_state[app.AUTH_SESSION_KEY] = user
    messages = [{"uid": "new" if scenario in ("new", "read", "error") else "old"}]
    history = 90 if scenario == "history" else 30
    settings = {"username": "inbox@example.com", "host": "imap.example.com"}
    with (
        patch.object(app, "load_app_users", return_value=[user]),
        patch.object(app, "get_setting", return_value=""),
        patch.object(app, "load_inbox_read_ids", return_value={"new"} if scenario == "read" else set()),
        patch.object(app, "_inbox_request", side_effect=lambda pg, source: (
            (source, history), settings, ("rep@example.com",), history, ""
        )),
        patch.object(app, "get_rep_inbox", return_value=(
            messages, "Server unavailable" if scenario == "error" else ""
        )) as fetch,
        patch.object(app, "_ensure_inbox_poller"),
        patch.object(app, "_render_inbox_desktop_alerts"),
    ):
        with st.sidebar:
            app._render_inbox_watcher(None)
        st.session_state["fetch_calls"] = fetch.call_count


class InboxUITests(unittest.TestCase):
    def test_refresh_preserves_reply_draft_and_history_is_not_on_inbox(self):
        from streamlit.testing.v1 import AppTest

        page = AppTest.from_function(inbox_ui_harness).run()
        self.assertFalse(page.exception)
        self.assertFalse(page.selectbox)
        reply = page.text_area[0]
        reply_key = reply.key
        reply.set_value("Unsent test draft").run()
        page.button(key="inbox_refresh").click().run()
        self.assertFalse(page.exception)
        self.assertEqual(page.text_area(key=reply_key).value, "Unsent test draft")

    def test_global_watcher_new_ids_permissions_and_errors(self):
        from streamlit.testing.v1 import AppTest

        page = AppTest.from_function(inbox_watcher_ui_harness).run()
        self.assertFalse(page.exception)
        self.assertFalse(page.get("toast"))
        self.assertEqual(page.session_state["fetch_calls"], 2)
        page.text_input(key="unrelated_draft").set_value("Keep my work").run()
        page.selectbox[0].select("new").run()
        self.assertFalse(page.exception)
        self.assertEqual(len(page.get("toast")), 1)
        self.assertEqual(page.text_input(key="unrelated_draft").value, "Keep my work")
        page.selectbox[0].select("read").run()
        self.assertFalse(page.get("toast"))
        page.selectbox[0].select("history").run()
        self.assertFalse(page.get("toast"))
        page.selectbox[0].select("error").run()
        self.assertTrue(page.warning)
        self.assertFalse(page.get("toast"))
        page.selectbox[0].select("unauthorized").run()
        self.assertFalse(page.exception)
        self.assertEqual(page.session_state["fetch_calls"], 0)


if __name__ == "__main__":
    unittest.main()
