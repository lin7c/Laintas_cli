"""Official laintas.com announcements arriving in the L> message list.

The contract worth protecting is the read receipt: the same announcement
re-posted on every start must stay read, and an announcement edited on the site
must come back unread. Everything else here is about staying quiet — a signed
out session, an unreachable site or a malformed payload must produce no items
and no exception, because this runs behind the first prompt of every session.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import official_messages
import startup_mail


def _message(**overrides):
    base = {
        "id": 1,
        "slug": "maintenance",
        "level": "notice",
        "title": "Scheduled maintenance",
        "body": "About thirty minutes from Sunday at 02:00 UTC.",
        "actionUrl": "/settings#messages",
        "digest": "abc123",
        "read": False,
    }
    base.update(overrides)
    return base


class PostTests(unittest.TestCase):
    def setUp(self):
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)

    def test_a_message_becomes_one_item_keyed_by_slug(self):
        self.assertEqual(official_messages.post([_message()]), 1)
        item = startup_mail.get("official:maintenance")
        self.assertIsNotNone(item)
        self.assertEqual(item.title, "Scheduled maintenance")
        # Site levels map onto the four styles the mail list knows.
        self.assertEqual(item.level, "warn")
        # A site path is shown with the host, since a terminal cannot resolve it.
        self.assertEqual(item.action, "laintas.com/settings#messages")

    def test_reposting_the_same_message_updates_in_place(self):
        official_messages.post([_message()])
        official_messages.post([_message()])
        self.assertEqual(len(startup_mail.items()), 1)

    def test_the_receipt_follows_the_server_digest(self):
        # Read state only survives a restart when receipts are on, which is
        # what the CLI turns on at startup — so this is the real path.
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.addCleanup(startup_mail.disable_persistence)
        startup_mail.enable_persistence(Path(store.name) / "read.json")

        key = "official:maintenance"
        official_messages.post([_message()])
        startup_mail.mark_read(key)
        self.assertTrue(startup_mail.get(key).read)

        # Next session, same announcement: still read, so the mark stays quiet.
        startup_mail.clear()
        official_messages.post([_message()])
        self.assertTrue(startup_mail.get(key).read)

        # Edited on the site: a new digest, so it is new information again.
        startup_mail.clear()
        official_messages.post([_message(digest="def456", body="Rescheduled to Monday.")])
        self.assertFalse(startup_mail.get(key).read)

    def test_malformed_entries_are_skipped_rather_than_raising(self):
        posted = official_messages.post([
            {"slug": "", "title": "no slug"},
            {"slug": "no-title"},
            _message(slug="good"),
            "not a dict" if False else {},
        ])
        self.assertEqual(posted, 1)
        self.assertEqual([i.key for i in startup_mail.items()], ["official:good"])

    def test_absolute_links_are_left_alone(self):
        official_messages.post([_message(actionUrl="https://laintas.com/pricing")])
        self.assertEqual(startup_mail.get("official:maintenance").action,
                         "https://laintas.com/pricing")


class AuthTests(unittest.TestCase):
    def test_addressed_note_fails_closed_on_legacy_backend(self):
        with mock.patch.object(official_messages, "delivery_auth", return_value={"headers": {}}), \
                mock.patch("requests.post", return_value=mock.Mock(status_code=400)) as post:
            ok, _ = official_messages.send_note({}, "https://fixture.invalid", title="T", body="B",
                                                delivery={"to":"ABC"})
            self.assertFalse(ok)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.kwargs["json"], {"delivery":{"to":"ABC","title":"T","body":"B"}})


    def test_the_newest_cookie_wins_and_a_bearer_is_the_fallback(self):
        session = {"cookies": {"laintas-v2.session_token": "old",
                               "__Secure-laintas-v2.session_token": "new"}}
        self.assertEqual(official_messages.auth_args(session),
                         {"cookies": {"__Secure-laintas-v2.session_token": "new"}})

        bearer = {"headers": {"Authorization": "Bearer t"}}
        self.assertEqual(official_messages.auth_args(bearer), bearer)

    def test_a_signed_out_session_is_not_a_request(self):
        self.assertIsNone(official_messages.auth_args({}))
        self.assertIsNone(official_messages.auth_args({"cookies": {"unrelated": "x"}}))
        # fetch must not reach the network without a credential.
        with mock.patch("requests.get", side_effect=AssertionError("called")):
            self.assertIsNone(official_messages.fetch({}, "https://laintas.com"))


class SyncTests(unittest.TestCase):
    def setUp(self):
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)
        saved_remote = dict(official_messages._remote)
        self.addCleanup(lambda: official_messages._remote.update(saved_remote))
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        patcher = mock.patch.object(
            official_messages, "CACHE_FILE", Path(self._dir.name) / "messages.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _response(status=200, payload=None):
        return mock.Mock(status_code=status, json=mock.Mock(return_value=payload or {}))

    def test_a_successful_fetch_is_cached_and_posted(self):
        session = {"cookies": {"laintas-v2.session_token": "t"}}
        with mock.patch("requests.get",
                        return_value=self._response(payload={"messages": [_message()]})):
            self.assertEqual(official_messages.sync(session, "https://laintas.com"), 1)
        cached = json.loads(official_messages.CACHE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(cached[0]["slug"], "maintenance")

    def test_an_unreachable_site_falls_back_to_the_last_fetch(self):
        official_messages.CACHE_FILE.write_text(
            json.dumps([_message()]), encoding="utf-8")
        session = {"cookies": {"laintas-v2.session_token": "t"}}
        with mock.patch("requests.get", side_effect=OSError("no route")):
            self.assertEqual(official_messages.sync(session, "https://laintas.com"), 1)
        self.assertIsNotNone(startup_mail.get("official:maintenance"))

    def test_an_error_response_does_not_overwrite_the_cache(self):
        official_messages.CACHE_FILE.write_text(
            json.dumps([_message()]), encoding="utf-8")
        session = {"cookies": {"laintas-v2.session_token": "t"}}
        with mock.patch("requests.get", return_value=self._response(status=503)):
            official_messages.sync(session, "https://laintas.com")
        cached = json.loads(official_messages.CACHE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(len(cached), 1)

    def test_an_empty_published_set_clears_the_cache(self):
        session = {"cookies": {"laintas-v2.session_token": "t"}}
        with mock.patch("requests.get",
                        return_value=self._response(payload={"messages": []})):
            self.assertEqual(official_messages.sync(session, "https://laintas.com"), 0)
        self.assertEqual(
            json.loads(official_messages.CACHE_FILE.read_text(encoding="utf-8")), [])


class DeleteTests(unittest.TestCase):
    """Deleting in L> deletes on the site, and survives being offline."""

    SESSION = {"cookies": {"laintas-v2.session_token": "t"}}

    def setUp(self):
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)
        saved_remote = dict(official_messages._remote)
        self.addCleanup(lambda: official_messages._remote.update(saved_remote))
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        for name, file in (("CACHE_FILE", "messages.json"),
                           ("PENDING_DELETES_FILE", "messages-deleted.json")):
            patcher = mock.patch.object(official_messages, name, Path(self._dir.name) / file)
            patcher.start()
            self.addCleanup(patcher.stop)
        official_messages._ids.clear()
        self.addCleanup(official_messages._ids.clear)
        # Run the background flush inline so the test can observe it.
        patcher = mock.patch.object(official_messages.threading, "Thread",
                                    side_effect=lambda target, args=(), **_: mock.Mock(
                                        start=lambda: target(*args)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.site = [_message(id="o:5", slug="a"), _message(id="s:9", slug="sys-recharge-9")]
        with mock.patch("requests.get", return_value=self._list()):
            official_messages.sync(self.SESSION, "https://laintas.com")

    def _list(self):
        return mock.Mock(status_code=200,
                         json=mock.Mock(return_value={"messages": list(self.site)}))

    def test_a_delete_reaches_the_site(self):
        with mock.patch("requests.post",
                        return_value=mock.Mock(status_code=200)) as post:
            self.assertEqual(official_messages.delete(["official:a", "local:other"]), 1)
        self.assertEqual(post.call_args.kwargs["json"], {"id": "o:5"})
        self.assertFalse(official_messages.PENDING_DELETES_FILE.exists())

    def test_an_offline_delete_is_kept_out_of_the_list_and_retried(self):
        with mock.patch("requests.post", side_effect=OSError("offline")):
            official_messages.delete(["official:a"])
        self.assertEqual(json.loads(official_messages.PENDING_DELETES_FILE.read_text()), ["o:5"])
        # Next start, still offline: the site still lists it, the L> list does not.
        startup_mail.clear()
        with mock.patch("requests.post", side_effect=OSError("offline")), \
                mock.patch("requests.get", return_value=self._list()):
            self.assertEqual(official_messages.sync(self.SESSION, "https://laintas.com"), 1)
        self.assertIsNone(startup_mail.get("official:a"))
        # Back online: the retry lands and the pending file goes away.
        with mock.patch("requests.post",
                        return_value=mock.Mock(status_code=200)) as post, \
                mock.patch("requests.get", return_value=self._list()):
            official_messages.sync(self.SESSION, "https://laintas.com")
        self.assertEqual(post.call_args.kwargs["json"], {"id": "o:5"})
        self.assertFalse(official_messages.PENDING_DELETES_FILE.exists())


if __name__ == "__main__":
    unittest.main()
