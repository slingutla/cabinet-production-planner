"""Load ANTHROPIC_* settings from a .env file in the project root.

Written to survive how .env files get made on Windows: Notepad saving as
.env.txt, PowerShell `echo ... > .env` writing UTF-16, a UTF-8 BOM, quotes,
`export`/`set` prefixes, or spaces around '='. Never prints secret values.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY = "ANTHROPIC_API_KEY"


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if len(raw) > 1 and raw[1:2] == b"\x00":  # UTF-16 LE without BOM
        return raw.decode("utf-16-le")
    return raw.decode("utf-8-sig", errors="replace")


def parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip().lstrip("﻿")
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        for prefix in ("export ", "set ", "$env:"):
            if name.lower().startswith(prefix.lower()):
                name = name[len(prefix):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if name:
            values[name] = value
    return values


def find_env_file() -> Path | None:
    for name in (".env", ".env.txt", "env", ".env.local"):
        path = ROOT / name
        if path.is_file():
            return path
    return None


def load_env() -> dict:
    """Load the .env file into os.environ (real, non-empty env vars win).

    Returns a status dict safe to print: which file, whether the key was found,
    and where the key the SDK will use comes from. No secret values.
    """
    status = {"file": None, "key_in_file": False, "key_source": None, "note": None}
    path = find_env_file()
    if path is not None:
        status["file"] = path.name
        try:
            values = parse(_decode(path.read_bytes()))
        except OSError as exc:
            status["note"] = f"Could not read {path.name}: {exc}"
            values = {}
        status["key_in_file"] = bool(values.get(KEY))
        for name, value in values.items():
            if value and not os.environ.get(name):
                os.environ[name] = value
        if path.name != ".env":
            status["note"] = f"Using {path.name}; renaming it to .env is recommended."
        elif not status["key_in_file"]:
            names = ", ".join(sorted(values)) or "no NAME=value lines"
            status["note"] = f".env was found but has no {KEY}= line (found: {names})."
    if os.environ.get(KEY):
        status["key_source"] = ".env" if status["key_in_file"] else "environment"
    elif os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        status["key_source"] = "ANTHROPIC_AUTH_TOKEN"
    elif (Path.home() / ".config" / "anthropic").is_dir():
        status["key_source"] = "ant auth login profile"
    return status


def describe(status: dict) -> str:
    if status["key_source"]:
        line = f"Claude credentials: {status['key_source']}."
    else:
        where = f"Looked for .env in {ROOT}"
        line = (f"No Claude credentials found. {where}. Add a line like "
                f"{KEY}=sk-ant-... to a file named .env there (plain text, no .txt), "
                "or run `ant auth login`.")
    if status.get("note"):
        line += " " + status["note"]
    return line
