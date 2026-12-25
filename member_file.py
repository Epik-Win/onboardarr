"""The member file: who is who on the server, shared with other tools.

The file is one JSON object. Each entry pairs a Discord handle with a Plex username:

    {"discordhandle": "PlexUsername", "another": "AnotherPlexName"}

One more entry, under the empty key, holds facts beyond that list: which way round the file is kept, and the email
addresses of each member, by Plex username, any number per person:

    "": {"format": "discord-to-plex", "emails": {"PlexUsername": ["person@example.com", "second@example.com"]}}

Tools that read the file as a plain member list skip an entry whose key is empty, so the list stays exactly what
they expect. Everything in that entry that this module does not know is kept as it is.

The "format" word is what makes a file safe to use: two names side by side do not say which one is the Discord
handle. A file with members and without that word is not changed by anything here until `confirm` has stamped it.

Change the file with `update`, which lets one writer at a time read, change and write it: several tasks and tools
share this file. A new file is readable by its owner and group only; an existing file keeps the permissions it has,
except that a file holding email addresses is never readable by others.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

try:
    import fcntl
except ImportError:  # not a POSIX system: writers are kept apart within this process only
    fcntl = None

EXTRA_KEY = ""
FORMAT = "discord-to-plex"
OTHER_WAY_ROUND = "plex-to-discord"
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
NEW_FILE_MODE = 0o640
_ONE_WRITER = threading.Lock()


class NotConfirmed(ValueError):
    """The file has members but does not say which way round it is kept."""


def read(path: Path) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """(members, extra): members is {discord handle in lower case: plex username}, extra the entry under the
    empty key. A missing file is an empty one; a file that is not a JSON object raises ValueError. Whether the
    names really are that way round is what `confirmed(extra)` tells."""
    if not path.exists():
        return {}, {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Could not parse {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object in {path}")

    extra = payload.get(EXTRA_KEY)
    members = {
        str(discord).strip().lower(): str(plex).strip()
        for discord, plex in payload.items()
        if str(discord).strip() and isinstance(plex, str) and plex.strip()
    }
    return members, dict(extra) if isinstance(extra, dict) else {}


def confirmed(extra: Dict[str, Any]) -> bool:
    """Whether the file says it is kept as {discord handle: plex username}."""
    return extra.get("format") == FORMAT


@contextlib.contextmanager
def locked(path: Path) -> Iterator[None]:
    """One writer at a time: in this process, and among every process that changes the file through this lock
    (a lock file beside the member file)."""
    with _ONE_WRITER:
        if fcntl is None:
            yield
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path.with_name(f".{path.name}.lock"), os.O_RDONLY | os.O_CREAT, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)


def update(path: Path, change: Callable[[Dict[str, str], Dict[str, Any]], None]) -> bool:
    """Read the file, let `change(members, extra)` edit both in place, and write it, as one step that no other
    writer can cut into. Returns whether the file was written.

    Raises NotConfirmed, and changes nothing, for a file that has members but does not say which way round it is
    kept. A file without members is stamped here."""
    with locked(path):
        members, extra = read(path)
        if members and not confirmed(extra):
            raise NotConfirmed(
                f"{path} does not say which way round it is kept, so it is left alone. "
                "Confirm it once: see 'Member file' in the README."
            )
        change(members, extra)
        extra["format"] = FORMAT
        return _write(path, members, extra)


def looks_like(members: Dict[str, str], known_plex_usernames: Iterable[str]) -> Optional[str]:
    """Which way round a list is kept, judged by the Plex usernames the server knows: FORMAT when they are found
    among the values only, OTHER_WAY_ROUND when among the keys only, None when that does not tell."""
    known = {str(name).strip().lower() for name in known_plex_usernames if str(name).strip()}
    keys = sum(1 for discord in members if discord.strip().lower() in known)
    values = sum(1 for plex in members.values() if plex.strip().lower() in known)
    if values and not keys:
        return FORMAT
    if keys and not values:
        return OTHER_WAY_ROUND
    return None


def confirm(path: Path, kept_as: str) -> int:
    """Stamp the file as {discord handle: plex username}. `kept_as` says how it is kept now: FORMAT, or
    OTHER_WAY_ROUND for a file with Plex usernames as its keys, which is turned around first. Returns the number
    of members."""
    if kept_as not in (FORMAT, OTHER_WAY_ROUND):
        raise ValueError(f"kept_as must be {FORMAT} or {OTHER_WAY_ROUND}")
    with locked(path):
        members, extra = read(path)
        if kept_as == OTHER_WAY_ROUND and not confirmed(extra):
            members = {discord.strip().lower(): plex for plex, discord in members.items()}
        extra["format"] = FORMAT
        _write(path, members, extra)
        return len(members)


def _write(path: Path, members: Dict[str, str], extra: Dict[str, Any]) -> bool:
    """Write the file, in one step, and only when its content would change. Returns whether it was written.

    The new content goes into a private temporary file that then takes the file's place. It keeps the
    permissions the file had (a new file: owner and group only; with email addresses: never others) and is
    given to the owner of its folder, so a person who owns the folder can edit a file that a container wrote as
    root."""
    payload: Dict[str, Any] = {
        str(discord).strip().lower(): str(plex).strip()
        for discord, plex in members.items()
        if str(discord).strip() and str(plex).strip()
    }
    if extra:
        payload[EXTRA_KEY] = extra
    private = any(emails(extra).values())
    try:
        if json.loads(path.read_text(encoding="utf-8")) == payload:
            mode = os.stat(path).st_mode & 0o777
            if private and mode & 0o007:
                os.chmod(path, mode & 0o770)
            return False
    except (OSError, ValueError):
        pass

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = NEW_FILE_MODE
    if private:
        mode &= 0o770
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
            os.fchmod(handle.fileno(), mode)
            try:
                folder = os.stat(path.parent)
                os.fchown(handle.fileno(), folder.st_uid, folder.st_gid)
            except OSError:
                pass
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    return True


def clean_emails(emails: Iterable[object]) -> List[str]:
    """Lower case, no duplicates, only what looks like an email address; the order given is kept."""
    kept: List[str] = []
    for email in emails or []:
        email = str(email or "").strip().lower()
        if EMAIL.fullmatch(email) and email not in kept:
            kept.append(email)
    return kept


def emails(extra: Dict[str, Any]) -> Dict[str, List[str]]:
    """{plex username: [emails]} as the extra entry holds it."""
    held = extra.get("emails")
    if not isinstance(held, dict):
        return {}
    return {str(plex): clean_emails(found if isinstance(found, list) else [found]) for plex, found in held.items()}


def emails_of(extra: Dict[str, Any], plex_username: str) -> List[str]:
    """The emails held for one Plex username, whatever the case it is written in."""
    wanted = plex_username.strip().lower()
    return next((found for plex, found in emails(extra).items() if plex.strip().lower() == wanted), [])


def add_emails(extra: Dict[str, Any], plex_username: str, new_emails: Iterable[object]) -> bool:
    """Add emails to one member in place; ones already held stay. Returns whether anything was added."""
    plex_username = plex_username.strip()
    new = clean_emails(new_emails)
    if not plex_username or not new:
        return False
    held = extra.get("emails")
    if not isinstance(held, dict):
        held = extra["emails"] = {}
    key = next((plex for plex in held if str(plex).strip().lower() == plex_username.lower()), plex_username)
    current = clean_emails(held.get(key) if isinstance(held.get(key), list) else [held.get(key)])
    combined = current + [email for email in new if email not in current]
    if combined == current and isinstance(held.get(key), list):
        return False
    held[key] = combined
    return True
