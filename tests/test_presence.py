"""Offline tests for installer choices, settings and reports. No live service calls."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presence import Presence, ENDPOINT, submit, NoRedirect, record_setup_choice


class PresenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.calls = []
        self.messages = []
        self.changed = threading.Event()

    def reporter(self, **kwargs):
        def notify(event):
            instance.accept(event)
            self.messages.append(event)
            self.changed.set()
        kwargs.setdefault("transport", self.report)
        instance = Presence(self.folder, notify, **kwargs)
        self.addCleanup(instance.finish)
        self.changed.clear()
        return instance

    def report(self, key, run, event):
        self.calls.append((key, run, event))
        return dict(ok=True, name="白熊 1234-567890", ipAvailable=True)

    def test_no_consent_no_connection(self):
        # Keep the production transport wired up and stop before any real network access.
        with patch("presence.build_opener") as factory:
            item = Presence(self.folder, self.fail)
            item.start()
            item.change(False)
            item.finish()
            self.assertIsNone(item.thread)
            self.assertFalse(item.file.exists())
            factory.assert_not_called()

    def test_install_choice_applies_on_normal_launch_only(self):
        with patch("presence.build_opener") as factory:
            record_setup_choice(self.folder, True)
            item = self.reporter()
            self.assertTrue(item.enabled)
            self.assertIsNone(item.thread)
            before = item.file.read_bytes()
            record_setup_choice(self.folder, True)
            self.assertEqual(item.file.read_bytes(), before)
            factory.assert_not_called()
        item.start()
        self.assertTrue(self.changed.wait(2))
        item.finish()
        self.assertEqual([c[2] for c in self.calls], ["online", "close"])
        record_setup_choice(self.folder, False)
        self.assertFalse(self.reporter().enabled)
        self.assertEqual(json.loads(item.file.read_text()), {"enabled": False})

    def test_decline_and_reinstall_stay_off(self):
        record_setup_choice(self.folder, False)
        record_setup_choice(self.folder, True)
        item = self.reporter()
        item.start()
        self.assertIsNone(item.thread)
        self.assertFalse(self.calls)
        item.change(True)
        self.assertTrue(self.changed.wait(2))
        item.change(False)
        item.finish()
        record_setup_choice(self.folder, True)
        self.assertFalse(self.reporter().enabled)
        self.assertEqual([c[2] for c in self.calls], ["online", "erase"])

    def test_fail_closed(self):
        item = self.reporter()
        item.start()
        for value in ("true", 1, None, []):
            item.change(value)
        self.assertFalse(item.file.exists())
        valid = dict(key="c"*64, enabled=True, endpoint=ENDPOINT, consent=1)
        for override in (dict(consent=0), dict(consent=True), dict(enabled=1),
                         dict(endpoint="https://example.invalid"), dict(key="c"*63)):
            item.file.write_text(json.dumps({**valid, **override}))
            self.reporter().start()
        item.file.write_text("{")
        self.reporter().start()
        item.file.write_text(json.dumps(valid))
        shot = self.reporter(snapshot=True)
        shot.start()
        shot.change(True)
        self.assertFalse(shot.enabled)
        self.assertFalse(self.calls)

    def test_restart_close_and_forget(self):
        item = self.reporter()
        item.change(True)
        item.start()
        self.assertTrue(self.changed.wait(2))
        item.finish()
        again = self.reporter()
        again.start()
        self.assertTrue(self.changed.wait(2))
        again.change(False)
        again.finish()
        self.assertFalse(again.enabled)
        self.assertEqual(json.loads(again.file.read_text()), {"enabled": False})
        self.assertIn("已移除", again.status)
        self.assertEqual([c[2] for c in self.calls], ["online", "close", "online", "erase"])
        self.assertEqual(self.calls[0][0], self.calls[2][0])
        self.assertNotEqual(self.calls[0][1], self.calls[2][1])
        self.assertNotIn(self.calls[0][0], repr(self.messages))
        again.change(True)
        again.finish()
        self.assertNotEqual(self.calls[0][0], self.calls[-1][0])

    def test_failure_retry_and_bad_response(self):
        success = threading.Event()
        def transport(*args):
            res = self.report(*args)
            if len(self.calls) == 1:
                raise OSError("private details")
            if len(self.calls) == 2:
                return dict(name="<html>private</html>")
            success.set()
            return res
        item = self.reporter(transport=transport, interval=.02)
        item.change(True)
        self.assertTrue(success.wait(2))
        item.finish()
        self.assertNotIn("private", repr(self.messages))
        self.assertEqual(sum("自动重试" in m[2] for m in self.messages), 2)
        self.assertEqual(self.calls[-1][2], "close")

    def test_disable_during_request(self):
        started, release = threading.Event(), threading.Event()
        def blocked(*args):
            res = self.report(*args)
            if args[-1] == "online":
                started.set()
                release.wait(2)
            else:
                raise TimeoutError()
            return res
        item = self.reporter(transport=blocked, interval=.01)
        item.change(True)
        self.assertTrue(started.wait(2))
        item.change(False)
        self.assertEqual(json.loads(item.file.read_text()), {"enabled": False})
        release.set()
        item.finish()
        self.assertIn("暂时无法移除", item.status)
        self.assertEqual([c[2] for c in self.calls], ["online", "erase"])
        self.assertFalse(any(m[1]=="active" for m in self.messages))

    def test_other_window_revokes(self):
        item = self.reporter(interval=.03)
        item.change(True)
        self.assertTrue(self.changed.wait(2))
        item.file.unlink()
        item.thread.join(2)
        self.assertFalse(item.enabled or item.thread.is_alive())
        self.assertEqual(sum(c[2] == "online" for c in self.calls), 1)

    def test_minimal_payload(self):
        with patch("presence.build_opener") as factory:
            res = factory.return_value.open.return_value.__enter__.return_value
            res.status = 200
            res.headers.get_content_type.return_value = "application/json"
            res.read.return_value = b'{"ok":true}'
            for event in ("online", "close", "erase"):
                with self.subTest(event=event):
                    submit("a"*64, "b"*32, event)
                    req = factory.return_value.open.call_args.args[0]
                    self.assertEqual(req.full_url, "https://whitebear-presence.poposjj.chatgpt.site/v1/presence")
                    self.assertEqual(req.get_method(), "POST")
                    self.assertEqual(json.loads(req.data), dict(key="a"*64, run="b"*32, event=event))
                    self.assertEqual({k.lower(): v for k, v in req.header_items()}, {
                        "content-type": "application/json",
                        "user-agent": "WhiteBear-Presence/1",
                        "cache-control": "no-store",
                    })
                    self.assertIsInstance(factory.call_args.args[0], NoRedirect)
                    self.assertIsNone(factory.call_args.args[0].redirect_request())
            self.assertEqual(factory.return_value.open.call_count, 3)
            res.headers.get_content_type.return_value = "text/html"
            with self.assertRaises(ValueError):
                submit("a"*64, "b"*32, "online")


if __name__ == "__main__":
    unittest.main(verbosity=2)
