import json
import os
import sqlite3
import tempfile
import threading
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import member_file
import onboardarr

STAMP = {"format": "discord-to-plex"}


def plain_list_reader(path):
    """How a tool that knows only the member list reads the file: every entry with a key and a value."""
    parsed = json.loads(Path(path).read_text())
    return {str(k).strip().lower(): str(v).strip() for k, v in parsed.items() if str(k).strip() and str(v).strip()}


def put(path, members, extra=None, mode=None):
    """A file as it lies on disk, written without the module under test."""
    payload = dict(members)
    if extra is not None:
        payload[""] = extra
    Path(path).write_text(json.dumps(payload))
    if mode is not None:
        os.chmod(path, mode)


def set_members(path, members, emails=None):
    def change(current, extra):
        current.clear()
        current.update(members)
        for plex, found in (emails or {}).items():
            member_file.add_emails(extra, plex, found)
    return member_file.update(path, change)


class MemberFile(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "plex_invite_targets.json"

    def files(self):
        return sorted(name for name in os.listdir(self.folder) if not name.endswith(".lock"))

    def test_a_missing_file_is_an_empty_one(self):
        self.assertEqual(member_file.read(self.file), ({}, {}))

    def test_a_plain_member_list_is_read_as_discord_to_plex(self):
        put(self.file, {"DiscordOne": "PlexOne", "discordtwo": " PlexTwo "})
        self.assertEqual(member_file.read(self.file), ({"discordone": "PlexOne", "discordtwo": "PlexTwo"}, {}))

    def test_what_is_not_a_json_object_is_refused(self):
        for text in ("[1, 2]", "not json"):
            self.file.write_text(text)
            with self.assertRaises(ValueError):
                member_file.read(self.file)

    def test_a_new_file_is_stamped_and_a_plain_reader_sees_only_the_list(self):
        self.assertTrue(set_members(self.file, {"DiscordOne": "PlexOne", "discordtwo": "PlexTwo"},
                                    {"PlexOne": ["one@example.com", "second@example.com"]}))
        self.assertEqual(plain_list_reader(self.file), {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        members, extra = member_file.read(self.file)
        self.assertEqual(members, {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        self.assertEqual(extra, {**STAMP, "emails": {"PlexOne": ["one@example.com", "second@example.com"]}})
        self.assertTrue(member_file.confirmed(extra))

    def test_what_the_extra_entry_holds_besides_is_kept(self):
        put(self.file, {"discordone": "PlexOne"}, {**STAMP, "something else": [1, 2]})
        set_members(self.file, {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        self.assertEqual(member_file.read(self.file)[1], {**STAMP, "something else": [1, 2]})

    def test_a_file_that_does_not_say_how_it_is_kept_is_not_changed(self):
        put(self.file, {"discordone": "PlexOne"})
        before = self.file.read_text()
        with self.assertRaises(member_file.NotConfirmed):
            set_members(self.file, {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        with self.assertRaises(member_file.NotConfirmed):
            member_file.update(self.file, lambda members, extra: member_file.add_emails(extra, "PlexOne", ["one@example.com"]))
        self.assertEqual(self.file.read_text(), before)

    def test_which_way_round_a_list_looks(self):
        known = ["PlexOne", "PlexTwo", "Somebody"]
        self.assertEqual(member_file.looks_like({"discordone": "PlexOne", "discordtwo": "unknown"}, known), "discord-to-plex")
        self.assertEqual(member_file.looks_like({"plexone": "DiscordOne", "plextwo": "DiscordTwo"}, known), "plex-to-discord")
        self.assertIsNone(member_file.looks_like({"plexone": "PlexTwo"}, known))            # names on both sides
        self.assertIsNone(member_file.looks_like({"plexone": "DiscordOne", "discordtwo": "PlexTwo"}, known))   # mixed
        self.assertIsNone(member_file.looks_like({"plexone": "DiscordOne"}, []))            # nothing known
        self.assertIsNone(member_file.looks_like({}, known))

    def test_confirming_stamps_the_file_and_turns_one_kept_the_other_way_round(self):
        put(self.file, {"discordone": "PlexOne"})
        self.assertEqual(member_file.confirm(self.file, "discord-to-plex"), 1)
        self.assertEqual(member_file.read(self.file), ({"discordone": "PlexOne"}, STAMP))

        put(self.file, {"PlexOne": "DiscordOne", "plextwo": "DiscordTwo"}, {"emails": {"PlexOne": ["one@example.com"]}})
        self.assertEqual(member_file.confirm(self.file, "plex-to-discord"), 2)
        self.assertEqual(member_file.read(self.file), ({"discordone": "plexone", "discordtwo": "plextwo"},
                                                       {**STAMP, "emails": {"PlexOne": ["one@example.com"]}}))
        member_file.confirm(self.file, "plex-to-discord")                                   # a second time turns nothing
        self.assertEqual(member_file.read(self.file)[0], {"discordone": "plexone", "discordtwo": "plextwo"})
        with self.assertRaises(ValueError):
            member_file.confirm(self.file, "some other way")

    def test_nothing_is_written_when_nothing_changed(self):
        set_members(self.file, {"discordone": "PlexOne"}, {"PlexOne": ["one@example.com"]})
        before = os.stat(self.file).st_mtime_ns
        self.assertFalse(set_members(self.file, {"DiscordOne": "PlexOne"}, {"plexone": ["ONE@example.com"]}))
        self.assertEqual(os.stat(self.file).st_mtime_ns, before)
        self.assertEqual(self.files(), ["plex_invite_targets.json"])

    def test_a_new_file_is_for_owner_and_group_and_an_existing_one_keeps_its_permissions(self):
        set_members(self.file, {"discordone": "PlexOne"})
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o640)
        for mode in (0o600, 0o644):
            os.chmod(self.file, mode)
            set_members(self.file, {"discordone": "PlexOne", f"discord{mode}": "PlexTwo"})
            self.assertEqual(os.stat(self.file).st_mode & 0o777, mode)

    def test_a_file_with_emails_is_never_readable_by_others(self):
        put(self.file, {"discordone": "PlexOne"}, STAMP, mode=0o644)
        set_members(self.file, {"discordone": "PlexOne"}, {"PlexOne": ["one@example.com"]})
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o640)
        os.chmod(self.file, 0o600)
        set_members(self.file, {"discordone": "PlexOne"}, {"PlexOne": ["two@example.com"]})
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)

    def test_a_file_with_emails_loses_access_for_others_even_when_nothing_else_changes(self):
        set_members(self.file, {"discordone": "PlexOne"}, {"PlexOne": ["one@example.com"]})
        os.chmod(self.file, 0o644)
        before = os.stat(self.file).st_mtime_ns
        self.assertFalse(set_members(self.file, {"discordone": "PlexOne"}))
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o640)
        self.assertEqual(os.stat(self.file).st_mtime_ns, before)

    def test_a_write_that_fails_leaves_the_file_and_no_leftovers(self):
        set_members(self.file, {"discordone": "PlexOne"})
        with patch.object(member_file.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                set_members(self.file, {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        self.assertEqual(self.files(), ["plex_invite_targets.json"])
        self.assertEqual(member_file.read(self.file)[0], {"discordone": "PlexOne"})

    def test_a_link_waiting_under_a_guessable_name_is_not_written_through(self):
        target = self.folder / "elsewhere.txt"
        target.write_text("untouched")
        os.symlink(target, self.folder / "plex_invite_targets.json.writing")
        set_members(self.file, {"discordone": "PlexOne"})
        self.assertEqual(target.read_text(), "untouched")

    def test_update_is_one_step_so_writers_at_the_same_time_lose_nothing(self):
        set_members(self.file, {"discordone": "PlexOne"}, {"PlexOne": ["one@example.com"]})

        def join(number):
            def add(members, extra):
                members[f"discord{number}"] = f"Plex{number}"
                member_file.add_emails(extra, f"Plex{number}", [f"member{number}@example.com"])
            member_file.update(self.file, add)

        threads = [threading.Thread(target=join, args=(number,)) for number in range(25)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        members, extra = member_file.read(self.file)
        self.assertEqual(len(members), 26)
        self.assertEqual(len(extra["emails"]), 26)
        self.assertEqual(sorted(os.listdir(self.folder)), [".plex_invite_targets.json.lock", "plex_invite_targets.json"])

    def test_emails_are_cleaned_and_never_doubled(self):
        extra = {}
        self.assertTrue(member_file.add_emails(extra, "PlexOne", [" One@Example.com ", "one@example.com", "not an email", None]))
        self.assertTrue(member_file.add_emails(extra, "plexone", ["second@example.com"]))
        self.assertFalse(member_file.add_emails(extra, "PLEXONE", ["ONE@example.com"]))
        self.assertFalse(member_file.add_emails(extra, "PlexTwo", ["nothing usable"]))
        self.assertEqual(extra, {"emails": {"PlexOne": ["one@example.com", "second@example.com"]}})
        self.assertEqual(member_file.emails_of(extra, "plexONE"), ["one@example.com", "second@example.com"])
        self.assertEqual(member_file.emails_of(extra, "PlexTwo"), [])


class BotAndTheMemberFile(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "plex_invite_targets.json"
        self.env = self.folder / "music.env"
        self.database = self.folder / "database.db"
        connection = sqlite3.connect(self.database)
        connection.executescript(
            'CREATE TABLE "user" (id INTEGER PRIMARY KEY, username TEXT, email TEXT);'
            'CREATE TABLE invitation (id INTEGER PRIMARY KEY, code TEXT);'
            'CREATE TABLE invitation_user (invite_id INTEGER, user_id INTEGER);'
            "INSERT INTO \"user\" VALUES (1, 'PlexOne', 'one@example.com'), (2, 'PlexNew', 'new@example.com'), (3, 'NoMail', NULL);"
            "INSERT INTO invitation VALUES (7, 'CODE77');"
            'INSERT INTO invitation_user VALUES (7, 2);'
        )
        connection.commit()
        connection.close()
        settings = patch.dict(os.environ, {"WIZARR_DB_FILE": str(self.database)})
        settings.start()
        self.addCleanup(settings.stop)
        os.environ.pop("WIZARR_SERVER_ID", None)
        os.environ.pop("SEERR_API_KEY", None)

    def sync(self):
        return onboardarr.sync_mapping(self.env, self.file, "", "")

    def test_a_sync_keeps_every_entry_the_way_it_is_read(self):
        put(self.file, {"discordone": "PlexOne", "discordtwo": "PlexTwo"}, STAMP)
        for _ in range(2):
            self.sync()
        self.assertEqual(plain_list_reader(self.file), {"discordone": "PlexOne", "discordtwo": "PlexTwo"})
        self.assertIn('DISCORD_TO_PLEX_MAPPING_JSON={"discordone":"PlexOne","discordtwo":"PlexTwo"}', self.env.read_text())

    def test_a_file_from_before_is_stamped_when_the_known_plex_usernames_are_its_values(self):
        put(self.file, {"discordone": "PlexOne", "discordtwo": "Unknown"})
        self.assertEqual(self.sync(), {"discordone": "PlexOne", "discordtwo": "Unknown"})
        self.assertTrue(member_file.confirmed(member_file.read(self.file)[1]))

    def test_a_file_kept_the_other_way_round_is_left_alone_until_it_is_confirmed(self):
        put(self.file, {"PlexOne": "discordone", "PlexNew": "newdiscord"})
        before = self.file.read_text()
        self.assertEqual(self.sync(), {})
        self.assertFalse(self.env.exists())
        with patch.object(onboardarr, "seerr_emails", return_value={}):
            self.assertEqual(onboardarr.fill_missing_member_emails(self.file, self.database), [])
        with self.assertRaises(member_file.NotConfirmed):
            onboardarr.add_member(self.file, "ThirdDiscord", "PlexThree")
        self.assertEqual(self.file.read_text(), before)

        member_file.confirm(self.file, "plex-to-discord")
        self.assertEqual(self.sync(), {"discordone": "plexone", "newdiscord": "plexnew"})
        with patch.object(onboardarr, "seerr_emails", return_value={}):
            self.assertEqual(sorted(onboardarr.fill_missing_member_emails(self.file, self.database)), ["plexnew", "plexone"])

    def test_a_file_whose_names_cannot_be_told_apart_is_left_alone(self):
        put(self.file, {"somebody": "SomeoneElse"})
        before = self.file.read_text()
        self.assertFalse(onboardarr.settle_member_file(self.file, self.database))
        self.assertEqual(self.sync(), {})
        self.assertFalse(self.env.exists())
        self.assertEqual(self.file.read_text(), before)
        with patch.dict(os.environ, {"WIZARR_DB_FILE": str(self.folder / "missing.db")}):
            put(self.file, {"discordone": "PlexOne"})
            self.assertEqual(self.sync(), {})                      # nothing could be asked: not taken on trust

    def test_a_new_member_is_written_as_discord_to_plex_like_the_others(self):
        put(self.file, {"discordone": "PlexOne"})
        self.sync()
        onboardarr.add_member(self.file, "NewDiscord", "PlexNew", ["new@example.com"])
        self.sync()
        self.assertEqual(plain_list_reader(self.file), {"discordone": "PlexOne", "newdiscord": "PlexNew"})
        self.assertEqual(member_file.read(self.file)[1], {**STAMP, "emails": {"PlexNew": ["new@example.com"]}})

    def test_the_first_member_of_all_starts_a_stamped_file(self):
        onboardarr.add_member(self.file, "FirstDiscord", "PlexOne")
        self.assertEqual(member_file.read(self.file), ({"firstdiscord": "PlexOne"}, STAMP))

    def test_saving_the_list_keeps_the_emails(self):
        put(self.file, {"discordone": "PlexOne"}, {**STAMP, "emails": {"PlexOne": ["one@example.com"]}})
        onboardarr.save_invite_targets(self.file, {"discordone": "PlexOne", "newdiscord": "PlexNew"})
        self.sync()
        self.assertEqual(member_file.read(self.file)[1], {**STAMP, "emails": {"PlexOne": ["one@example.com"]}})

    def test_the_email_of_the_account_that_used_an_invitation(self):
        self.assertEqual(onboardarr.resolve_invited_email(self.database, "CODE77"), "new@example.com")
        self.assertIsNone(onboardarr.resolve_invited_email(self.database, "UNKNOWN"))
        self.assertIsNone(onboardarr.resolve_invited_email(self.folder / "missing.db", "CODE77"))

    def test_missing_emails_are_looked_up_and_ones_already_held_stay(self):
        put(self.file, {"discordone": "PlexOne", "newdiscord": "plexnew", "third": "OnlySeerr", "fourth": "Nowhere"},
            {**STAMP, "emails": {"PlexOne": ["typed-by-hand@example.com"]}})
        with patch.object(onboardarr, "seerr_emails", return_value={"onlyseerr": "seerr@example.com", "plexnew": "other@example.com"}):
            gained = onboardarr.fill_missing_member_emails(self.file, self.database)
        self.assertEqual(sorted(gained), ["OnlySeerr", "plexnew"])
        self.assertEqual(member_file.read(self.file)[1], {**STAMP, "emails": {
            "PlexOne": ["typed-by-hand@example.com"], "plexnew": ["new@example.com"], "OnlySeerr": ["seerr@example.com"]}})
        with patch.object(onboardarr, "seerr_emails", return_value={}):
            self.assertEqual(onboardarr.fill_missing_member_emails(self.file, self.database), [])

    def test_a_username_with_two_addresses_gets_none(self):
        connection = sqlite3.connect(self.database)
        connection.execute("INSERT INTO \"user\" VALUES (4, 'plexone', 'someone.else@example.com')")
        connection.commit()
        connection.close()
        self.assertNotIn("plexone", onboardarr.wizarr_emails(self.database))
        self.assertEqual(onboardarr.wizarr_emails(self.database)["plexnew"], "new@example.com")
        listing = {"results": [{"plexUsername": "Twice", "email": "a@example.com"}, {"plexUsername": "twice", "email": "b@example.com"},
                               {"plexUsername": "Once", "email": "Once@Example.com"}, {"email": "local@example.com"}]}
        with patch.dict(os.environ, {"SEERR_API_KEY": "k"}), patch.object(onboardarr, "fetch_json", return_value=listing):
            self.assertEqual(onboardarr.seerr_emails(), {"once": "once@example.com"})

    def test_only_accounts_of_the_media_server_in_use_are_asked(self):
        connection = sqlite3.connect(self.database)
        connection.executescript(
            'ALTER TABLE "user" ADD COLUMN server_id INTEGER;'
            'CREATE TABLE media_server (id INTEGER PRIMARY KEY, name TEXT, verified INTEGER);'
            "INSERT INTO media_server VALUES (1, 'Main', 1), (2, 'Other', 1);"
            'UPDATE "user" SET server_id = 1;'
            "INSERT INTO \"user\" VALUES (9, 'OtherServerUser', 'other.server@example.com', 2);"
        )
        connection.commit()
        connection.close()
        found = onboardarr.wizarr_emails(self.database)
        self.assertIn("plexone", found)
        self.assertNotIn("otherserveruser", found)

    def test_without_knowing_the_server_no_account_is_taken_from_wizarr(self):
        connection = sqlite3.connect(self.database)
        connection.executescript(
            'ALTER TABLE "user" ADD COLUMN server_id INTEGER;'
            'CREATE TABLE media_server (id INTEGER PRIMARY KEY, name TEXT, verified INTEGER);'
            'UPDATE "user" SET server_id = 1;'
        )
        connection.commit()
        connection.close()
        with self.assertRaises(RuntimeError):
            onboardarr.wizarr_emails(self.database)
        put(self.file, {"discordone": "PlexOne"}, STAMP)
        with patch.object(onboardarr, "seerr_emails", return_value={}):
            self.assertEqual(onboardarr.fill_missing_member_emails(self.file, self.database), [])

    def test_a_source_that_fails_does_not_stop_the_other(self):
        put(self.file, {"discordone": "PlexOne"}, STAMP)
        with patch.object(onboardarr, "seerr_emails", side_effect=RuntimeError("down")):
            self.assertEqual(onboardarr.fill_missing_member_emails(self.file, self.database), ["PlexOne"])

    def test_recording_is_off_unless_asked_for(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MEMBER_EMAILS", None)
            self.assertFalse(onboardarr.member_emails_enabled())
        with patch.dict(os.environ, {"MEMBER_EMAILS": "true"}):
            self.assertTrue(onboardarr.member_emails_enabled())
