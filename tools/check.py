"""Compares every Skyrim SE mod the guide links with its Nexus page, opens the other links, and lists what needs a human look."""

import datetime
import html
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import guide_data

API = "https://api.nexusmods.com/v2/graphql"
QUERY = """query($ids:[CompositeDomainWithIdInput!]!){ legacyModsByDomain(ids:$ids, count:50){
nodes { modId name status updatedAt description } } }"""
BATCH = 40
TIMEOUT_SECONDS = 30
MAX_AGE_DAYS = 183
OBSOLETE = re.compile(r"\bobsolete\b|no longer (?:supported|maintained)|\bdeprecated\b|\bdiscontinued\b", re.I)
INCOMPATIBLE = re.compile(r"incompatib|not compatible", re.I)
HEADING_WORDS = 6
LIST_LINES = 10
PARENTHESES = re.compile(r"\([^)]*\)")
GONE = (404, 410)
LIST_ITEM = re.compile(r"\[\*\]|<li>", re.I)
MARKUP = re.compile(r"\[[^\]]*\]|<[^>]*>")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
COMMON_WORDS = {"skyrim", "special", "edition", "the", "and", "for", "fix", "fixes", "mod", "with", "sse"}


def ask(query, variables):
    """Sends one query to the Nexus API and returns its data. A network or API error ends the run."""
    body = json.dumps({"query": query, "variables": variables}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "guide-link-checker"}
    request = urllib.request.Request(API, body, headers)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        answer = json.load(response)
    if answer.get("errors"):
        raise RuntimeError(f"Nexus refused the query: {answer['errors']}")
    return answer["data"]


def fetch(ids):
    """Reads the mods from the Nexus API, one request per batch."""
    mods = {}
    ids = sorted(ids)
    for start in range(0, len(ids), BATCH):
        wanted = [{"gameDomain": "skyrimspecialedition", "modId": i} for i in ids[start : start + BATCH]]
        mods.update({n["modId"]: n for n in ask(QUERY, {"ids": wanted})["legacyModsByDomain"]["nodes"]})
    return mods


def fetch_status(url):
    """Returns the HTTP status of a page, or None when no server answers."""
    request = urllib.request.Request(url, headers={"User-Agent": "guide-link-checker"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return None


def link_findings(statuses):
    """Lists the links outside the Skyrim SE mods that need a look, as (kind, 0, detail).

    dead: the server says the page is gone, or no server answers. unread: the server refuses a script,
    so only a browser can tell.
    """
    out = []
    for url, status in statuses.items():
        if status is None or status in GONE:
            out.append(("dead", 0, f"{url} ({status or 'no answer'})"))
        elif status >= 400:
            out.append(("unread", 0, f"{url} ({status})"))
    return sorted(out)


def template_ids():
    """Returns {mod id: file name} for the Skyrim SE mods the templates link, such as the thanks list."""
    found = {}
    for file in sorted((guide_data.ROOT / "templates").glob("*.j2")):
        for mod_id in guide_data.SKYRIM_MOD_URL.findall(file.read_text(encoding="utf-8")):
            found.setdefault(int(mod_id), file.name)
    return found


def availability(mod_id, mod, label):
    """Returns the finding of a page the reader cannot reach, in a list, or an empty list."""
    if mod is None:
        return [("missing", mod_id, label)]
    if mod["status"] != "published":
        return [("hidden", mod_id, f"{mod['name']} is {mod['status']} ({label})")]
    return []


def name_findings(mod_id, mod, labels):
    """Returns a finding for each label that shares no word with the mod's own name. A missing mod has none."""
    if mod is None:
        return []
    wrong = [label for label in labels if words(label) and not words(label) & words(mod["name"])]
    return [("name", mod_id, f"'{label}' links to '{mod['name']}'") for label in wrong]


def words(name):
    """Returns the words that identify a mod: three characters or more, without the ones most names share."""
    return set(re.findall(r"[a-z0-9]{3,}", name.lower())) - COMMON_WORDS


def sentences(description, pattern):
    """Returns the sentences of a mod description that match the pattern, without markup.

    A short line without a final stop is a heading: it comes back joined with the lines below it,
    because the names it is about are listed there.
    """
    text = html.unescape(MARKUP.sub(" ", LIST_ITEM.sub("\n", description)))
    parts = [part for part in (" ".join(p.split()) for p in SENTENCE_END.split(text)) if part]
    out = []
    for i, part in enumerate(parts):
        if pattern.search(part):
            heading = len(part.split()) <= HEADING_WORDS and part[-1] not in ".!?"
            out.append(" / ".join(parts[i : i + 1 + LIST_LINES]) if heading else part)
    return out


def names_mod(sentence, names):
    """Tells whether a sentence names a mod, given the names the mod goes by.

    Words in parentheses are ignored. A name with a single identifying word must appear with its
    exact capitals, because many such words are also ordinary English.
    """
    found = words(sentence)
    for name in names:
        name = PARENTHESES.sub(" ", name).strip()
        wanted = words(name)
        if len(wanted) > 1 and wanted <= found:
            return True
        if len(wanted) == 1 and re.search(rf"\b{re.escape(name)}\b", sentence):
            return True
    return False


def findings(guide, mods, today):
    """Lists the problems as (kind, mod id, detail), the most serious kinds first.

    missing and hidden: the reader reaches no page. name: a link text shares no word with the mod's name,
    which happens when the id is wrong. obsolete and conflict: a sentence of the page to read, where the
    conflict names another mod of the guide. updated: the page changed after the last check. old: the
    last check is older than six months. A mod without an entry only gets the first three.
    """
    linked = guide_data.nexus_ids(guide)
    listed = [e for e in guide["entries"].values() if e.get("mod") is not None]
    checked = {e["mod"]: e["checked"] for e in listed}
    names = {i: {m["name"]} for i, m in mods.items()}
    for entry in listed:
        names.setdefault(entry["mod"], set()).add(entry["name"])
    out = []
    for mod_id, name in guide_data.named_ids(guide).items():
        if mod_id not in linked:
            out += availability(mod_id, mods.get(mod_id), name)
        out += name_findings(mod_id, mods.get(mod_id), [name])
    for mod_id, labels in linked.items():
        mod = mods.get(mod_id)
        out += availability(mod_id, mod, labels[0] if labels else "an entry with several mods")
        if mod is None:
            continue
        out += name_findings(mod_id, mod, labels)
        out += [("obsolete", mod_id, f"{mod['name']}: {s[:200]}") for s in sentences(mod["description"], OBSOLETE)]
        for sentence in sentences(mod["description"], INCOMPATIBLE):
            others = [mods[i]["name"] for i in linked if i in mods and i != mod_id and names_mod(sentence, names[i])]
            if others:
                out.append(("conflict", mod_id, f"{mod['name']} with {', '.join(others)}: {sentence[:200]}"))
        updated = datetime.date.fromisoformat(mod["updatedAt"][:10])
        if mod_id in checked and updated > checked[mod_id]:
            out.append(("updated", mod_id, f"{mod['name']} on {updated}, checked on {checked[mod_id]}"))
    for entry in guide["entries"].values():
        if (today - entry["checked"]).days > MAX_AGE_DAYS:
            out.append(("old", entry.get("mod", 0), f"{entry['name']}, checked on {entry['checked']}"))
    order = ["missing", "hidden", "name", "obsolete", "conflict", "updated", "old"]
    return sorted(out, key=lambda f: order.index(f[0]))


def main():
    """Prints the findings. Returns 1 when a link leads nowhere, because that blocks a publication."""
    guide = guide_data.load()
    ids = {*guide_data.nexus_ids(guide), *guide_data.named_ids(guide)}
    template_only = {i: name for i, name in template_ids().items() if i not in ids}
    links = guide_data.other_links(guide)
    with ThreadPoolExecutor() as pool:
        statuses = dict(zip(links, pool.map(fetch_status, links)))
    mods = fetch({*ids, *template_only})
    result = link_findings(statuses)
    for mod_id, name in template_only.items():
        result += availability(mod_id, mods.get(mod_id), name)
    result += findings(guide, {i: m for i, m in mods.items() if i in ids}, datetime.date.today())
    for kind, mod_id, detail in result:
        print(f"{kind:9} {mod_id:7} {detail}")
    print(f"{len(mods)} mods read, {len(links)} other links opened, {len(result)} findings")
    return 1 if any(kind in ("missing", "hidden", "dead") for kind, _, _ in result) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
