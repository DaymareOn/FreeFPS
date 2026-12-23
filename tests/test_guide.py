"""Tests of the data rules, the rendering and the checker, without network access."""

import configparser
import datetime
import html
import re
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build
import check
import endorsements
import guide_data
import requirements
import updates

GUIDE = """
paths: [{title: Start, ids: [%s]}]
sections: [{id: engine, title: Engine}]
tags: {undo: a, baked: b, unknown: c, needed: h, saves: d, crash: e, feature: f, files: g}
kinds: {speed: a, fix: b, tool: c}
setup: {label: a, note: "Checked on {date}."}
"""
MODS = """
defaults: {checked: 2026-01-10, kind: speed}
sections:
  engine:
    - {id: alpha, name: Alpha Lighting, mod: 11, tags: [undo], released: 2020-03, gain: big, text: "See [Beta Shadows](https://www.nexusmods.com/skyrimspecialedition/mods/22)."}
    - {id: gamma, name: Gamma, url: "https://example.org", %s}
"""


NAMES = """
names: [{name: Omega Water, short: [OW], mod: 44}]
"""


ENDORSED = "{date: 2026-06-20, mods: {skyrimspecialedition/77: {endorsements: 30, downloads: 400}}}"


UPDATED = "{date: 2026-06-20, mods: {%s}}"
MONTHS = "skyrimspecialedition/11: 2020-03, skyrimspecialedition/77: 2026-06, skyrimspecialedition/78: 2026-05"


def load_sample(ids="alpha", gamma="tags: [baked], gain: none, text: words", names=NAMES, months=MONTHS, active="gamma"):
    """Loads a guide of two entries and one other name, written to a temporary folder."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "guide.yaml").write_text(GUIDE % ids, encoding="utf-8")
        (folder / "mods.yaml").write_text(MODS % gamma, encoding="utf-8")
        (folder / "names.yaml").write_text(names, encoding="utf-8")
        (folder / "endorsements.yaml").write_text(ENDORSED, encoding="utf-8")
        (folder / "updates.yaml").write_text(UPDATED % months, encoding="utf-8")
        (folder / "setup.yaml").write_text(f"{{date: 2026-06-20, active: [{active}]}}", encoding="utf-8")
        return guide_data.load(folder)


def nexus_mod(name, description="", status="published", updated="2026-01-05T00:00:00Z"):
    """Returns a mod shaped like one node of the Nexus API answer."""
    return {"name": name, "description": description, "status": status, "updatedAt": updated}


class DataRules(unittest.TestCase):
    def test_every_broken_rule_is_reported_at_once(self):
        with self.assertRaises(guide_data.GuideError) as caught:
            load_sample("alpha, delta", "tags: [great]")
        message = str(caught.exception)
        for part in ("unknown id 'delta'", "gamma: 'text' is missing", "the tag 'great'"):
            self.assertIn(part, message)

    def test_a_check_date_that_is_not_a_date_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "'checked' is not a date"):
            load_sample(gamma="tags: [baked], gain: none, text: words, checked: soon")

    def test_a_combination_of_tags_that_breaks_a_rule_is_refused(self):
        for fields, part in (
            ("kind: speed", "needs one tag of undo, baked, unknown, needed"),
            ("tags: [crash]", "needs one tag of undo, baked, unknown, needed"),
            ("tags: [undo, baked]", "needs one tag of undo, baked, unknown, needed"),
            ("tags: [unknown, needed]", "needs one tag of undo, baked, unknown, needed"),
            ("tags: [files]", "'files' and the field 'backup' go together"),
            ("tags: [undo], backup: Copy it.", "'files' and the field 'backup' go together"),
            ("tags: [undo], released: 2026-13", "'released' is not a month"),
            ("tags: [undo], released: 2026-01-05", "'released' is not a month"),
            ("tags: [undo], mod: 7", "'released' is not a month"),
        ):
            with self.subTest(fields), self.assertRaises(guide_data.GuideError) as caught:
                load_sample(gamma=f"{fields}, text: words")
            self.assertIn(f"gamma: {part}" if part[0] != "'" else part, str(caught.exception))
            self.assertEqual(len(str(caught.exception).split("\n")), 1)

    def test_files_and_saves_and_an_empty_list_need_no_removal_tag(self):
        for fields in ("tags: []", "tags: [files], backup: Copy it.", "tags: [saves]"):
            self.assertIn("gamma", load_sample(gamma=f"{fields}, text: words")["entries"])

    def test_only_a_recent_mod_that_is_not_a_patch_shows_its_endorsements(self):
        for fields, share in (
            ("mod: 77, released: 2025-07", 7.5),
            ("mod: 77, released: 2025-06", None),
            ("mod: 77, released: 2026-05, patch: true", None),
        ):
            with self.subTest(fields):
                guide = load_sample(gamma=f"{fields}, tags: [undo], text: words")
                self.assertEqual(guide["entries"]["gamma"].get("endorsed"), share)

    def test_the_range_of_a_percentage_only_counts_the_mods_of_its_kind(self):
        shares = {"speed": (6.0, 1.0, 2.0), "fix": (3.0,), "tool": (11.0, 4.0)}
        entries = [{"kind": kind, "endorsed": share} for kind, values in shares.items() for share in values]
        entries.append({"kind": "speed"})
        self.assertEqual(guide_data.add_ranges(entries), 15)
        self.assertEqual(entries[1]["range"], {"low": 1.0, "median": 2.0, "high": 6.0})
        self.assertEqual(entries[3]["range"], {"low": 3.0, "median": 3.0, "high": 3.0})
        self.assertEqual(entries[4]["range"], {"low": 4.0, "median": 7.5, "high": 11.0})
        self.assertNotIn("range", entries[-1])

    def test_only_the_mods_of_the_setup_list_are_marked_with_its_date(self):
        guide = load_sample()
        self.assertEqual({i: e["mine"] for i, e in guide["entries"].items()}, {"alpha": False, "gamma": True})
        self.assertEqual(guide["setup"]["note"], "Checked on June 20, 2026.")
        with self.assertRaisesRegex(guide_data.GuideError, "setup.yaml: unknown id 'delta'"):
            load_sample(active="gamma, delta")

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "gamma: 'kind' is not one of speed, fix, tool"):
            load_sample(gamma="tags: [undo], text: words, kind: tools")

    def test_a_recent_mod_without_its_numbers_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "gamma: no endorsements"):
            load_sample(gamma="mod: 78, released: 2026-05, tags: [undo], text: words")

    def test_only_a_mod_with_a_file_newer_than_its_release_month_shows_an_update(self):
        for month, shown in (("2026-05", "2026-05"), ("2025-06", "2025-06"), ("2025-05", None), ("2024-12", None)):
            with self.subTest(month):
                guide = load_sample(
                    gamma="mod: 77, released: 2025-05, tags: [undo], text: words",
                    months=f"skyrimspecialedition/11: 2020-03, skyrimspecialedition/77: {month}",
                )
                self.assertEqual(guide["entries"]["gamma"].get("updated"), shown)
                self.assertNotIn("updated", guide["entries"]["alpha"])

    def test_a_mod_without_its_update_month_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "^alpha: no update month, run tools/updates.py$"):
            load_sample(months="skyrimspecialedition/77: 2026-06")

    def test_the_update_month_is_the_one_of_the_newest_current_file(self):
        march, may, july = (datetime.datetime(2023, m, 14, tzinfo=datetime.timezone.utc).timestamp() for m in (3, 5, 7))
        files = {
            5: [{"category": "MAIN", "date": march}, {"category": "OPTIONAL", "date": may}, {"category": "OLD_VERSION", "date": july}],
            6: [{"category": "UPDATE", "date": july}, {"category": "MAIN", "date": march}],
        }
        self.assertEqual(updates.newest_months(files), {5: "2023-05", 6: "2023-07"})
        with self.assertRaisesRegex(guide_data.GuideError, "no current file on Nexus: 7, 8"):
            updates.newest_months({**files, 7: [], 8: [{"category": "ARCHIVED", "date": july}]})

    def test_the_ids_to_read_are_split_by_part_of_nexus(self):
        recent = {"released": "2026-05"}
        entries = [
            {**recent, "url": guide_data.NEXUS_MOD.format(5)},
            {**recent, "url": "https://www.nexusmods.com/site/mods/6"},
            {**recent, "url": "https://example.org"},
        ]
        day = datetime.date(2026, 6, 20)
        self.assertEqual(guide_data.recent_ids(entries, day, "skyrimspecialedition"), [5])
        self.assertEqual(guide_data.recent_ids(entries, day, "site"), [6])

    def test_the_unique_downloads_are_read_and_not_the_total(self):
        self.assertEqual(endorsements.unique_downloads("7,900,400,5000\n8,20,10,30\n"), {7: 400, 8: 10})

    def test_a_tag_without_an_explanation_is_refused(self):
        with mock.patch.object(guide_data, "TAGS", (*guide_data.TAGS, "extra")):
            with self.assertRaisesRegex(guide_data.GuideError, "the tags explained in guide.yaml"):
                load_sample()

    def test_ids_come_from_entries_and_from_links_in_texts(self):
        self.assertEqual(guide_data.nexus_ids(load_sample()), {11: ["Alpha Lighting"], 22: ["Beta Shadows"]})

    def test_an_entry_given_by_the_address_of_a_skyrim_mod_counts_as_that_mod(self):
        guide = load_sample()
        guide["entries"]["gamma"]["url"] = guide_data.NEXUS_MOD.format(33)
        self.assertEqual(guide_data.nexus_ids(guide)[33], [])
        mods = {11: nexus_mod("Alpha Lighting"), 22: nexus_mod("Beta Shadows"), 44: nexus_mod("Omega Water")}
        found = [(kind, i) for kind, i, _ in check.findings(guide, mods, datetime.date(2026, 2, 1))]
        self.assertEqual(found, [("missing", 33)])

    def test_other_links_leave_out_the_skyrim_mods(self):
        self.assertEqual(guide_data.other_links(load_sample()), ["https://example.org"])


    def test_a_name_without_a_link_or_used_twice_is_refused(self):
        with self.assertRaises(guide_data.GuideError) as caught:
            load_sample(names="names: [{name: Gamma, mod: 5}, {name: Sigma}]")
        self.assertEqual(str(caught.exception).split("\n"), ["Gamma: the name is used twice", "Sigma: 'mod' or 'url' is missing"])


class Names(unittest.TestCase):
    URLS = {"Open Papyrus": "https://o.org", "Open Papyrus Profiler": "https://p.org", "UOSC": "https://u.org"}

    def link(self, node):
        """Links the names of URLS in a node."""
        return guide_data.link_names(node, self.URLS, guide_data.name_pattern(self.URLS))

    def test_the_longest_name_wins(self):
        self.assertEqual(self.link("Open Papyrus Profiler, UOSC's"), "[Open Papyrus Profiler](https://p.org), [UOSC](https://u.org)'s")

    def test_file_names_longer_words_and_existing_links_are_left_alone(self):
        for text in ("UOSC.esl", "myUOSC", "UOSCs", "[the UOSC page](https://x.org/UOSC)"):
            self.assertEqual(self.link(text), text)

    def test_a_name_at_the_end_of_a_sentence_is_linked(self):
        self.assertEqual(self.link({"a": ["Use UOSC."], "b": 3}), {"a": ["Use [UOSC](https://u.org)."], "b": 3})

    GLUED = re.compile(r"[\w.,;:]\[[^\]]+\]\(https?://|\]\(https?://[^)\s]+\)\w")

    def test_a_space_separates_each_link_from_the_words_around_it(self):
        for text in ("give it[A](https://a.org)", "[A](https://a.org)is"):
            self.assertRegex(text, self.GLUED)
        for name, text in build.render_wiki(build.read_guide()).items():
            self.assertEqual(self.GLUED.findall(text), [], name)

    def test_no_known_name_is_shown_without_a_link(self):
        """Removes the links and what the reader never sees from each output, then looks for a name left over."""
        guide = build.read_guide()
        pattern = guide_data.name_pattern(guide_data.name_urls(guide))
        page = build.render(guide, "guide.html.j2")
        self.assertIn(f'<h1><a href="{guide["nexus_page"]}">Free FPS</a></h1>', page)
        self.assertIn(">Goat&#39;s FPS Helper</a><small>", page)
        page = re.sub(r"<head>.*?</head>|<a [^>]*>.*?</a>|<[^>]+>", " ", page, flags=re.S)
        texts = {"pdf": html.unescape(page), "changelog": (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")}
        description = build.render(guide, "nexus-page.bbcode.j2")
        texts["description"] = re.sub(r"\[url=[^\]]*\].*?\[/url\]", " ", description)
        # The page of this mod is deleted, so its name has no link.
        texts["description"] = texts["description"].replace("MO2 and CPU Affinity", "")
        texts.update(build.render_wiki(guide))
        for name, text in texts.items():
            self.assertGreater(len(text), 100, name)
            self.assertEqual([m[3] for m in pattern.finditer(text) if m[3]], [], name)


class Rendering(unittest.TestCase):
    def test_only_the_facts_an_entry_has_are_shown(self):
        self.assertEqual(build.facts({"text": "x", "versions": "1.7", "gain": "big"}), [("Gain", "big"), ("Versions", "1.7")])

    def test_the_month_follows_the_tags(self):
        tags = {"undo": {"label": "Easy"}, "crash": {"label": "Crashes"}}
        entry = {"tags": ["undo", "crash"], "released": "2026-12"}
        self.assertEqual(build.labels(entry, tags), [("undo", "Easy"), ("crash", "Crashes"), ("month", "December 2026")])
        entry = {"tags": ["undo"], "released": "2021-03", "updated": "2023-04"}
        self.assertEqual(build.labels(entry, tags), [("undo", "Easy"), ("month", "March 2021, updated April 2023")])
        self.assertEqual(build.labels({"tags": ["undo"]}, tags), [("undo", "Easy")])

    def test_the_pdf_draws_each_percentage_in_the_range_of_its_kind(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        drawn = 0
        for entry in guide["entries"].values():
            card = page.split(f'<article class="card" id="{entry["id"]}">')[1].split("</article>")[0]
            self.assertEqual(card.count('class="gauge"'), int("endorsed" in entry), entry["id"])
            if "endorsed" not in entry:
                continue
            drawn += 1
            place = {name: float(value) for name, value in re.findall(r'<i class="(\w+)" style="left:([\d.]+)%', card)}
            width = float(re.search(r'class="line" style="left:[\d.]+%;width:([\d.]+)%', card)[1])
            for name, value in (("line", "low"), ("median", "median")):
                self.assertAlmostEqual(place[name] * guide["share_scale"] / 100, entry["range"][value])
            self.assertAlmostEqual((place["line"] + width) * guide["share_scale"] / 100, entry["range"]["high"])
            self.assertAlmostEqual(place["notch"] * guide["share_scale"] / 100, entry["endorsed"])
            words = html.unescape(re.sub(r"<[^>]+>", " ", card))
            for share in (entry["endorsed"], entry["range"]["low"], entry["range"]["high"]):
                self.assertIn(f"{share:.1f}%", words)
        self.assertGreater(drawn, 10)

    def test_the_outputs_without_a_drawing_say_the_range_in_words(self):
        entry = {"kind": "fix", "endorsed": 2.449, "range": {"low": 2.35, "median": 2.6, "high": 3.84}}
        self.assertEqual(build.endorsements(entry, {"fix": "fixes"}), "2.4% endorsed (fixes: 2.4% to 3.8%, median 2.6%)")

    def test_the_pdf_and_the_wiki_show_the_labels_of_each_entry_and_explain_each_label(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        wiki = build.render_wiki(guide)
        whole = "\n".join(wiki.values())
        for entry in guide["entries"].values():
            shown = build.labels(entry, guide["tags"])
            card = page.split(f'<article class="card" id="{entry["id"]}">')[1].split("</article>")[0]
            self.assertEqual(re.findall(r'<span class="tag (\w+)">([^<]+)</span>', card), shown)
            words = [text for _, text in shown] + ([build.endorsements(entry, guide["kinds"])] if "endorsed" in entry else [])
            words += [guide["setup"]["label"]] if entry["mine"] else []
            self.assertEqual(card.count('<svg class="mine"'), int(entry["mine"]), entry["id"])
            line = " · ".join(f"*{text}*" for text in words)
            self.assertIn(f"### [{entry['name']}]({entry['url']})\n{line}\n\n", whole)
        css = (ROOT / "templates/guide.css").read_text(encoding="utf-8")
        for tag, texts in guide["tags"].items():
            self.assertRegex(css, rf"\.{tag}\b")
            self.assertIn(f"*{texts['label']}*: {texts['meaning']}", wiki["Home.md"])
            self.assertIn(build.to_html(texts["meaning"]), page)

    def test_html_escapes_the_text_around_links_and_bold(self):
        self.assertEqual(
            build.to_html("a < b & [A](https://a.org) **c**"),
            'a &lt; b &amp; <a href="https://a.org">A</a> <strong>c</strong>',
        )

    def test_the_pdf_shows_every_entry_and_its_links_have_a_target(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        for entry in guide["entries"].values():
            self.assertIn(f'<article class="card" id="{entry["id"]}">', page)
            for label, value in build.facts(entry):
                self.assertIn(f"<b>{label}</b><span>{build.to_html(value)}</span></p>", page)
        targets = set(re.findall(r'href="#([^"]+)"', page))
        self.assertEqual(targets - set(re.findall(r'id="([^"]+)"', page)), set())
        self.assertNotIn("](http", page)

    def test_each_quick_start_card_shows_its_number_and_title_once(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        cards = re.findall(r'<h3><span class="num">(\d+)</span>(.*?)</h3>', page)
        expected = [(str(number), str(build.escape(path["title"]))) for number, path in enumerate(guide["paths"], 1)]
        self.assertGreater(len(expected), 4)
        self.assertEqual(sorted(cards), expected)

    def test_the_nexus_description_presents_the_guide_without_its_entries(self):
        guide = build.read_guide()
        text = build.render(guide, "nexus-page.bbcode.j2")
        self.assertIn(f"[url={guide['repository']}/wiki]", text)
        self.assertEqual(re.findall(r"Version (\S+) is a complete rewrite", text), ["2.0"])
        for entry in guide["entries"].values():
            self.assertNotIn(entry["text"], text)
        for tag in ("b", "u", "url", "img", "size", "center"):
            opened = len(re.findall(rf"\[{tag}(?:=[^\]]*)?\]", text))
            self.assertGreater(opened, 0, tag)
            self.assertEqual(opened, text.count(f"[/{tag}]"), tag)

    def test_the_wiki_shows_every_entry_and_its_links_lead_to_a_page_and_an_entry(self):
        guide = build.read_guide()
        files = build.render_wiki(guide)
        whole = "\n".join(files.values())
        for entry in guide["entries"].values():
            self.assertIn(f"### [{entry['name']}]({entry['url']})", whole)
        links = re.findall(re.escape(guide["repository"]) + r"/wiki/([^)#]+)(?:#([^)]+))?\)", whole)
        self.assertGreater(len(links), len(guide["sections"]))
        for name, anchor in links:
            self.assertIn(f"{name}.md", files)
            if anchor:
                self.assertIn(f'<a id="{anchor}"></a>', files[f"{name}.md"])

    def test_the_pdf_and_the_wiki_show_each_row_of_a_section_table_whole(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        wiki = build.render_wiki(guide)
        tables = [(section["title"], section["table"]) for section in guide["sections"] if "table" in section]
        self.assertGreater(len(tables), 0)
        for title, table in tables:
            for row in [table["columns"], *table["rows"]]:
                self.assertEqual(len(row), len(table["columns"]))
                self.assertIn("| " + " | ".join(row) + " |\n", wiki[f"{build.file_name(title)}.md"])
            for row in table["rows"]:
                self.assertIn("<tr>" + "".join(f"<td>{build.to_html(cell)}</td>" for cell in row) + "</tr>", page)

    def test_a_page_that_no_longer_exists_leaves_the_wiki_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "Old-title.md"
            old.write_text("old", encoding="utf-8")
            build.write_wiki(build.read_guide(), Path(folder))
            self.assertFalse(old.exists())
            self.assertTrue((Path(folder) / "Home.md").is_file())


class NexusPage(unittest.TestCase):
    CHANGELOG = "# Changelog\n\n## 2.1\n\n- Newer.\n\n## 2.0\n\n- See [A](https://a.org).\n- Second.\n\n## 1.0\n\n- Older.\n"

    def texts(self, summary="Short", version="2.0"):
        """Returns the plain texts of the page for a small guide."""
        return build.nexus_texts({"version": version, "nexus": {"summary": summary}}, self.CHANGELOG)

    def test_the_changelog_has_the_changes_of_one_version_without_link_codes(self):
        self.assertEqual(self.texts()["changelog"], "See A.\nSecond.\n")
        with self.assertRaisesRegex(guide_data.GuideError, "no change for the version 3.0"):
            self.texts(version="3.0")

    def test_a_summary_longer_than_nexus_accepts_is_refused(self):
        self.assertEqual(self.texts("x" * 350)["summary"], "x" * 350 + "\n")
        with self.assertRaisesRegex(guide_data.GuideError, "351 characters"):
            self.texts("x" * 351)

    def test_the_requirements_are_every_mentioned_mod_without_the_guide_itself(self):
        guide = {**load_sample(), "nexus_page": guide_data.NEXUS_MOD.format(22), "nexus": {"not_mods": []}}
        ids = requirements.mentioned_ids(guide)
        self.assertLessEqual({11, 57339}, ids)
        self.assertNotIn(22, ids)
        self.assertEqual(requirements.outside_mods(guide), {"https://example.org": (None, "Gamma")})
        guide["nexus"]["not_mods"] = ["Gamma"]
        self.assertEqual(requirements.outside_mods(guide), {})

    def test_the_written_list_holds_the_mods_that_only_a_text_names(self):
        """Runs the tool on the real guide, with every mod open on Nexus and an empty list on the page."""
        with tempfile.TemporaryDirectory() as folder:
            with (
                mock.patch.object(check, "fetch", side_effect=lambda ids: {i: nexus_mod(f"Mod {i}") for i in ids}),
                mock.patch.object(requirements, "read_live", return_value={}),
                mock.patch.object(requirements, "OUTPUT", Path(folder)),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(requirements.main(), 0)
            [file] = Path(folder).iterdir()
            rows = [line.split("\t") for line in file.read_text(encoding="utf-8").splitlines()]
        ids = {row[1] for row in rows}
        entries = {str(e["mod"]) for e in guide_data.load()["entries"].values() if e.get("mod") is not None}
        self.assertLessEqual(entries | {"77779", "3038"}, ids)
        self.assertNotIn("51229", ids)

    def test_each_name_that_is_no_mod_exists_in_the_guide(self):
        guide = guide_data.load()
        known = {item["name"] for item in [*guide["entries"].values(), *guide["names"]]}
        self.assertEqual(set(guide["nexus"]["not_mods"]) - known, set())

    def test_each_link_outside_the_skyrim_mods_is_a_requirement_or_a_known_page(self):
        """A mod linked by hand in a text must also be in names.yaml, or the requirements would miss it."""
        pages = re.compile(r"patreon\.com/|reddit\.com/|raw\.githubusercontent\.com/|slp-community\.github\.io/|/profile/|/users/")
        guide = build.read_guide()
        known = {item["url"] for item in [*guide["entries"].values(), *guide["names"]]}
        missed = [url for url in guide_data.other_links(guide) if url not in known and not pages.search(url)]
        self.assertEqual(missed, [])

    def test_no_link_goes_to_a_single_version(self):
        """A post or a release about one version is out of date at the next one."""
        single = re.compile(r"patreon\.com/.*\bposts/|/releases/tag/")
        self.assertRegex("https://www.patreon.com/someone/posts/a-mod-1", single)
        self.assertRegex("https://www.patreon.com/posts/a-mod-1", single)
        self.assertEqual([url for url in guide_data.other_links(build.read_guide()) if single.search(url)], [])

    def test_the_comparison_tells_what_to_remove_add_and_keep(self):
        wanted = {"a": (1, "Alpha"), "c": (None, "Gamma")}
        live = {"b": (2, "Beta"), "c": (None, "Old name of Gamma")}
        expected = [("remove", 2, "Beta", "b"), ("add", 1, "Alpha", "a"), ("keep", None, "Gamma", "c")]
        self.assertEqual(requirements.compare(wanted, live), expected)

    def test_the_live_list_is_read_to_its_end_and_a_short_answer_is_refused(self):
        def node(i, external=False):
            return {"modId": str(i), "modName": f"M{i}", "url": "https://x.org" if external else "", "externalRequirement": external}

        def answers(total, *pages):
            found = [{"totalCount": total, "nodes": page} for page in pages]
            return [{"legacyModsByDomain": {"nodes": [{"modRequirements": {"nexusRequirements": a}}]}} for a in found]

        with mock.patch.object(check, "ask", side_effect=answers(3, [node(1), node(2)], [node(0, True)])) as ask:
            live = requirements.read_live(51229)
        self.assertEqual([call.args[1]["offset"] for call in ask.call_args_list], [0, 2])
        self.assertEqual(live[guide_data.NEXUS_MOD.format(2)], (2, "M2"))
        self.assertEqual(live["https://x.org"], (None, "M0"))
        with mock.patch.object(check, "ask", side_effect=answers(3, [node(1)], [])):
            with self.assertRaisesRegex(RuntimeError, "1 requirements out of 3"):
                requirements.read_live(51229)


class AgentFiles(unittest.TestCase):
    def test_the_files_at_the_root_match_the_data(self):
        for name, text in build.render_llms(build.read_guide()).items():
            self.assertEqual((ROOT / name).read_text(encoding="utf-8"), text, f"{name}: run tools/build.py")

    def test_the_summary_links_every_page_of_the_wiki_and_the_whole_guide(self):
        guide = build.read_guide()
        summary = build.render_llms(guide)["llms.txt"]
        self.assertRegex(summary, r"\A# Free FPS\n\n> \w")
        linked = set(re.findall(r"\(https://raw\.githubusercontent\.com/wiki/DaymareOn/FreeFPS/([^)]+)\)", summary))
        self.assertEqual(linked, set(build.render_wiki(guide)) - {"Home.md", "_Sidebar.md"})
        self.assertIn("(https://raw.githubusercontent.com/DaymareOn/FreeFPS/main/llms-full.txt)", summary)

    def test_both_files_start_with_the_advice_for_the_agent(self):
        guide = build.read_guide()
        advice = build.render(guide, "llms-advice.md.j2")
        self.assertIn(guide["conflicts_title"], advice)
        for name, text in build.render_llms(guide).items():
            self.assertIn(advice, text, name)
            self.assertLess(text.index(advice), 1000, name)

    def test_the_pdf_and_the_wiki_give_the_player_both_files(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        wiki = build.render_wiki(guide)[f"{build.file_name(guide['assistant_title'])}.md"]
        for name in build.render_llms(guide):
            address = f"https://raw.githubusercontent.com/DaymareOn/FreeFPS/main/{name}"
            self.assertIn(f'<a href="{address}">{name}</a>', page)
            self.assertIn(f"[{name}]({address})", wiki)

    def test_the_whole_guide_holds_every_entry_and_incompatibility(self):
        guide = build.read_guide()
        whole = build.render_llms(guide)["llms-full.txt"]
        for text in [e["text"] for e in guide["entries"].values()] + [c["effect"] for c in guide["conflicts"]]:
            self.assertIn(text, whole)


class Changes(unittest.TestCase):
    def sample(self, updated):
        """Marks a guide of three entries, of which a and b were published, with one old and one new incompatibility."""
        guide = {
            "entries": {i: {"id": i} for i in ("a", "b", "c")},
            "conflicts": [{"mods": "a + b"}, {"mods": "a + c"}],
            "changes": {"updated": updated},
        }
        build.add_changes(guide, {"a", "b", "gone"}, {"a + b"})
        return guide

    def test_an_entry_is_new_updated_or_unmarked(self):
        guide = self.sample({"b": "text"})
        self.assertEqual({i: e.get("mark") for i, e in guide["entries"].items()}, {"a": None, "b": "Updated", "c": "New"})
        self.assertEqual(guide["changes"]["conflicts"], [{"mods": "a + c"}])

    def test_a_sentence_about_an_entry_that_no_card_can_mark_is_refused(self):
        for wrong in ("c", "gone", "unknown"):
            with self.assertRaisesRegex(guide_data.GuideError, wrong):
                self.sample({wrong: "text"})

    def test_a_version_that_was_never_published_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "0.0-none"):
            build.published_data("0.0-none", "mods.yaml")

    def test_the_page_of_changes_names_exactly_the_marked_cards(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        changes = page.split('<section class="sheet" id="changes">')[1].split("</section>")[0]
        marked = {"New": set(), "Updated": set()}
        for card_id, mark in re.findall(r'<article class="card" id="([^"]+)">\s*<h3><span class="mark">(\w+)</span>', page):
            marked[mark].add(card_id)
        self.assertEqual(marked["Updated"], set(guide["changes"]["updated"]))
        self.assertEqual(marked["New"] | marked["Updated"], set(re.findall(r'href="#([^"]+)"', changes)))
        for conflict in guide["changes"]["conflicts"]:
            self.assertIn(str(build.to_html(conflict["effect"])), changes)


class Wording(unittest.TestCase):
    # Vague praise, the author's knowledge or tastes, orders, and advice the player cannot act on.
    REFUSED = re.compile(
        r"\b(?:run|runs|perform) (?:a lot )?better|everything I know|I (?:don't|do not|couldn't) (?:know|find)|not for me"
        r"|\bessential(?:s|ly)?\b|\bmust-have\b|\bmost common\b|of course|obviously|go play|try a few|try and see"
        r"|go slowly|please don't|you (?:probably|already) know|if that's your thing|good evening|at a glance|quick paths?|to know about"
        r"|\btak(?:es?|ing) (?:the|its|their) place|\bone (?:crash logger |of (?:them|the two) )?is enough|\bdon't need both",
        re.I,
    )

    def test_each_refused_wording_is_found(self):
        for text in ("Skyrim can run a lot better", "everything I know of", "try a few things", "go play now", "the essentials", "Go slowly", "It takes the place of a mod", "One crash logger is enough", "so one of them is enough", "so you don't need both"):
            self.assertRegex(text, self.REFUSED)

    def test_the_texts_the_player_reads_have_no_refused_wording(self):
        """Reads the guide and the texts of the Nexus page in the form the player gets."""
        guide = build.read_guide()
        texts = {name: build.render(guide, name) for name in ("nexus-page.bbcode.j2", "guide.html.j2")}
        texts.update(guide["nexus"])
        del texts["not_mods"]
        texts.update(build.render_wiki(guide))
        texts.update(build.render_llms(guide))
        texts["CHANGELOG.md"] = (guide_data.ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertGreater(len(texts), 3)
        for name, text in texts.items():
            self.assertEqual(self.REFUSED.findall(text), [], name)

    VERBS = (
        r"(?:add|avoid|back up|check|choose|combine|compare|connect|copy|delete|do not|don't|expect|go back|install|keep|leave|load|pick|put|read"
        r"|remove|run|search|set|skip|stop|take|test|try|turn|uninstall|use|work on)\b"
    )
    # Three places of an order: at the start of a sentence, after a condition, and after "so" or "and".
    ORDER = re.compile(
        rf"^(?:Then |Always |Never |First, )?{VERBS}"
        rf"|^(?:If|When|With|Without|For|On|In|Since|Except|After|Before|Otherwise)\b.*?, {VERBS}"
        rf"|, (?:so|then) {VERBS}",
        re.I,
    )
    JOINED_ORDER = re.compile(rf", (?:and|or|but) {VERBS}", re.I)

    def orders(self, text):
        """Returns the sentences of a text that order the player to do something.

        A sentence that starts with its purpose ("To install it, ...") holds steps, so it is no order. After "can" or "lets",
        a verb behind "and" is something that the mod or the player is able to do.
        """
        plain = re.sub(r"\]\([^)]*\)|\*\*", "", text)
        return [
            sentence
            for sentence in re.split(r"(?<=[.!?:])\s+", plain)
            if not sentence.startswith("To ")
            and (self.ORDER.search(sentence) or (self.JOINED_ORDER.search(sentence) and not re.search(r"\b(?:can|lets)\b", sentence)))
        ]

    def test_an_order_is_told_from_a_fact_an_option_or_steps(self):
        for text in (
            "Take it for VR.", "It crashes. Don't use it.", "It's untested, so turn it off.", "**It breaks saves.** Remove it.",
            "Works with ENB: choose one.", "It changes your saves, and keep backups.", "If you play in VR, take the other one.",
            "See [this page](https://a.org/b.c). Never remove it.",
            "It can remove mods, so connect one you trust.", "If you have both, load this one last.", "If a mod is slow, search Nexus for it.",
        ):
            self.assertEqual(len(self.orders(text)), 1, text)
        for text in (
            "You can turn it off.", "For VR, there's another file.", "To install it, close MO2, then put the files in their place.",
            "It can list your mods, read the logs, and run a tool.", "Its settings add FPS.", "Without it, objects disappear.",
            "[Remove Loading Fade to Black](https://a.org) shortens it.",
        ):
            self.assertEqual(self.orders(text), [], text)

    def test_the_guide_gives_facts_and_options_and_no_orders(self):
        """Reads each text of the guide with its links, so that a mod whose name starts with a verb is no order."""
        guide = build.read_guide()
        texts = [entry[key] for entry in guide["entries"].values() for key in build.LINKED_ENTRY_KEYS if key in entry]
        texts += [*guide["changes"]["updated"].values(), *guide["changes"]["general"], *guide["intro"], *guide["modders"]]
        texts += [tag["meaning"] for tag in guide["tags"].values()] + [conflict["effect"] for conflict in guide["conflicts"]]
        texts += [path[key] for path in guide["paths"] for key in ("title", "hint") if key in path]
        texts += [text for section in guide["sections"] for text in [section["summary"], *section["text"]]]
        texts += [cell for section in guide["sections"] if "table" in section for row in section["table"]["rows"] for cell in row]
        texts += [item["text"] for item in [*guide["assistant"], *guide["files"]]]
        self.assertGreater(len(texts), 300)
        self.assertEqual([sentence for text in texts for sentence in self.orders(text)], [])


class Checker(unittest.TestCase):
    def kinds(self, mods, today=datetime.date(2026, 2, 1)):
        """Returns the (kind, id) pairs the checker reports for the sample guide, whose other name is healthy."""
        mods = {44: nexus_mod("Omega Water"), **mods}
        return [(kind, i) for kind, i, _ in check.findings(load_sample(), mods, today)]

    def test_a_healthy_guide_has_no_finding(self):
        self.assertEqual(self.kinds({11: nexus_mod("Alpha Lighting"), 22: nexus_mod("Beta Shadows")}), [])

    def test_a_name_without_an_entry_is_checked_for_its_page_and_its_name_only(self):
        healthy = {11: nexus_mod("Alpha Lighting"), 22: nexus_mod("Beta Shadows")}
        for mod, expected in (
            (nexus_mod("Omega Water", status="hidden"), [("hidden", 44)]),
            (nexus_mod("Better Cats"), [("name", 44)]),
            (nexus_mod("Omega Water", "This is obsolete."), []),
        ):
            self.assertEqual(self.kinds({**healthy, 44: mod}), expected)
        found = check.findings(load_sample(), healthy, datetime.date(2026, 2, 1))
        self.assertEqual([(kind, i) for kind, i, _ in found], [("missing", 44)])

    def test_dead_links_come_first(self):
        mods = {11: nexus_mod("Alpha Lighting", "This is obsolete.", status="hidden")}
        self.assertEqual(self.kinds(mods), [("missing", 22), ("hidden", 11), ("obsolete", 11)])

    def test_the_links_of_the_templates_are_read(self):
        self.assertEqual(check.template_ids()[57339], "nexus-page.bbcode.j2")

    def test_a_link_to_another_mod_is_reported(self):
        mods = {11: nexus_mod("Alpha Lighting"), 22: nexus_mod("Better Cats")}
        self.assertEqual(self.kinds(mods), [("name", 22)])

    def test_a_conflict_needs_another_mod_of_the_guide(self):
        text = "Incompatible with Beta<br />Shadows. Incompatible with Omega Water."
        self.assertEqual(self.kinds({11: nexus_mod("Alpha Lighting", text), 22: nexus_mod("Beta Shadows")}), [("conflict", 11)])

    def test_a_conflict_listed_under_a_heading_is_reported(self):
        text = "Incompatible mods<br />\n[*]Omega Water\n[*]Beta Shadows (old)"
        mods = {11: nexus_mod("Alpha Lighting", text), 22: nexus_mod("Beta Shadows (skse64 plugin)")}
        self.assertEqual(self.kinds(mods), [("conflict", 11)])

    def test_a_one_word_name_counts_only_with_its_capitals(self):
        self.assertTrue(check.names_mod("Not compatible with VRAMr.", {"VRAMr"}))
        self.assertFalse(check.names_mod("It is of paramount importance, incompatible.", {"Paramount"}))

    def test_dead_links_are_told_apart_from_refused_ones(self):
        statuses = {"https://a.org": 200, "https://b.org": 404, "https://c.org": None, "https://d.org": 403}
        self.assertEqual(
            [(kind, detail.split()[0]) for kind, _, detail in check.link_findings(statuses)],
            [("dead", "https://b.org"), ("dead", "https://c.org"), ("unread", "https://d.org")],
        )

    def test_a_page_changed_after_the_check_and_an_old_check(self):
        mods = {11: nexus_mod("Alpha Lighting", updated="2026-01-11T00:00:00Z"), 22: nexus_mod("Beta Shadows")}
        self.assertEqual(self.kinds(mods), [("updated", 11)])
        late = self.kinds(mods, today=datetime.date(2026, 7, 13))
        self.assertEqual(late, [("updated", 11), ("old", 11), ("old", 0)])


class Settings(unittest.TestCase):
    def test_shipped_files_hold_the_changes_the_guide_announces(self):
        text = (ROOT / "settings/SKSE/Plugins/EngineFixes.toml").read_text(encoding="utf-8")
        values = {k: v for section in tomllib.loads(text).values() for k, v in section.items()}
        expected = {
            "bCleanSKSECoSaves": True,
            "bRegularQuicksaves": True,
            "fSleepWaitTimeModifier": 0.05,
            "bPrecomputedPathHasErrors": True,
        }
        self.assertEqual({k: values.get(k) for k in expected}, expected)
        self.assertLessEqual({"bOverrideRenderPassCache", "bAnimationLoadSignedCrash"}, set(values))
        tweaks = (ROOT / "settings/SKSE/Plugins/po3_Tweaks.ini").read_text(encoding="utf-8-sig")
        options = dict(re.findall(r"(?m)^([^;\[\s].*?) = (.*)$", tweaks))
        self.assertEqual([name for name in options if not re.fullmatch(r"[bfis][A-Z]\w+", name)], [])
        experimental = tweaks[tweaks.index("[Experimental]"):]
        self.assertEqual(
            set(re.findall(r"(?m)^(\w+) = true$", experimental)),
            {"bFastRandomInt", "bFastRandomFloat", "bCleanOrphanedActiveEffects"},
        )
        self.assertNotIn(" = true", tweaks[tweaks.index("[Tweaks]"):tweaks.index("[Experimental]")])

    def test_the_archive_keeps_the_layout_of_the_settings_and_the_guide_describes_each_file(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "guide.pdf"
            pdf.write_bytes(b"pdf")
            build.write_archive(Path(folder) / "a.zip", [pdf, ROOT / "llms-full.txt"], ROOT / "settings")
            with zipfile.ZipFile(Path(folder) / "a.zip") as z:
                names = z.namelist()
        self.assertIn("llms-full.txt", names)
        self.assertIn("SKSE/Plugins/EngineFixes.toml", names)
        self.assertEqual({n for n in names if n.startswith("SKSE")} | {"guide.pdf", "llms-full.txt"}, set(names))
        described = {f["name"] for f in guide_data.load()["files"]}
        self.assertLessEqual({n.rsplit("/", 1)[-1] for n in names} - {"guide.pdf"}, described)

    def test_the_display_tweaks_file_is_whole_and_holds_the_announced_values(self):
        parser = configparser.ConfigParser(inline_comment_prefixes=None)
        parser.optionxform = str
        parser.read_string((ROOT / "settings/SKSE/Plugins/SSEDisplayTweaks.ini").read_text(encoding="utf-8"))
        expected = {"Fullscreen": "false", "Borderless": "true", "EnableVSync": "false", "EnableTearing": "true", "FramerateLimit": "140"}
        self.assertEqual({key: parser["Render"].get(key) for key in expected}, expected)
        self.assertLessEqual({"Main", "Render", "HAVOK", "Controls", "Window", "Papyrus", "Miscellaneous", "OSD"}, set(parser.sections()))
        [text] = [file["text"] for file in guide_data.load()["files"] if file["name"] == "SSEDisplayTweaks.ini"]
        for key in expected:
            self.assertIn(key, text)


if __name__ == "__main__":
    unittest.main()
