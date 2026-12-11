import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import discord

import onboardarr
from onboardarr import OnBoardarrClient, build_welcome_message, split_message

SITES = {
    "SEERR_URL": "http://seerr:5055",
    "SEERR_PUBLIC_URL": "https://requests.example.test/",
    "AUDIOBOOK_REQUEST_URL": "https://books.example.test",
}


class Welcome(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.music_env = Path(self.folder.name) / "music.env"
        environment = {
            key: value for key, value in os.environ.items()
            if not key.endswith(("_PLAYLIST_NAME", "_URL"))
        }
        environment["MUSIC_SERVER_ENV_FILE"] = str(self.music_env)
        patcher = patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def messages(self, **environment):
        with patch.dict(os.environ, environment):
            return build_welcome_message("<#1>", "<#2>", "Example Server")

    def test_the_music_guide_is_its_own_two_messages(self):
        self.music_env.write_text("")
        messages = self.messages(**SITES)
        songs = next(m for m in messages if m.startswith("🎵"))
        playlists = next(m for m in messages if m.startswith("🎶"))
        for needle in ("<#1>", "`/request`", "private thread", "Select", "probation", "Plexamp",
                       "`/library_status`", "December"):
            self.assertIn(needle, songs)
        for needle in ("`/ai_playlist`", "In your own thread", "In <#1>", "Spotify", "YouTube",
                       "same name and order", "Picked for You", "Soon to go", "Fix Metadata"):
            self.assertIn(needle, playlists)

    def test_the_guide_uses_the_configured_playlist_names(self):
        self.music_env.write_text("")
        text = "\n".join(self.messages(TRENDING_PLAYLIST_NAME="Hot Right Now", AI_PLAYLIST_MAX_SONGS="80"))
        self.assertIn("**Hot Right Now**", text)
        self.assertIn("up to 80", text)

    def test_without_musicai_there_is_only_the_short_note(self):
        text = "\n".join(self.messages(**SITES))
        self.assertNotIn("/ai_playlist", text)
        self.assertIn("Share a YouTube or Spotify song/playlist link in <#1>", text)

    def test_members_get_the_public_address_not_the_internal_one(self):
        text = "\n".join(self.messages(**SITES))
        self.assertIn("<https://requests.example.test>", text)
        self.assertIn("<https://books.example.test>", text)
        self.assertNotIn("seerr:5055", text)

    def test_websites_without_an_address_are_left_out(self):
        messages = self.messages()
        text = "\n".join(messages)
        for needle in ("Request movies", "Request audiobooks", "home screen", "issue-report", "<>"):
            self.assertNotIn(needle, text)

    def test_sections_are_numbered_in_order_whatever_is_shown(self):
        import re
        for environment, guide in ((SITES, True), (SITES, False), ({}, True), ({}, False)):
            if guide:
                self.music_env.write_text("")
            else:
                self.music_env.unlink(missing_ok=True)
            numbers = [int(n) for n in re.findall(r"\*\*(\d+)\. ", "\n".join(self.messages(**environment)))]
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_every_message_fits_in_one_discord_message(self):
        self.music_env.write_text("")
        for message in self.messages(**SITES):
            self.assertLessEqual(len(message), 2000, message[:40])

    def test_the_welcome_names_the_discord_server(self):
        self.assertIn("Welcome to Example Server!", self.messages()[0])


class SplitMessage(TestCase):
    def test_short_text_stays_whole(self):
        self.assertEqual(split_message("hello"), ["hello"])

    def test_cuts_between_paragraphs_then_lines(self):
        self.assertEqual(split_message("one two\n\nthree four", 12), ["one two", "three four"])
        self.assertEqual(split_message("one two\nthree four", 12), ["one two", "three four"])

    def test_a_single_long_line_is_cut_at_the_limit(self):
        self.assertEqual(split_message("x" * 25, 10), ["x" * 10, "x" * 10, "x" * 5])


class Sending(IsolatedAsyncioTestCase):
    async def test_a_new_member_gets_the_welcome_then_every_topic(self):
        client = OnBoardarrClient(intents=discord.Intents.none())
        sent = []
        channel = SimpleNamespace(send=AsyncMock(side_effect=lambda text, **kwargs: sent.append(text)))
        user = SimpleNamespace(dm_channel=channel, display_name="New member")
        try:
            with patch.object(client, "_resolve_plex_server_name", return_value="Media"), \
                    patch.object(onboardarr, "music_guide_enabled", return_value=True):
                await client._send_post_join_message(user, "newplexuser", "<#1>", "<#2>")
        finally:
            await client.close()
        self.assertTrue(sent[0].startswith("👋"))
        self.assertIn("newplexuser", sent[1])
        self.assertTrue(any(text.startswith("🎵") for text in sent))
        self.assertTrue(any(text.startswith("🎶") for text in sent))
