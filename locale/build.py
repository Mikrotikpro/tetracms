"""Makes django.mo from django.po. Only plain one-line entries, so the server needs no gettext programs."""
import ast
import struct
from pathlib import Path

FOLDER = Path(__file__).parent / "fa" / "LC_MESSAGES"


def build(text):
    words = {}
    for block in text.split("\n\n"):
        entry = dict(line.split(" ", 1) for line in block.splitlines() if line and not line.startswith("#"))
        if entry:
            entry = {name: ast.literal_eval(value) for name, value in entry.items()}
            source, plural = entry.pop("msgid"), entry.pop("msgid_plural", None)
            words[source if plural is None else f"{source}\0{plural}"] = "\0".join(entry[name] for name in sorted(entry))
    pairs = sorted((a.encode(), b.encode()) for a, b in words.items())
    tables, data, start = [[], []], b"", 28 + 16 * len(pairs)
    for side in (0, 1):
        for pair in pairs:
            tables[side].append(struct.pack("<2I", len(pair[side]), start + len(data)))
            data += pair[side] + b"\0"
    head = struct.pack("<7I", 0x950412DE, 0, len(pairs), 28, 28 + 8 * len(pairs), 0, start)
    return head + b"".join(tables[0] + tables[1]) + data


if __name__ == "__main__":
    (FOLDER / "django.mo").write_bytes(build((FOLDER / "django.po").read_text(encoding="utf-8")))
