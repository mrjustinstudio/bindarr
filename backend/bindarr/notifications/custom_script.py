"""Custom Script: run a program of yours on every event (like Radarr's).

The program gets the event in environment variables, nothing on the
command line:

- ``bindarr_eventtype``: ``Test``, ``Imported``, ``ImportFailed``,
  ``GrabFailed``, ``GrabFailedDigest``, ``Discovered``, ``LibraryAuditAlert``
- ``bindarr_event``: the event's own name (``imported`` ...)
- ``bindarr_title`` and ``bindarr_message``: the notification's words
- ``bindarr_<key>`` for each detail (``bindarr_book_title``,
  ``bindarr_format`` ...) when present

The path must be absolute and point at an executable file. It runs with no
shell and must finish within ``TIMEOUT_SECONDS``; a non-zero exit counts as
failed. Whoever can change Bindarr's settings can pick the program, as in
Radarr, so keep the API key safe.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
from pathlib import Path

from .base import Message, SettingField, setting
from ..words import keep

TIMEOUT_SECONDS = 30


def _event_type(event: str) -> str:
    return "".join(part.capitalize() for part in event.split("_"))


class CustomScriptChannel:
    name = "custom_script"
    label = "Custom Script"
    note = ("Runs the program with the event in bindarr_* environment variables "
            f"(no shell, {TIMEOUT_SECONDS} s limit, a non-zero exit counts as failed).")
    FIELDS = (
        SettingField(key="custom_script_path", label=keep("Program path"), placeholder="/config/scripts/notify.sh",
                     help=keep("An absolute path to an executable file, as Bindarr sees it.")),
    )

    def __init__(self, path: str, timeout: float = TIMEOUT_SECONDS):
        self.path, self.timeout = path, timeout

    @classmethod
    def from_config(cls):
        path = setting("custom_script_path")
        return cls(path) if path else None

    def problem(self) -> str | None:
        p = Path(self.path)
        if not p.is_absolute():
            return "The program path must be absolute."
        if not p.is_file():
            return "No file at that path."
        if os.name != "nt" and not os.access(p, os.X_OK):
            return "The file is not executable (chmod +x)."
        return None

    def environment(self, msg: Message) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.lower().startswith("bindarr_")}
        for key, value in msg.context.items():
            if value is not None:
                env[f"bindarr_{re.sub(r'[^a-z0-9_]', '_', str(key).lower())}"] = str(value)
        env["bindarr_eventtype"] = _event_type(msg.event)
        env["bindarr_event"] = msg.event
        env["bindarr_title"] = msg.title
        env["bindarr_message"] = msg.body
        return env

    def _run(self, msg: Message) -> None:
        try:
            done = subprocess.run(  # noqa: S603 - the operator's own program, no shell
                [self.path], env=self.environment(msg), capture_output=True, timeout=self.timeout, check=False,
            )
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"The program took longer than {int(self.timeout)} seconds.") from e
        if done.returncode != 0:
            err = (done.stderr or done.stdout or b"").decode("utf-8", "replace").strip()[:200]
            raise RuntimeError(f"The program exited with {done.returncode}" + (f": {err}" if err else "."))

    async def send(self, msg: Message) -> None:
        problem = self.problem()
        if problem:
            raise RuntimeError(problem)
        await asyncio.to_thread(self._run, msg)
