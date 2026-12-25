import importlib.util
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[0]
SCRIPT_PATH = ROOT / "sync_plex_invite_mapping.py"

sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("sync_plex_invite_mapping", SCRIPT_PATH)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def test_merge_mappings_keeps_existing_entries_and_adds_members():
    existing = {"existingdiscord": "existingplex"}
    members = {"newdiscorduser": "newplexuser"}
    discovered_users = {"newplexuser": "newplexuser"}

    merged = module.merge_mappings(existing, members, discovered_users)

    assert merged == {
        "existingdiscord": "existingplex",
        "newdiscorduser": "newplexuser",
    }


def test_merge_mappings_replaces_stale_entries_with_the_member_file():
    existing = {
        "olddiscord": "oldplex",
        "discord_user_2": "plex_user_2",
    }
    members = {"discord_user_3": "plex_user_3"}
    discovered_users = {}

    merged = module.merge_mappings(existing, members, discovered_users)

    assert merged == {"discord_user_3": "plex_user_3"}


def test_sync_keeps_the_file_as_discord_to_plex_and_keeps_emails(tmp_path):
    mapping = tmp_path / "plex_invite_targets.json"
    env = tmp_path / "music.env"
    extra = {"format": "discord-to-plex", "emails": {"PlexOne": ["one@example.com"]}}
    mapping.write_text(json.dumps({"": extra, "DiscordOne": "PlexOne", "discordtwo": "PlexTwo"}))

    merged = module.sync_mapping(env, mapping, "", "")

    assert merged == {"discordone": "PlexOne", "discordtwo": "PlexTwo"}
    members, kept = module.member_file.read(mapping)
    assert members == {"discordone": "PlexOne", "discordtwo": "PlexTwo"}
    assert kept == extra
    assert 'DISCORD_TO_PLEX_MAPPING_JSON={"discordone":"PlexOne","discordtwo":"PlexTwo"}' in env.read_text()


def test_sync_leaves_a_file_alone_that_does_not_say_how_it_is_kept(tmp_path):
    mapping = tmp_path / "plex_invite_targets.json"
    env = tmp_path / "music.env"
    mapping.write_text('{"PlexOne": "discordone"}')

    with pytest.raises(module.member_file.NotConfirmed):
        module.sync_mapping(env, mapping, "", "")

    assert mapping.read_text() == '{"PlexOne": "discordone"}'
    assert not env.exists()
