"""Compares the requirements list of the Nexus page with the mods the guide mentions, and writes what to remove and add.

It only reads Nexus: the list itself is edited by hand on the page.
"""

import csv
import sys

import build
import check
import guide_data

LIVE_QUERY = """query($ids:[CompositeDomainWithIdInput!]!, $offset:Int!){ legacyModsByDomain(ids:$ids){
nodes { modRequirements { nexusRequirements(count:50, offset:$offset) { totalCount
nodes { modId modName url externalRequirement } } } } } }"""
OUTPUT = guide_data.ROOT / "dist"
COLUMNS = ("action", "mod id", "name", "address", "note")


def read_live(own_id):
    """Returns {address: (mod id or None, name)} for the requirements the Nexus page has now, read page by page.

    Raises RuntimeError when Nexus gives fewer requirements than it announces, because an incomplete
    list would hide some that must be removed.
    """
    live = {}
    count = 0
    while True:
        ids = [{"gameDomain": "skyrimspecialedition", "modId": own_id}]
        data = check.ask(LIVE_QUERY, {"ids": ids, "offset": count})
        answer = data["legacyModsByDomain"]["nodes"][0]["modRequirements"]["nexusRequirements"]
        for node in answer["nodes"]:
            mod_id = None if node["externalRequirement"] else int(node["modId"])
            address = node["url"] if mod_id is None else guide_data.NEXUS_MOD.format(mod_id)
            live[address] = (mod_id, node["modName"])
        count += len(answer["nodes"])
        if count >= answer["totalCount"]:
            return live
        if not answer["nodes"]:
            raise RuntimeError(f"Nexus gave {count} requirements out of {answer['totalCount']}")


def mentioned_ids(guide):
    """Returns the ids of the Skyrim SE mods that the entries, the texts or the templates link, without the guide itself.

    The guide must come from build.read_guide, which links the names written in the texts: without these
    links, the mods that have no entry of their own would be left out.
    """
    own_id = int(guide_data.SKYRIM_MOD_URL.search(guide["nexus_page"])[1])
    return ({*guide_data.nexus_ids(guide), *check.template_ids()}) - {own_id}


def outside_mods(guide):
    """Returns {address: (None, name)} for the mods and programs that have no Skyrim SE page on Nexus.

    The settings and services that guide["nexus"]["not_mods"] names are left out.
    """
    items = [*guide["entries"].values(), *guide["names"]]
    return {
        item["url"]: (None, item["name"])
        for item in items
        if not guide_data.SKYRIM_MOD_URL.search(item["url"]) and item["name"] not in guide["nexus"]["not_mods"]
    }


def compare(wanted, live):
    """Returns the rows (action, mod id, name, address): what to remove first, then what to add, then what stays."""
    rows = [("remove", *live[a], a) for a in live if a not in wanted]
    rows += [("add", *wanted[a], a) for a in wanted if a not in live]
    rows += [("keep", *wanted[a], a) for a in wanted if a in live]
    order = ("remove", "add", "keep")
    return sorted(rows, key=lambda row: (order.index(row[0]), row[2].casefold()))


def main():
    """Writes the list into dist. Returns 1, without writing, when the guide mentions a mod that players cannot open."""
    guide = build.read_guide()
    ids = mentioned_ids(guide)
    mods = check.fetch(ids)
    closed = [finding for i in sorted(ids) for finding in check.availability(i, mods.get(i), "mentioned in the guide")]
    if closed:
        print(*closed, sep="\n", file=sys.stderr)
        return 1
    wanted = {guide_data.NEXUS_MOD.format(i): (i, mods[i]["name"]) for i in ids}
    wanted.update(outside_mods(guide))
    own_id = int(guide_data.SKYRIM_MOD_URL.search(guide["nexus_page"])[1])
    rows = compare(wanted, read_live(own_id))
    path = OUTPUT / f"Free FPS {guide['version']} - Nexus requirements.tsv"
    path.parent.mkdir(exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerow(COLUMNS)
        for action, mod_id, name, address in rows:
            note = "" if action == "remove" else guide["nexus"]["requirement_note"]
            writer.writerow((action, "" if mod_id is None else mod_id, name, address, note))
    actions = [row[0] for row in rows]
    print(path, *(f"{action}: {actions.count(action)}" for action in ("remove", "add", "keep")), sep="\n")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
