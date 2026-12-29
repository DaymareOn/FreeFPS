"""Loads the guide's data files and refuses them when a rule of the guide is broken."""

import datetime
import math
import re
import statistics
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ENDORSEMENTS = ROOT / "guide" / "endorsements.yaml"
UPDATES = ROOT / "guide" / "updates.yaml"
REMOVAL_TAGS = ("undo", "baked", "unknown", "needed")
DAMAGE_TAGS = ("saves", "crash", "feature")
TAGS = (*REMOVAL_TAGS, *DAMAGE_TAGS, "files")
LABELS = ("needed", "saves", "files")
STATES = ("good", "bad", "unknown", "none")
KINDS = ("speed", "fix", "tool")
MONTH = re.compile(r"20\d\d-(0[1-9]|1[0-2])")
NEXUS_MOD = "https://www.nexusmods.com/skyrimspecialedition/mods/{}"
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
ANY_MOD_URL = re.compile(r"nexusmods\.com/(\w+)/mods/(\d+)")
SKYRIM_MOD_URL = re.compile(r"nexusmods\.com/skyrimspecialedition/mods/(\d+)")


class GuideError(Exception):
    """Lists every broken rule found in the data files."""


def read_entries(guide_dir=ROOT / "guide"):
    """Returns the entries in the order of the file, each with its section, its url and its check date. Nothing is validated."""
    mods = yaml.safe_load((guide_dir / "mods.yaml").read_text(encoding="utf-8"))
    entries = [{**mods["defaults"], **item, "section": section} for section, items in mods["sections"].items() for item in items]
    for entry in entries:
        if entry.get("mod") is not None:
            entry["url"] = NEXUS_MOD.format(entry["mod"])
    return entries


def nexus_key(entry):
    """Returns the address of the entry's mod on Nexus as "domain/id", or None for a page elsewhere."""
    found = ANY_MOD_URL.search(entry.get("url") or "")
    return f"{found[1]}/{found[2]}" if found else None


def shows_month(entry):
    """Tells whether the guide shows when the mod came out: it has a page on Nexus and a valid release month."""
    return nexus_key(entry) is not None and MONTH.fullmatch(str(entry.get("released"))) is not None


def add_updates(entries, months):
    """Gives its "updated" month to each mod whose newest file came out after its release month.

    Returns the problems, one for each mod without a month in the data.
    """
    problems = []
    for entry in entries:
        if shows_month(entry):
            month = months.get(nexus_key(entry))
            if month is None:
                problems.append(f"{entry['id']}: no update month, run tools/updates.py")
            elif month > entry["released"]:
                entry["updated"] = month
    return problems


def shows_endorsements(entry, day):
    """Tells whether the guide shows how many players endorsed the mod: it is less than a year old, and not a patch."""
    if entry.get("patch") or not shows_month(entry):
        return False
    year, month = map(int, entry["released"].split("-"))
    return (day.year - year) * 12 + day.month - month < 12


def recent_ids(entries, day, domain):
    """Returns the ids, in one part of Nexus, of the mods that show their endorsements."""
    keys = [nexus_key(entry).split("/") for entry in entries if shows_endorsements(entry, day)]
    return [int(mod_id) for found, mod_id in keys if found == domain]


def add_endorsements(entries, numbers):
    """Gives each recent mod its "endorsed", the percentage of the players who downloaded it and endorsed it.

    Returns the problems, one for each mod without usable numbers.
    """
    problems = []
    for entry in entries:
        if shows_endorsements(entry, numbers["date"]):
            row = numbers["mods"].get(nexus_key(entry))
            if row is None or row["downloads"] <= 0:
                problems.append(f"{entry['id']}: no endorsements, run tools/endorsements.py")
            else:
                entry["endorsed"] = 100 * row["endorsements"] / row["downloads"]
    return problems


def add_ranges(entries):
    """Gives each entry with a percentage the "range" of its kind: the lowest, median and highest percentages of that kind.

    Returns the end of the scale that starts at 0 and that every range fits in: the highest percentage of all, rounded
    up to a multiple of 5 so that it rarely changes between two versions.
    """
    shares = {}
    for entry in entries:
        if "endorsed" in entry:
            shares.setdefault(entry["kind"], []).append(entry["endorsed"])
    ranges = {kind: {"low": min(s), "median": statistics.median(s), "high": max(s)} for kind, s in shares.items()}
    for entry in entries:
        if "endorsed" in entry:
            entry["range"] = ranges[entry["kind"]]
    return 5 * max(1, math.ceil(max((r["high"] for r in ranges.values()), default=0) / 5))


def add_setup(guide, entries, setup):
    """Marks as "mine" each entry that is active in the author's own game, and adds the page about that setup.

    The page comes as guide["my_setup"]. The date of the list goes into the explanation of the icon and into the page.
    Returns the problems: a listed id without an entry, or an id in two groups.
    """
    date = setup["date"].strftime("%B %d, %Y")
    active = [i for group in setup["groups"] for i in group["ids"]]
    guide["setup"]["note"] = guide["setup"]["note"].format(date=date)
    guide["my_setup"] = {**setup, "intro": [line.format(date=date) for line in setup["intro"]]}
    for entry in entries.values():
        entry["mine"] = entry["id"] in active
    problems = [f"setup.yaml: unknown id '{i}'" for i in active if i not in entries]
    return problems + [f"setup.yaml: '{i}' is listed twice" for i in sorted({i for i in active if active.count(i) > 1})]


def removal_state(tags):
    """Returns the state of the Removal slice. What stays behind counts before the other tags, and in a save before in a file."""
    if "baked" in tags:
        return "warn"
    if "files" in tags:
        return "changed"
    if "undo" in tags:
        return "good"
    return "none" if not tags or "needed" in tags else "unknown"


def add_circles(entries, answers):
    """Gives each entry its "circle", the state of each slice.

    Stability and side effects are red when a tag reports damage. Without such a tag they are green only if comments were
    read, which is the case unless answers["reports"] lists the entry. A mod that damages saves by itself has a side effect.
    Source, tests and plugins come from the answers alone, where each entry has to be listed exactly once, so that a new
    entry can't get a color by default. Returns the problems, one for each entry listed too often, not at all, with tests of
    a code that nobody can read, or with a plugin error that its text doesn't speak of.
    """
    problems = []
    states = {}
    for name in ("reports", "source", "tests", "plugins"):
        listed = [(i, state) for state, ids in answers[name].items() for i in ids]
        problems += [f"circle.yaml: '{state}' is not one of {', '.join(STATES)}" for state in answers[name] if state not in STATES]
        problems += [f"circle.yaml: unknown id '{i}'" for i, _ in listed if i not in entries]
        states[name] = dict(listed)
        for i in entries:
            count = sum(found == i for found, _ in listed)
            if count > 1 or (count == 0 and name != "reports"):
                problems.append(f"{i}: listed {count} times under '{name}' in circle.yaml")
    for i, entry in entries.items():
        tags = entry.get("tags") or []
        quiet = states["reports"].get(i, "good")
        entry["circle"] = {
            "stability": "bad" if "crash" in tags else quiet,
            "effects": "bad" if {"feature", "saves"} & set(tags) else quiet,
            "removal": removal_state(tags),
            "plugins": states["plugins"].get(i),
            "tests": states["tests"].get(i),
            "source": states["source"].get(i),
        }
        if entry["circle"]["tests"] in ("good", "bad") and entry["circle"]["source"] != "good":
            problems.append(f"{i}: circle.yaml judges its tests, but its source code isn't public")
        if entry["circle"]["plugins"] == "bad" and "plugin" not in entry["text"]:
            problems.append(f"{i}: its text doesn't say which plugin has the error that circle.yaml lists")
    return problems


def circle_problems(circle, entries):
    """Returns the answers without an explanation: a state that an entry has and that the texts of its slice don't explain."""
    used = {(name, state) for entry in entries.values() for name, state in entry["circle"].items() if state is not None}
    explained = {(name, state) for name, part in circle["slices"].items() for state in part["states"]}
    problems = [f"guide.yaml: the slice '{name}' doesn't explain '{state}'" for name, state in sorted(used - explained)]
    return problems + [f"guide.yaml: unknown id '{i}' in the examples of the circle" for i in circle["examples"] if i not in entries]


def add_addons(guide, addons):
    """Puts the add-on mods in the rows of the tables, in place of their ids, and gives each one its "url" and the "text" of its row.

    An add-on improves another mod, so it has no card, only a circle in a table. Returns the problems: a missing field, a
    broken rule of the tags, an id that a row names without an add-on, and an add-on that isn't in exactly one row.
    """
    problems = []
    for addon in addons.values():
        problems += [f"{addon['id']}: '{f}' is missing" for f in ("name", "mod") if not addon.get(f)]
        problems += [f"{addon['id']}: {problem}" for problem in tag_problems(addon)]
        addon["url"] = NEXUS_MOD.format(addon.get("mod"))
    rows = [row for section in guide["sections"] if "table" in section for row in section["table"]["rows"]]
    named = [i for row in rows for i in row["add"]]
    problems += [f"{i}: a table names it, but it isn't in addons.yaml" for i in named if i not in addons]
    problems += [f"{i}: it is in {named.count(i)} rows of the tables instead of one" for i in addons if named.count(i) != 1]
    for row in rows:
        row["add"] = [addons[i] for i in row["add"] if i in addons]
        for addon in row["add"]:
            addon["text"] = row["text"]
    return problems


def load(guide_dir=ROOT / "guide"):
    """Reads the data files, completes each entry and validates the whole.

    Each entry receives what read_entries adds, the recent ones their "endorsed" and "range", and those with a newer
    file their "updated". "mine" tells which ones are active in the author's own game, and "circle" the state of each slice.
    The add-on mods of the tables get a "circle" too, and come as guide["addons"]; guide["rated"] lists
    everything that has a circle.
    The names without an entry come as guide["names"], with their url. Raises GuideError with all the problems at once,
    so one run is enough to correct a file.
    """
    guide = yaml.safe_load((guide_dir / "guide.yaml").read_text(encoding="utf-8"))
    entries = {}
    problems = []
    for entry in read_entries(guide_dir):
        if entry.get("id") in entries:
            problems.append(f"{entry['id']}: the id is used twice")
        entries[entry.get("id")] = entry
        problems += entry_problems(entry)
    problems += reference_problems(guide, entries, {entry["section"] for entry in entries.values()})
    numbers = yaml.safe_load((guide_dir / "endorsements.yaml").read_text(encoding="utf-8"))
    problems += add_endorsements(entries.values(), numbers)
    problems += add_updates(entries.values(), yaml.safe_load((guide_dir / "updates.yaml").read_text(encoding="utf-8"))["mods"])
    problems += add_setup(guide, entries, yaml.safe_load((guide_dir / "setup.yaml").read_text(encoding="utf-8")))
    listed = yaml.safe_load((guide_dir / "addons.yaml").read_text(encoding="utf-8"))["addons"]
    addons = {addon["id"]: addon for addon in listed}
    ids = [*entries, *(addon["id"] for addon in listed)]
    problems += [f"{i}: the id is used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    problems += add_addons(guide, addons)
    rated = {**entries, **addons}
    problems += add_circles(rated, yaml.safe_load((guide_dir / "circle.yaml").read_text(encoding="utf-8")))
    problems += circle_problems(guide["circle"], rated)
    names = yaml.safe_load((guide_dir / "names.yaml").read_text(encoding="utf-8"))["names"]
    for item in names:
        if item.get("mod") is not None:
            item["url"] = NEXUS_MOD.format(item["mod"])
    problems += name_problems([*entries.values(), *names])
    if problems:
        raise GuideError("\n".join(problems))
    guide["entries"] = entries
    guide["addons"] = addons
    guide["rated"] = list(rated.values())
    guide["share_scale"] = add_ranges(entries.values())
    guide["names"] = names
    for section in guide["sections"]:
        section["entries"] = [e for e in entries.values() if e["section"] == section["id"]]
    return guide


def entry_problems(entry):
    """Returns the broken rules of one entry: a missing field, a wrong tag, month or date."""
    label = entry.get("id") or entry.get("name") or "an entry without id"
    problems = [f"{label}: '{f}' is missing" for f in ("id", "name", "url", "text") if not entry.get(f)]
    problems += [f"{label}: {problem}" for problem in tag_problems(entry)]
    if (entry.get("mod") is not None or "released" in entry) and not MONTH.fullmatch(str(entry.get("released"))):
        problems.append(f"{label}: 'released' is not a month like 2026-01")
    if not isinstance(entry.get("checked"), datetime.date):
        problems.append(f"{label}: 'checked' is not a date")
    if entry.get("kind") not in KINDS:
        problems.append(f"{label}: 'kind' is not one of {', '.join(KINDS)}")
    return problems


def tag_problems(entry):
    """Returns the broken rules of the tags of one entry.

    Each entry says what happens when the player removes it, or that other mods need it: with one removal tag, or
    with "files", whose advice already covers it. An empty list is for advice about several mods, where there is
    nothing to remove. "files" needs the advice on what to copy.
    """
    tags = entry.get("tags") or []
    problems = [f"the tag '{tag}' is not one of {', '.join(TAGS)}" for tag in tags if tag not in TAGS]
    removal = [tag for tag in tags if tag in REMOVAL_TAGS]
    if len(removal) > 1 or (entry.get("tags") != [] and not (removal or "files" in tags)):
        problems.append(f"needs one tag of {', '.join(REMOVAL_TAGS)}")
    if ("files" in tags) != bool(entry.get("backup")):
        problems.append("the tag 'files' and the field 'backup' go together")
    return problems


def reference_problems(guide, entries, section_ids):
    """Returns the ids that a quick start list names without an entry, the labels and kinds without an explanation, and the sections present in one file only."""
    problems = [
        f"path '{path['title']}': unknown id '{i}'" for path in guide["paths"] for i in path["ids"] if i not in entries
    ]
    if set(guide["labels"]) != set(LABELS):
        problems.append(f"the labels explained in guide.yaml are not {', '.join(LABELS)}")
    if set(guide["kinds"]) != set(KINDS):
        problems.append(f"the kinds named in guide.yaml are not {', '.join(KINDS)}")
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
    """Returns {mod id: labels} for every Skyrim SE mod the guide links, in entries, in tables and in texts.

    A label is the entry's name or the text of the link: the checker compares it with the mod's real name.
    A link to one tab of a page (?tab=) is the source of a claim: its text is the claim, so it brings no label.
    An entry given by its url groups several mods under a title of its own, so it brings no label.
    """
    found = {}
    for entry in guide["entries"].values():
        match = SKYRIM_MOD_URL.search(entry["url"])
        if match:
            labels = found.setdefault(int(match.group(1)), [])
            if entry.get("mod") is not None:
                labels.append(entry["name"])
    for addon in guide["addons"].values():
        found.setdefault(addon["mod"], []).append(addon["name"])
    for text in all_texts(guide):
        for label, url in LINK.findall(text):
            match = SKYRIM_MOD_URL.search(url)
            if match:
                labels = found.setdefault(int(match.group(1)), [])
                if "?tab=" not in url and label not in labels:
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
