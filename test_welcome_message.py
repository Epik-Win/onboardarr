import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import discord

import onboardarr
from onboardarr import OnBoardarrClient, build_welcome_message, split_message

class Welcome(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "welcome.md"
        patcher = patch.dict(os.environ, {"WELCOME_MESSAGE_FILE": str(self.file)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def messages(self, text=None, server_name="Example Server"):
        if text is not None:
            self.file.write_text(text, encoding="utf-8")
        return build_welcome_message("<#1>", "<#2>", server_name)

    def test_each_part_of_the_file_is_one_message_in_order(self):
        self.assertEqual(self.messages("First\n\nstill first\n\n---\n\nSecond\n ---  \r\nThird\n---\n\n"),
                         ["First\n\nstill first", "Second", "Third"])

    def test_dashes_inside_a_line_do_not_split(self):
        self.assertEqual(self.messages("one --- two\n----\nthree"), ["one --- two\n----\nthree"])

    def test_the_server_and_channels_are_filled_in(self):
        self.assertEqual(self.messages("{server_name}: ask in {music_channel}, bugs in {bug_channel}, {other} {}"),
                         ["Example Server: ask in <#1>, bugs in <#2>, {other} {}"])

    def test_a_server_name_is_not_read_as_a_placeholder(self):
        self.assertEqual(self.messages("{server_name}", server_name="{music_channel}"), ["{music_channel}"])

    def test_an_edit_shows_without_a_restart(self):
        self.assertEqual(self.messages("old"), ["old"])
        self.assertEqual(self.messages("new"), ["new"])

    def test_without_a_file_there_is_a_short_greeting(self):
        for text in (None, "", "\n---\n"):
            messages = self.messages(text)
            self.assertEqual(len(messages), 1)
            self.assertIn("Welcome to Example Server!", messages[0])
        self.assertIn("Welcome to the server!", self.messages(server_name="")[0])

    def test_a_file_that_cannot_be_read_does_not_stop_the_welcome(self):
        self.file.mkdir()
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
                    patch.object(onboardarr, "build_welcome_message", return_value=["Hello", "Topic 1", "x" * 2500]):
                await client._send_post_join_message(user, "newplexuser", "<#1>", "<#2>")
        finally:
            await client.close()
        self.assertEqual(sent[0], "Hello")
        self.assertIn("newplexuser", sent[1])
        self.assertEqual(sent[2], "Topic 1")
        self.assertEqual([len(text) for text in sent[3:]], [2000, 500])
