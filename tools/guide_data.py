"""Loads the guide's data files and refuses them when a rule of the guide is broken."""

import datetime
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TIERS = ("established", "recent", "experimental")
NEXUS_MOD = "https://www.nexusmods.com/skyrimspecialedition/mods/{}"
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
SKYRIM_MOD_URL = re.compile(r"nexusmods\.com/skyrimspecialedition/mods/(\d+)")


class GuideError(Exception):
    """Lists every broken rule found in the data files."""


def load(guide_dir=ROOT / "guide"):
    """Reads the data files, completes each entry and validates the whole.

    Each entry receives its section, its url and its check date. The names without an entry come as
    guide["names"], with their url. Raises GuideError with all the problems at once, so one run is
    enough to correct a file.
    """
    guide = yaml.safe_load((guide_dir / "guide.yaml").read_text(encoding="utf-8"))
    mods = yaml.safe_load((guide_dir / "mods.yaml").read_text(encoding="utf-8"))
    entries = {}
    problems = []
    for section, items in mods["sections"].items():
        for item in items:
            entry = {**mods["defaults"], **item, "section": section}
            if entry.get("mod") is not None:
                entry["url"] = NEXUS_MOD.format(entry["mod"])
            if entry.get("id") in entries:
                problems.append(f"{entry['id']}: the id is used twice")
            entries[entry.get("id")] = entry
            problems += entry_problems(entry)
    problems += reference_problems(guide, entries, mods["sections"])
    names = yaml.safe_load((guide_dir / "names.yaml").read_text(encoding="utf-8"))["names"]
    for item in names:
        if item.get("mod") is not None:
            item["url"] = NEXUS_MOD.format(item["mod"])
    problems += name_problems([*entries.values(), *names])
    if problems:
        raise GuideError("\n".join(problems))
    guide["entries"] = entries
    guide["names"] = names
    for section in guide["sections"]:
        section["entries"] = [e for e in entries.values() if e["section"] == section["id"]]
    return guide


def entry_problems(entry):
    """Returns the broken rules of one entry: a missing field, an unknown tier, a wrong date."""
    label = entry.get("id") or entry.get("name") or "an entry without id"
    problems = [f"{label}: '{f}' is missing" for f in ("id", "name", "url", "text") if not entry.get(f)]
    if entry.get("tier") not in TIERS:
        problems.append(f"{label}: the tier '{entry.get('tier')}' is not one of {', '.join(TIERS)}")
    if not isinstance(entry.get("checked"), datetime.date):
        problems.append(f"{label}: 'checked' is not a date")
    return problems


def reference_problems(guide, entries, section_ids):
    """Returns the ids that a quick start list names without an entry, and the sections present in one file only."""
    problems = [
        f"path '{path['title']}': unknown id '{i}'" for path in guide["paths"] for i in path["ids"] if i not in entries
    ]
    declared = {s["id"] for s in guide["sections"]}
    problems += [f"section '{s}' is in one data file only" for s in sorted(declared ^ set(section_ids))]
    return problems


def name_problems(items):
    """Returns the names without a url, and those that two items share: a text could then get the wrong link."""
    problems = []
    seen = set()
    for item in items:
        for name in (item.get("name"), *item.get("short", ())):
            if not item.get("url"):
                problems.append(f"{name}: 'mod' or 'url' is missing")
            if name in seen:
                problems.append(f"{name}: the name is used twice")
            seen.add(name)
    return problems


def name_urls(guide):
    """Returns {name: url} for every name the texts can use, those of the entries and the others."""
    items = [*guide["entries"].values(), *guide["names"]]
    return {name: item["url"] for item in items for name in (item["name"], *item.get("short", ()))}


def name_pattern(urls):
    """Returns the pattern that finds a link already written (groups 1 and 2) or a known name (group 3).

    The longest name wins, so "Open Papyrus Profiler" is not read as "Open Papyrus". A name inside a
    longer word or a file name, such as UOSC.esl, does not count.
    """
    names = "|".join(re.escape(name) for name in sorted(urls, key=len, reverse=True))
    return re.compile(rf"{LINK.pattern}|(?<!\w)({names})(?!\w|\.\w)")


def link_names(node, urls, pattern):
    """Returns the node, a text or a list or dict of texts, with a link on each known name.

    The links already written stay as they are. Values that are not texts are returned unchanged.
    """
    if isinstance(node, str):
        return pattern.sub(lambda m: m[0] if m[3] is None else f"[{m[3]}]({urls[m[3]]})", node)
    if isinstance(node, dict):
        return {key: link_names(value, urls, pattern) for key, value in node.items()}
    if isinstance(node, list):
        return [link_names(value, urls, pattern) for value in node]
    return node


def named_ids(guide):
    """Returns {mod id: name} for the Skyrim SE mods of guide["names"]."""
    return {item["mod"]: item["name"] for item in guide["names"] if item.get("mod") is not None}


def nexus_ids(guide):
    """Returns {mod id: labels} for every Skyrim SE mod the guide links, in entries and in texts.

    A label is the entry's name or the text of the link: the checker compares it with the mod's real name.
    An entry given by its url groups several mods under a title of its own, so it brings no label.
    """
    found = {}
    for entry in guide["entries"].values():
        match = SKYRIM_MOD_URL.search(entry["url"])
        if match:
            labels = found.setdefault(int(match.group(1)), [])
            if entry.get("mod") is not None:
                labels.append(entry["name"])
    for text in all_texts(guide):
        for label, url in LINK.findall(text):
            match = SKYRIM_MOD_URL.search(url)
            if match:
                labels = found.setdefault(int(match.group(1)), [])
                if label not in labels:
                    labels.append(label)
    return found


def other_links(guide):
    """Returns the sorted urls the guide links outside the Skyrim SE mod pages, in entries and in texts."""
    urls = {item["url"] for item in [*guide["entries"].values(), *guide["names"]]}
    urls |= {url for text in all_texts(guide) for _, url in LINK.findall(text)}
    return sorted(url for url in urls if not SKYRIM_MOD_URL.search(url))


def all_texts(node):
    """Yields every string of the data, at any depth."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from all_texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from all_texts(value)
