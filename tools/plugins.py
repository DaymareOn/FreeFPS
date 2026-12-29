"""Looks for errors in the plugins (esp, esm, esl) of the mods of the guide.

Usage: python tools/plugins.py <SSEDump64.exe> <folder> [plugin...]

The folder holds copies of the plugins and of all their masters, never the game's or a mod manager's own folder.
SSEDump64.exe comes with xEdit, and does its "Check for Errors" without a window. Each plugin gets one line: "clean",
"errors" or "not checked", followed by what was found. An error is a lead: look at the record in xEdit before the guide
speaks of it, because a plugin can carry an error of the game's own files, which it copied with the record.
"""

import argparse
import re
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DELETED = 0x20
HEADER = 24
PLACED = ("REFR", "ACHR", "PHZD", "PGRE")
# xEdit's words for a reference that leads nowhere, or to a record of the wrong kind. A NULL reference is an empty field.
SERIOUS = re.compile(r"Could not be resolved|Found a (?!NULL)\w+ reference, expected")
# The texts of the game's own files are in separate files, which the check doesn't need.
NOISE = re.compile(r"lstring ID")
SECONDS = 300


def subrecords(data):
    """Yields the (type, content) pairs of a record's data."""
    at = 0
    while at + 6 <= len(data):
        kind, size = data[at:at + 4].decode("latin-1"), struct.unpack_from("<H", data, at + 4)[0]
        yield kind, data[at + 6:at + 6 + size]
        at += 6 + size


def read_plugin(path):
    """Returns the masters of a plugin and the (type, flags, form number) of its records.

    A group only has a header of its own, so reading goes on inside it. A file that isn't a plugin, or that stops in the
    middle of a record, raises a ValueError.
    """
    data = Path(path).read_bytes()
    if data[:4] != b"TES4":
        raise ValueError("this isn't a plugin")
    size = struct.unpack_from("<I", data, 4)[0]
    masters = [text.rstrip(b"\0").decode("cp1252") for kind, text in subrecords(data[HEADER:HEADER + size]) if kind == "MAST"]
    records, at = [], HEADER + size
    while at < len(data):
        if at + HEADER > len(data):
            raise ValueError("the file is cut")
        kind = data[at:at + 4].decode("latin-1")
        length, record_flags, form = struct.unpack_from("<III", data, at + 4)
        if kind == "GRUP":
            at += HEADER
            continue
        records.append((kind, record_flags, form))
        at += HEADER + length
    if at != len(data):
        raise ValueError("the file is cut")
    return masters, records


def deleted(masters, records):
    """Returns the deleted navigation meshes and the deleted objects that come from a master of the plugin.

    The game or another mod can still use these, and then it crashes. A record that the plugin itself added and deleted
    is of no use to anyone else.
    """
    from_master = [(kind, form) for kind, flags, form in records if flags & DELETED and form >> 24 < len(masters)]
    return ([form for kind, form in from_master if kind == "NAVM"],
            [form for kind, form in from_master if kind in PLACED])


def read_check(text):
    """Returns the messages of an xEdit check, each with the record that holds it, or None when the check didn't finish.

    xEdit prints a message first, then the names of what contains it, from the field to the record and the file. The
    program ends with the exit code 0 even when it stopped at a missing master, so only its last words count.
    """
    if "All Done." not in text:
        return None
    found, waiting = [], []
    for line in text.splitlines():
        record = re.search(r"Above errors were found in: (\w{4} - .*?\[[0-9A-F]{8}\])", line)
        if " -> " in line and "Above errors" not in line and (SERIOUS.search(line) or not NOISE.search(line)):
            waiting.append(re.sub(r"^<[\d:.]+>?", "", line).strip())
        if record:
            found += [(message, record[1]) for message in waiting]
            waiting = []
    return found + [(message, "") for message in waiting]


def check(program, folder, name):
    """Returns the verdict on a plugin and the lines that explain it.

    The verdict is "not checked" when a master isn't in the folder, when the file can't be read, or when xEdit crashed or
    didn't reach the end. It's never "clean" for lack of an answer.
    """
    path = folder / name
    try:
        masters, records = read_plugin(path)
    except (OSError, ValueError) as problem:
        return "not checked", [str(problem)]
    there = {file.name.lower() for file in folder.iterdir()}
    missing = [master for master in masters if master.lower() not in there]
    if missing:
        return "not checked", ["missing in the folder: " + ", ".join(missing)]
    meshes, objects = deleted(masters, records)
    errors = [f"deleted navigation mesh {form:08X}" for form in meshes]
    notes = [f"{len(objects)} deleted objects of the masters"] if objects else []
    if records:
        try:
            run = subprocess.run([program, f"-d:{folder}\\", "-check", name], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=SECONDS)
        except subprocess.TimeoutExpired:
            return "not checked", [f"xEdit didn't finish in {SECONDS} seconds"]
        output = run.stdout.decode("cp1252", errors="replace")
        # xEdit goes on after a crash of its own and still ends with "All Done.", without having checked everything.
        if "Access violation" in output:
            return "not checked", ["xEdit crashed on a record"]
        messages = read_check(output)
        if messages is None:
            last = output.strip().splitlines()[-1:] or ["nothing"]
            return "not checked", [f"xEdit stopped before the end, with the exit code {run.returncode}. Its last line: {last[0]}"]
        errors += [f"{message}   in {record}" for message, record in messages if SERIOUS.search(message)]
        notes += [f"{message}   in {record}" for message, record in messages if not SERIOUS.search(message)]
    return "errors" if errors else "clean", errors + ["note: " + note for note in notes]


def main():
    """Checks the named plugins, or all those of the folder but the game's, and returns 1 when one isn't clean."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("program", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("plugins", nargs="*")
    asked = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    folder = asked.folder.resolve()
    names = asked.plugins or sorted(file.name for file in folder.iterdir() if file.suffix.lower() in (".esp", ".esm", ".esl"))
    with ThreadPoolExecutor(6) as pool:
        verdicts = list(pool.map(lambda name: check(asked.program.resolve(), folder, name), names))
    for name, (verdict, lines) in zip(names, verdicts):
        print(f"{verdict}: {name}")
        for line in lines:
            print("    " + line)
    print(f"{len(names)} plugins, " + ", ".join(f"{sum(v == kind for v, _ in verdicts)} {kind}" for kind in ("clean", "errors", "not checked")))
    return 0 if all(verdict == "clean" for verdict, _ in verdicts) else 1


if __name__ == "__main__":
    sys.exit(main())
