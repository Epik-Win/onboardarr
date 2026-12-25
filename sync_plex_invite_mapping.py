#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import member_file

DEFAULT_ENV_FILE = Path(os.getenv("MUSIC_SERVER_ENV_FILE", "/opt/music_server.env"))
DEFAULT_MAPPING_FILE = Path(
    os.getenv("WIZARR_MAPPING_FILE", "/opt/wizarr/plex_invite_targets.json"),
)
DEFAULT_PLEX_URL = os.environ.get("PLEX_URL", "http://localhost:32400")
DEFAULT_PLEX_TOKEN = os.environ.get("PLEX_TOKEN", "")
DEFAULT_COMPOSE_FILE = Path(os.getenv(
    "MUSIC_SERVER_COMPOSE_FILE", "/opt/music_server.docker-compose.yml",
))


def fetch_json(url: str, headers: Dict[str, str], timeout: int = 15) -> object:
    try:
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError, URLError
    except ImportError as exc:
        raise RuntimeError("Could not import urllib.request") from exc

    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw.decode("utf-8"))
    except (HTTPError, URLError, ValueError) as exc:
        raise RuntimeError(f"Failed to fetch JSON from {url}: {exc}") from exc


def load_existing_mapping(env_path: Path) -> Dict[str, str]:
    if not env_path.exists():
        return {}

    for line in env_path.read_text().splitlines():
        if line.startswith("DISCORD_TO_PLEX_MAPPING_JSON="):
            value = line.split("=", 1)[1].strip()
            if not value:
                return {}
            try:
                parsed = json.loads(value)
                if isinstance(parsed, dict):
                    return {
                        str(k).strip().lower(): str(v).strip()
                        for k, v in parsed.items()
                        if str(k).strip() and str(v).strip()
                    }
            except json.JSONDecodeError:
                return {}
    return {}


def update_env_file(env_path: Path, mapping: Dict[str, str]) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(mapping, separators=(",", ":"), sort_keys=True)
    if env_path.exists():
        text = env_path.read_text()
    else:
        text = ""

    pattern = re.compile(r"^DISCORD_TO_PLEX_MAPPING_JSON=.*$", re.MULTILINE)
    replacement = f"DISCORD_TO_PLEX_MAPPING_JSON={payload}"
    if pattern.search(text):
        text = pattern.sub(replacement, text)
    else:
        text = f"{text}\n{replacement}\n" if text else f"{replacement}\n"

    env_path.write_text(text)


def load_invite_targets(mapping_path: Path) -> Dict[str, str]:
    """The member file's list, {discord handle in lower case: plex username}. See member_file.py."""
    return member_file.read(mapping_path)[0]


def discover_new_users(plex_url: str, plex_token: str) -> Dict[str, str]:
    if not plex_url or not plex_token:
        return {}

    headers = {"X-Plex-Token": plex_token}
    try:
        data = fetch_json(f"{plex_url}/accounts", headers=headers, timeout=15)
    except Exception:
        return {}

    users = []
    if isinstance(data, dict):
        accounts = data.get("MediaContainer", {}).get("Account", [])
        if isinstance(accounts, dict):
            accounts = [accounts]
        users = [user.get("title") for user in accounts if isinstance(user, dict)]
    elif isinstance(data, list):
        users = [item.get("title") for item in data if isinstance(item, dict)]

    return {user.lower(): user for user in users if user}


def save_invite_targets(mapping_path: Path, discord_to_plex: Dict[str, str]) -> None:
    """Replace the member list. Whatever else the file holds, such as members' emails, is kept."""
    def replace(members: Dict[str, str], extra: Dict[str, Any]) -> None:
        members.clear()
        members.update(discord_to_plex)

    member_file.update(mapping_path, replace)


def merge_mappings(existing: Dict[str, str], invite_targets: Dict[str, str], discovered_users: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The mapping to keep, {discord handle: plex username}: the member file's entries, joined by the entries of
    the environment file it does not have while Plex could be asked for its accounts."""
    if invite_targets:
        merged = dict(invite_targets)
        if discovered_users:
            merged.update({discord_name: plex_name for discord_name, plex_name in existing.items() if discord_name not in merged})
        return merged

    return dict(existing)


def sync_mapping(env_path: Path, mapping_path: Path, plex_url: str, plex_token: str, restart_service: Optional[str] = None) -> Dict[str, str]:
    existing = load_existing_mapping(env_path)
    discovered = discover_new_users(plex_url, plex_token) if plex_url and plex_token else {}
    merged: Dict[str, str] = {}

    def merge(members: Dict[str, str], extra: Dict[str, Any]) -> None:
        merged.update(merge_mappings(existing, members, discovered))
        if merged:
            members.clear()
            members.update(merged)

    member_file.update(mapping_path, merge)
    update_env_file(env_path, merged)

    if restart_service:
        docker_bin = shutil.which("docker")
        if docker_bin:
            subprocess.run(
                [
                    docker_bin,
                    "compose",
                    "-f",
                    os.getenv("MUSIC_SERVER_COMPOSE_FILE", str(DEFAULT_COMPOSE_FILE)),
                    "restart",
                    restart_service,
                ],
                check=False,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

    return merged


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sync Plex invite joins into the music bot mapping")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--mapping-file", type=Path, default=DEFAULT_MAPPING_FILE)
    parser.add_argument("--plex-url", default=DEFAULT_PLEX_URL)
    parser.add_argument("--plex-token", default=DEFAULT_PLEX_TOKEN)
    parser.add_argument("--restart-service", default=None)
    return parser


if __name__ == "__main__":
    args = build_argument_parser().parse_args()
    try:
        mapping = sync_mapping(
            env_path=args.env_file,
            mapping_path=args.mapping_file,
            plex_url=args.plex_url,
            plex_token=args.plex_token,
            restart_service=args.restart_service,
        )
    except Exception as exc:  # pragma: no cover - CLI safety net
        print(f"sync failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(json.dumps(mapping, sort_keys=True))
