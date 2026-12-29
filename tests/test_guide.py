"""Tests of the data rules, the rendering and the checker, without network access."""

import configparser
import datetime
import html
import re
import struct
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build
import check
import endorsements
import guide_data
import pages as pages_tool
import plugins
import requirements
import updates

GUIDE = """
paths: [{title: Start, ids: [%s]}]
sections: [{id: engine, title: Engine%s}]
labels: {needed: a, saves: b, files: c}
circle:
  examples: [alpha]
  slices:
    stability: {states: {good: a, bad: b, unknown: c}}
    effects: {states: {good: a, bad: b, unknown: c}}
    removal: {states: {good: a, warn: b, changed: c, unknown: d, none: e}}
    tests: {states: {good: a, bad: b, unknown: c, none: d}}
    source: {states: {good: a, bad: b, unknown: c, none: d}}
    plugins: {states: {good: a, bad: b, unknown: c, none: d}}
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


CIRCLE = "{reports: {}, source: {good: [alpha], none: [gamma]}, tests: {bad: [alpha], none: [gamma]}, plugins: {none: [alpha], good: [gamma]}}"


SETUP = '{date: 2026-06-20, title: t, intro: ["On {date}."], groups: [{title: a, ids: [%s], text: b}, {title: c, ids: [], text: d}]}'


UPDATED = "{date: 2026-06-20, mods: {%s}}"
MONTHS = "skyrimspecialedition/11: 2020-03, skyrimspecialedition/77: 2026-06, skyrimspecialedition/78: 2026-05"


def load_sample(ids="alpha", gamma="tags: [baked], gain: none, text: words", names=NAMES, months=MONTHS, active="gamma", circle=CIRCLE, table="", addons="addons: []"):
    """Loads a guide of two entries and one other name, written to a temporary folder."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "guide.yaml").write_text(GUIDE % (ids, table), encoding="utf-8")
        (folder / "mods.yaml").write_text(MODS % gamma, encoding="utf-8")
        (folder / "names.yaml").write_text(names, encoding="utf-8")
        (folder / "endorsements.yaml").write_text(ENDORSED, encoding="utf-8")
        (folder / "updates.yaml").write_text(UPDATED % months, encoding="utf-8")
        (folder / "circle.yaml").write_text(circle, encoding="utf-8")
        (folder / "addons.yaml").write_text(addons, encoding="utf-8")
        (folder / "setup.yaml").write_text(SETUP % active, encoding="utf-8")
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
            ("tags: [saves]", "needs one tag of undo, baked, unknown, needed"),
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

    def test_files_and_an_empty_list_need_no_removal_tag(self):
        for fields in ("tags: []", "tags: [files], backup: Copy it."):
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
        self.assertEqual(guide["my_setup"]["intro"], ["On June 20, 2026."])
        for active, problem in (("gamma, delta", "unknown id 'delta'"), ("gamma, alpha, gamma", "'gamma' is listed twice")):
            with self.subTest(active), self.assertRaisesRegex(guide_data.GuideError, f"^setup.yaml: {problem}$"):
                load_sample(active=active)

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

    def test_a_label_without_an_explanation_is_refused(self):
        with mock.patch.object(guide_data, "LABELS", (*guide_data.LABELS, "extra")):
            with self.assertRaisesRegex(guide_data.GuideError, "the labels explained in guide.yaml"):
                load_sample()

    def test_the_tags_and_the_reports_color_the_first_three_slices(self):
        read, unread, setting = CIRCLE, CIRCLE.replace("reports: {}", "reports: {unknown: [gamma]}"), CIRCLE.replace("reports: {}", "reports: {none: [gamma]}")
        for tags, circle, expected in (
            ("undo", read, ("good", "good", "good")),
            ("undo", unread, ("unknown", "unknown", "good")),
            ("undo, crash", unread, ("bad", "unknown", "good")),
            ("undo, feature", read, ("good", "bad", "good")),
            ("unknown, saves", read, ("good", "bad", "unknown")),
            ("baked, files", read, ("good", "good", "warn")),
            ("files", read, ("good", "good", "changed")),
            ("needed", read, ("good", "good", "none")),
        ):
            with self.subTest(tags=tags, circle=circle):
                backup = ", backup: Copy it." if "files" in tags else ""
                found = load_sample(gamma=f"tags: [{tags}], text: words{backup}", circle=circle)["entries"]["gamma"]["circle"]
                self.assertEqual((found["stability"], found["effects"], found["removal"]), expected)
        with self.assertRaisesRegex(guide_data.GuideError, "the slice 'effects' doesn't explain 'none'"):
            load_sample(circle=setting)

    def test_each_entry_has_one_answer_about_its_source_its_tests_and_its_plugins(self):
        for before, after, part in (
            ("source: {good: [alpha], none: [gamma]}", "source: {good: [alpha]}", "gamma: listed 0 times under 'source'"),
            ("tests: {bad: [alpha], none: [gamma]}", "tests: {bad: [alpha, gamma], none: [gamma]}", "gamma: listed 2 times under 'tests'"),
            ("plugins: {none: [alpha], good: [gamma]}", "plugins: {none: [alpha]}", "gamma: listed 0 times under 'plugins'"),
            ("good: [gamma]", "bad: [gamma]", "gamma: its text doesn't say which plugin has the error"),
            ("source: {good: [alpha]", "source: {bad: [alpha]", "alpha: circle.yaml judges its tests"),
            ("source: {good: [alpha]", "source: {good: [alpha, delta]", "circle.yaml: unknown id 'delta'"),
            ("tests: {bad: [alpha]", "tests: {maybe: [alpha]", "'maybe' is not one of good, bad, unknown, none"),
        ):
            with self.subTest(part), self.assertRaises(guide_data.GuideError) as caught:
                self.assertIn(before, CIRCLE)
                load_sample(circle=CIRCLE.replace(before, after))
            self.assertIn(part, str(caught.exception))

    TABLE = ", table: {rows: [{use: Alpha, add: [quick, small], text: words}]}"
    ADDONS = "addons: [{id: quick, name: Quick Alpha, mod: 55, tags: [baked]}, {id: small, name: Small Alpha, mod: 66, tags: [undo, crash]}]"
    ADDON_CIRCLE = "{reports: {unknown: [quick]}, source: {good: [alpha, quick], none: [gamma, small]}, tests: {bad: [alpha, quick], none: [gamma, small]}, plugins: {none: [alpha, small], good: [gamma, quick]}}"

    def test_the_mods_of_a_table_are_rated_by_the_rules_of_the_entries(self):
        guide = load_sample(table=self.TABLE, addons=self.ADDONS, circle=self.ADDON_CIRCLE)
        quick, small = guide["sections"][0]["table"]["rows"][0]["add"]
        self.assertEqual(list(quick["circle"].values()), ["unknown", "unknown", "warn", "good", "bad", "good"])
        self.assertEqual(list(small["circle"].values()), ["bad", "good", "good", "none", "none", "none"])
        self.assertEqual(guide_data.nexus_ids(guide)[55], ["Quick Alpha"])

    def test_a_table_and_the_list_of_its_mods_that_disagree_are_refused(self):
        for table, addons, part in (
            (self.TABLE.replace("small", "other"), self.ADDONS, "other: a table names it, but it isn't in addons.yaml"),
            (self.TABLE.replace(", small", ""), self.ADDONS, "small: it is in 0 rows of the tables instead of one"),
            (self.TABLE.replace("small", "quick"), self.ADDONS, "quick: it is in 2 rows of the tables instead of one"),
            (self.TABLE, self.ADDONS.replace("id: small", "id: alpha"), "alpha: the id is used twice"),
            (self.TABLE, self.ADDONS.replace("mod: 66, ", ""), "small: 'mod' is missing"),
            (self.TABLE, self.ADDONS.replace("[baked]", "[]").replace("[undo, crash]", "[crash]"), "small: needs one tag of"),
        ):
            with self.subTest(part), self.assertRaises(guide_data.GuideError) as caught:
                load_sample(table=table, addons=addons, circle=self.ADDON_CIRCLE)
            self.assertIn(part, str(caught.exception))

    def test_a_plugin_error_that_the_text_names_is_accepted(self):
        found = load_sample(gamma="tags: [baked], text: One link of the plugin leads nowhere.", circle=CIRCLE.replace("good: [gamma]", "bad: [gamma]"))
        self.assertEqual(found["entries"]["gamma"]["circle"]["plugins"], "bad")

    def test_an_entry_with_a_red_stability_slice_says_that_it_crashes_or_freezes(self):
        crashing = [entry for entry in guide_data.load()["rated"] if entry["circle"]["stability"] == "bad"]
        self.assertGreater(len(crashing), 0)
        self.assertEqual([e["id"] for e in crashing if not re.search(r"crash|freez|unstable", e["text"], re.I)], [])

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
        texts = {"needed": {"label": "Needed"}, "saves": {"label": "Saves"}}
        entry = {"tags": ["needed", "crash", "saves"], "released": "2026-12"}
        self.assertEqual(build.labels(entry, texts), [("needed", "Needed"), ("saves", "Saves"), ("month", "December 2026")])
        entry = {"tags": ["needed"], "released": "2021-03", "updated": "2023-04"}
        self.assertEqual(build.labels(entry, texts), [("needed", "Needed"), ("month", "March 2021, updated April 2023")])
        self.assertEqual(build.labels({"tags": ["needed"]}, texts), [("needed", "Needed")])

    def test_the_columns_of_the_summary_hold_every_entry_once_and_in_order(self):
        sections = [{"title": title, "entries": [f"{title}{n}" for n in range(size)]} for title, size in (("a", 9), ("b", 1), ("c", 14), ("d", 5))]
        columns = build.columns(sections, 3)
        self.assertEqual(len(columns), 3)
        self.assertEqual([e for column in columns for block in column for e in block["entries"]], [e for s in sections for e in s["entries"]])
        self.assertEqual([[block["title"] for block in column] for column in columns], [["a"], ["b", "c"], ["c", "d"]])

    def test_the_pdf_draws_the_circle_of_each_entry_on_its_card_and_in_the_summary(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        summary = page.split('id="summary">')[1].split("</section>")[0]
        rows = {i: svg for svg, i in re.findall(r'<li>\s*(<a class="answers".*?</svg>).*?<a href="#([^"]+)">', summary, re.S)}
        self.assertEqual(list(rows), [e["id"] for s in guide["sections"] for e in s["entries"]])
        for entry in guide["entries"].values():
            card = page.split(f'<article class="card" id="{entry["id"]}">')[1].split("</article>")[0]
            words = ". ".join(f"{title}: {word}" for title, word in build.circle_words(entry, guide["circle"]["slices"]))
            needed = "needed" in entry["tags"]
            words += f". {guide['labels']['needed']['label']}" if needed else ""
            saves = "saves" in entry["tags"]
            words += f". {guide['labels']['saves']['label']}" if saves else ""
            note = "\n".join([entry["name"], *words.split(". ")])
            for svg in (re.search(r'<a class="answers".*?</svg>', card, re.S)[0], rows[entry["id"]]):
                self.assertEqual(unquote(re.search(r'href="status-circle:([^"]+)"', svg)[1]), note)
                self.assertEqual(re.findall(r'<path class="(\w+)"', svg), list(entry["circle"].values()), entry["id"])
                self.assertIn(f'aria-label="{build.escape(words)}"', svg)
                self.assertEqual(svg.count('class="ring"'), int(needed), entry["id"])
                self.assertEqual(svg.count('class="dot"'), int(saves), entry["id"])

    def test_the_pdf_gathers_every_gain_in_fps_and_in_startup_time(self):
        guide = build.read_guide()
        lists = [part.split("</ul>")[0] for part in build.render(guide, "guide.html.j2").split('<ul class="figures">')[1:]]
        self.assertEqual(len(lists), 2)
        for panel, bars, words in zip(lists, ("fps", "start"), (r"FPS|frame rate|per frame", r"\b(start|load(s|ed|ing)\b)")):
            given = {i for i, entry in guide["entries"].items() if re.search(words, entry.get("gain", ""))}
            more = guide[f"{bars}_more"]
            self.assertEqual({row["id"] for row in guide[bars]} | set(more), given)
            for i in more:
                self.assertIn(f': {build.to_html(guide["entries"][i]["gain"])}</li>', panel)

    def test_the_footer_of_the_pdf_shows_the_version(self):
        guide = {**build.read_guide(), "version": "9.87"}
        self.assertIn('@bottom-left { content: "Free FPS 9.87 | ', build.render(guide, "guide.html.j2"))

    def test_the_page_of_the_gains_holds_both_figures_and_says_that_other_mods_can_help(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2").split('id="gains"')[1].split("</section>")[0]
        self.assertIn(f"<h2>{guide['gains_title']}</h2>\n<p>{build.to_html(guide['gains_note'])}</p>", page)
        self.assertEqual(page.count('<ul class="figures">'), 2)

    def test_each_mod_of_the_gains_has_a_bar_without_it_and_a_bar_with_it(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2").split('id="gains"')[1].split("</section>")[0]
        bars = re.findall(r'<i( class="before")? style="width:([\d.]+)%"></i><em style="left:([\d.]+)%">(.*?)</em>', page)
        rows = guide["fps"] + guide["start"]
        words = [word for row in rows for word in (f"{row['before_label']} without", f"{row['after_label']} with it")]
        self.assertEqual([bar[3] for bar in bars], words)
        self.assertEqual([bool(bar[0]) for bar in bars], [True, False] * len(rows))
        for before, after, row in zip(bars[::2], bars[1::2], rows):
            self.assertAlmostEqual(float(after[1]) / float(before[1]), row["after"] / row["before"], msg=row["id"])
            self.assertEqual((before[1], after[1]), (before[2], after[2]))

    def test_a_bar_of_fps_ends_in_the_middle_of_its_label(self):
        for row in build.read_guide()["fps"]:
            for bar in ("before", "after"):
                figures = [int(n) for n in re.findall(r"\d+", row[f"{bar}_label"])]
                self.assertEqual(row[bar], sum(figures) / len(figures), row)

    def test_the_circle_page_explains_each_mark_beside_its_drawing(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2").split('id="circle"')[1].split("</section>")[0]
        marks = page.split('<div class="marks">')[1].split(guide["circle"]["examples_title"])[0].split("<svg")[1:]
        self.assertEqual(len(marks), 2)
        for block, drawing, mark in zip(marks, ("ring", "dot"), ("needed", "saves")):
            self.assertIn(f'class="{drawing}"', block)
            self.assertIn(guide["circle"]["marks"][mark]["title"], block)
            self.assertIn(guide["circle"]["marks"][mark]["meaning"], block)

    def test_the_outputs_explain_only_the_answers_that_an_entry_has(self):
        guide = build.read_guide()
        guide["entries"] = {i: guide["entries"][i] for i in guide["circle"]["examples"]}
        guide["rated"] = list(guide["entries"].values())
        guide["sections"] = guide["my_setup"]["groups"] = []
        for path in guide["paths"]:
            path["ids"] = []
        guide.update(fps=[], fps_more=[], start=[], start_more=[])
        guide["changes"]["updated"] = {}
        page = build.render(guide, "guide.html.j2").split('<div class="large">')[0]
        advice = build.render(guide, "llms-advice.md.j2")
        shown = 0
        for name, part in guide["circle"]["slices"].items():
            states = {entry["circle"][name] for entry in guide["entries"].values()}
            for state, text in part["states"].items():
                line = f'"{part["title"]}: {text["word"]}": {text["meaning"]}.'
                self.assertEqual(line in advice, state in states, line)
                shown += state in states
            block = page.split(f'<div class="slice at-{name}">')[1].split("</div>")[0]
            self.assertEqual(set(re.findall(r'class="key (\w+)"', block)), states)
        self.assertLess(shown, sum(len(part["states"]) for part in guide["circle"]["slices"].values()))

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
            shown = build.labels(entry, guide["labels"])
            card = page.split(f'<article class="card" id="{entry["id"]}">')[1].split("</article>")[0]
            self.assertEqual(re.findall(r'<span class="tag (\w+)">([^<]+)</span>', card), [label for label in shown if label[0] != "needed"])
            words = [f"{title}: {word}" for title, word in build.circle_words(entry, guide["circle"]["slices"])]
            words += [text for _, text in shown] + ([build.endorsements(entry, guide["kinds"])] if "endorsed" in entry else [])
            words += [guide["setup"]["label"]] if entry["mine"] else []
            self.assertEqual(card.count('<svg class="mine"'), int(entry["mine"]), entry["id"])
            line = " · ".join(f"*{text}*" for text in words)
            self.assertIn(f"### [{entry['name']}]({entry['url']})\n{line}\n\n", whole)
        css = (ROOT / "templates/guide.css").read_text(encoding="utf-8")
        states = {state for part in guide["circle"]["slices"].values() for state in part["states"]}
        for state in states:
            self.assertRegex(css, rf"\.{state}\b")
        for tag, texts in guide["labels"].items():
            self.assertRegex(css, r"\.ring\b" if tag == "needed" else rf"\.{tag}\b")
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
            shown = wiki[f"{build.file_name(title)}.md"]
            printed = page.split(f"<h3>{table['title']}</h3>")[1].split("</table>")[0]
            self.assertEqual(len(table["columns"]), 3)
            self.assertIn("| " + " | ".join(table["columns"]) + " |\n", shown)
            for row in table["rows"]:
                line = next(line for line in shown.splitlines() if line.startswith(f"| {row['use']} | "))
                self.assertTrue(line.endswith(f" | {row['text']} |"), line)
                cells = printed.split(f"<tr><td>{build.to_html(row['use'])}</td><td>")[1].split("</tr>")[0]
                self.assertTrue(cells.endswith(f"<td>{build.to_html(row['text'])}</td>"), row["use"])
                self.assertEqual(re.findall(r'<a href="([^"]+)">([^<]+)</a></span>', cells), [(a["url"], str(build.escape(a["name"]))) for a in row["add"]])
                self.assertEqual(re.findall(r'<path class="(\w+)"', cells), [state for a in row["add"] for state in a["circle"].values()])
                self.assertEqual(cells.split("</td>")[0].count("then <a"), len(row["add"]) - 1)
                for addon in row["add"]:
                    words = " · ".join(f"*{title}: {word}*" for title, word in build.circle_words(addon, guide["circle"]["slices"]))
                    self.assertIn(f"[{addon['name']}]({addon['url']})<br>{words}", line)

    def test_a_page_that_no_longer_exists_leaves_the_wiki_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "Old-title.md"
            old.write_text("old", encoding="utf-8")
            build.write_wiki(build.read_guide(), Path(folder))
            self.assertFalse(old.exists())
            self.assertTrue((Path(folder) / "Home.md").is_file())


class Pages(unittest.TestCase):
    TEXT = "Alpha needs [Beta](https://a.org) to draw " + "the lights of each house " * 5 + "and nothing else at the end of the day"

    def test_a_page_with_the_end_of_a_long_text_is_nearly_empty_but_the_two_opening_pages_are_not(self):
        footer = [0.04] * 10
        full, short = ("a" * 40, [0.9] * 20 + [0.3] * 10 + footer), ("b" * 900, [0.9] * 500 + [0.72] * 390 + footer)
        just_enough, empty = ("c" * 40, [0.9] * 20 + [0.6] * 10 + footer), ("d" * 10, footer)
        self.assertEqual(pages_tool.thin_pages([short, empty, full, short, just_enough, empty]), [4, 6])

    def cut(self, *pages):
        """Returns the cut cards of pages given as lists of (line, height)."""
        read = [("".join(pages_tool.letters(line) for line, _ in page), [y for line, y in page for _ in pages_tool.letters(line)]) for page in pages]
        return pages_tool.cut_cards(read, [{"id": "alpha", "text": self.TEXT}])

    def test_a_card_is_whole_only_in_one_column_of_one_page(self):
        lines = re.findall(r".{1,30}(?: |$)", self.TEXT.replace("[", "").replace("](https://a.org)", ""))
        column = [(line, 500 - 10 * n) for n, line in enumerate(lines)]
        next_column = [(line, y if n < 4 else y + 200) for n, (line, y) in enumerate(column)]
        self.assertEqual(self.cut([("Before", 700)], column), [])
        self.assertEqual(self.cut(column[:4], column[4:]), ["alpha"])
        self.assertEqual(self.cut(next_column), ["alpha"])


class Printing(unittest.TestCase):
    def print_over_an_old_pdf(self, folder, numbers, circles=0, notes=0):
        """Prints over an existing PDF with a stand-in for Chrome. Returns the PDF and every state it had while printing."""
        pdf, seen = Path(folder) / "guide.pdf", []
        pdf.write_bytes(b"old")

        def chrome(_html, target):
            """Writes the new PDF where it is asked to, then notes what a reader of the old one sees."""
            target.write_bytes(b"new")
            seen.append(pdf.read_bytes())

        with (
            mock.patch.object(build, "print_pdf", side_effect=chrome),
            mock.patch.object(build, "page_numbers", side_effect=numbers),
            mock.patch.object(build, "render", return_value='<a href="status-circle:a">' * circles),
            mock.patch.object(build, "add_notes", return_value=notes),
        ):
            try:
                build.print_guide({}, Path(folder) / "guide.html", pdf)
            except RuntimeError:
                seen.append("refused")
        return pdf, seen

    def test_an_open_pdf_is_never_deleted_and_gets_the_new_content_at_the_end(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(Path, "unlink", side_effect=AssertionError("deleted")), mock.patch("os.replace", side_effect=AssertionError("replaced")):
                pdf, seen = self.print_over_an_old_pdf(folder, [{"a": 1}, {"a": 1}])
            self.assertEqual((seen, pdf.read_bytes()), ([b"old", b"old"], b"new"))

    def test_a_print_that_fails_leaves_the_previous_pdf(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf, seen = self.print_over_an_old_pdf(folder, [{"a": 1}, {"a": 2}])
            self.assertEqual((seen, pdf.read_bytes()), ([b"old", b"old", "refused"], b"old"))

    def test_a_pdf_where_a_status_circle_has_no_note_is_refused(self):
        numbers = [{"a": 1}, {"a": 1}]
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.print_over_an_old_pdf(folder, list(numbers), circles=3, notes=3)[1], [b"old", b"old"])
            self.assertEqual(self.print_over_an_old_pdf(folder, list(numbers), circles=3, notes=2)[1], [b"old", b"old", "refused"])

    def test_the_link_of_a_status_circle_becomes_a_hidden_note_and_the_other_links_stay(self):
        with tempfile.TemporaryDirectory() as folder:
            pdf, writer = Path(folder) / "guide.pdf", PdfWriter()
            for address in ("https://example.org/", "status-circle:Goat%27s%20Helper%0AStability%3A%20no%20crash%0ASource%3A%20public"):
                writer.add_blank_page(200, 100)
                writer.add_annotation(len(writer.pages) - 1, Link(rect=(10, 20, 30, 40), url=address))
            writer.write(pdf)
            self.assertEqual(build.add_notes(pdf), 1)
            link, note = (page["/Annots"][0].get_object() for page in PdfReader(pdf).pages)
        self.assertEqual((link["/Subtype"], link["/A"]["/URI"]), ("/Link", "https://example.org/"))
        self.assertEqual((note["/Subtype"], note["/T"], note["/Contents"]), ("/Circle", "Goat's Helper", "Stability: no crash\nSource: public"))
        self.assertEqual((note["/F"], [int(n) for n in note["/Rect"]]), (2, [10, 20, 30, 40]))
        self.assertNotIn("/A", note)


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
        """A mod linked by hand in a text must also be in names.yaml, or the requirements would miss it.

        The documentation of a tool or of Windows is a source, not a requirement.

        A line of public code is linked at a full commit, because a branch moves and its line numbers with it.
        """
        pages = re.compile(r"patreon\.com/|reddit\.com/|raw\.githubusercontent\.com/|slp-community\.github\.io/|/profile/|/users/"
                           r"|github\.com/[^/]+/[^/]+/(blob/[0-9a-f]{40}/|wiki(/|$)|(pull|issues)/\d+$|releases$)|tes5edit\.github\.io/docs/"
                           r"|//(learn|support)\.microsoft\.com/|//(www|developer)\.nvidia\.com/|//www\.amd\.com/|//gpuopen\.com/|//enbdev\.com/"
                           r"|//store\.steampowered\.com/|docs\.atlasos\.net/|romexsoftware\.com/|code\.claude\.com/docs/")
        guide = build.read_guide()
        known = {item["url"] for item in [*guide["entries"].values(), *guide["names"]]}
        missed = [url for url in guide_data.other_links(guide) if url.split("?tab=")[0] not in known and not pages.search(url)]
        self.assertEqual(missed, [])

    def test_a_link_to_a_source_counts_the_mod_without_naming_it(self):
        page = guide_data.NEXUS_MOD.format(123)
        guide = guide_data.load()
        guide["advice"] = [f"[Some Mod]({page}) is [twice as fast]({page}?tab=posts&comment_id=5)."]
        self.assertEqual(guide_data.nexus_ids(guide)[123], ["Some Mod"])
        guide["advice"] = [f"It's [twice as fast]({page}?tab=description)."]
        self.assertEqual(guide_data.nexus_ids(guide)[123], [])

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
            """Returns a requirement as Nexus gives it; an external one has an address and no page on Nexus."""
            return {"modId": str(i), "modName": f"M{i}", "url": "https://x.org" if external else "", "externalRequirement": external}

        def answers(total, *pages):
            """Returns one answer of Nexus for each page of requirements, all with the same total."""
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

    def test_the_first_page_after_the_cover_and_the_wiki_home_say_how_the_guide_relates_to_ai(self):
        """The PDF page holds this text and nothing else, so that a reader who objects to AI sees it before the rest."""
        guide = build.read_guide()
        lines = [str(build.to_html(line)) for line in guide["ai_note"]]
        self.assertGreater(len(lines), 0)
        first = build.render(guide, "guide.html.j2").split("<main>")[1].split("</section>")[0]
        self.assertRegex(first, r'^\s*<section class="sheet" id="about-ai">')
        self.assertEqual(re.findall(r"<p>(.*?)</p>", first), lines)
        self.assertEqual(re.sub(r"<(h2|p)>.*?</\1>|<section[^>]*>", "", first).strip(), "")
        home = build.render_wiki(guide)["Home.md"]
        self.assertLess(home.index(guide["ai_note"][-1]), home.index(guide["intro"][0]))

    def test_the_pdf_and_the_wiki_home_say_why_these_are_notes(self):
        guide = build.read_guide()
        self.assertGreater(len(guide["no_guide"]["text"]), 3)
        page = build.render(guide, "guide.html.j2").split('id="no-guide">')[1].split("</section>")[0]
        self.assertEqual(re.findall(r"<p>(.*?)</p>", page), [str(build.to_html(line)) for line in guide["no_guide"]["text"]])
        home = build.render_wiki(guide)["Home.md"]
        places = [home.index(line) for line in [guide["ai_note"][-1], *guide["no_guide"]["text"], guide["intro"][0]]]
        self.assertEqual(places, sorted(places))

    def test_the_pdf_the_wiki_and_the_whole_guide_give_the_whole_explanation_after_the_list_of_removed_mods(self):
        guide = build.read_guide()
        explanation = guide["explanation"]
        lines = [*explanation["before"], *explanation["examples"], *explanation["after"]]
        self.assertGreater(len(lines), 5)
        wiki = build.render_wiki(guide)[f"{build.file_name(guide['retired_title'])}.md"]
        outputs = {"pdf": (build.render(guide, "guide.html.j2"), build.to_html), "wiki": (wiki, str), "whole guide": (build.render_llms(guide)["llms-full.txt"], str)}
        for name, (text, written) in outputs.items():
            with self.subTest(name):
                places = [text.rindex(str(written(line))) for line in [guide["retired"][-1]["reason"], *lines]]
                self.assertEqual(places, sorted(places))

    def test_the_pdf_the_wiki_and_the_whole_guide_give_each_considered_mod_with_its_reason(self):
        guide = build.read_guide()
        wiki = build.render_wiki(guide)[f"{build.file_name(guide['considered_title'])}.md"]
        page, whole = build.render(guide, "guide.html.j2"), build.render_llms(guide)["llms-full.txt"]
        self.assertGreater(len(guide["considered"]), 0)
        for text in [guide["considered_note"], *(item[key] for item in guide["considered"] for key in ("name", "reason"))]:
            self.assertIn(str(build.to_html(text)), page)
            self.assertIn(text, wiki)
            self.assertIn(text, whole)

    def test_no_considered_mod_has_an_entry_in_the_guide(self):
        guide = build.read_guide()
        names = {entry["name"] for entry in guide["entries"].values()}
        for item in guide["considered"]:
            self.assertNotIn(re.sub(r"\[(.+?)\]\(.+?\)", r"\1", item["name"]), names)

    def test_the_pdf_the_wiki_and_the_whole_guide_give_the_general_advice(self):
        guide = build.read_guide()
        wiki = build.render_wiki(guide)[f"{build.file_name(guide['advice_title'])}.md"]
        page, whole = build.render(guide, "guide.html.j2"), build.render_llms(guide)["llms-full.txt"]
        self.assertGreater(len(guide["advice"]), 0)
        for item in guide["advice"]:
            self.assertIn(str(build.to_html(item["text"])), page)
            self.assertIn(item["text"], wiki)
            self.assertIn(item["text"], whole)

    def test_the_whole_guide_holds_every_entry_and_incompatibility(self):
        guide = build.read_guide()
        whole = build.render_llms(guide)["llms-full.txt"]
        for text in [e["text"] for e in guide["entries"].values()] + [c["effect"] for c in guide["conflicts"]]:
            self.assertIn(text, whole)


class Changes(unittest.TestCase):
    def sample(self, updated):
        """Marks a guide of three entries, of which a and b were published, with an old and a new add-on, and an old, a new and a merged incompatibility."""
        guide = {
            "entries": {i: {"id": i} for i in ("a", "b", "c")},
            "addons": {"old": {"mod": 11}, "new": {"mod": 12}},
            "conflicts": [{"mods": "a + b"}, {"mods": "a + c"}, {"mods": "a, b or d", "merges": ["a + d", "b + d"]}],
            "changes": {"updated": updated},
        }
        build.add_changes(guide, {"a", "b", "gone"}, {"a + b", "a + d", "b + d"}, {11})
        return guide

    def test_an_entry_is_new_updated_or_unmarked(self):
        guide = self.sample({"b": "text"})
        self.assertEqual({i: e.get("mark") for i, e in guide["entries"].items()}, {"a": None, "b": "Updated", "c": "New"})
        self.assertEqual(guide["changes"]["conflicts"], [{"mods": "a + c"}])
        self.assertEqual({i: addon.get("mark") for i, addon in guide["addons"].items()}, {"old": None, "new": "New"})

    def test_the_published_mods_are_those_of_the_entries_and_tables_but_not_the_ones_left_out(self):
        """Version 2.1 links Optimised Scripts for OBIS in a table, and has Art Object Leak Fix nowhere. 2.2 has addons.yaml, and leaves out Door Preloader."""
        self.assertEqual({123047, 203286} & build.published_mods("2.1"), {123047})
        self.assertEqual({204127, 198717} & build.published_mods("2.2"), {204127})

    def test_a_sentence_about_an_entry_that_no_card_can_mark_is_refused(self):
        for wrong in ("c", "gone", "unknown"):
            with self.assertRaisesRegex(guide_data.GuideError, wrong):
                self.sample({wrong: "text"})

    def test_a_version_that_was_never_published_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "0.0-none"):
            build.published_data("0.0-none", "mods.yaml")

    def test_the_pages_about_ai_the_contents_the_notes_and_the_changes_come_first(self):
        page = build.render(build.read_guide(), "guide.html.j2")
        self.assertEqual(re.findall(r'<section class="sheet"(?: id="([^"]+)")?>', page)[:4], ["about-ai", "contents", "no-guide", "changes"])

    def test_the_page_about_the_setup_links_each_marked_card_once(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2").split('<section class="sheet" id="my-setup">')[1].split("</section>")[0]
        linked = re.findall(r'href="#([^"]+)"', page)
        self.assertEqual(sorted(linked), sorted(i for i, entry in guide["entries"].items() if entry["mine"]))

    def test_the_page_about_the_setup_names_no_entry_that_is_not_active(self):
        """Looks at the words of each link, because every known name gets one when the page is built."""
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2").split('<section class="sheet" id="my-setup">')[1].split("</section>")[0]
        shown = {html.unescape(words) for words in re.findall(r"<a [^>]*>(.*?)</a>", page)}
        inactive = {name for entry in guide["entries"].values() if not entry["mine"] for name in (entry["name"], *entry.get("short", ()))}
        self.assertIn("SPS", shown)
        self.assertEqual(shown & inactive, set())

    def contents(self, page):
        """Returns the (id, title, page number) rows of the page of contents, in its order."""
        return re.findall(r'<a class="row" href="#([^"]+)"><b>(.+?)</b><span class="number">(.*?)</span>', page)

    def test_the_contents_list_every_part_with_its_title_in_the_order_of_the_guide(self):
        page = build.render(build.read_guide(), "guide.html.j2")
        parts = [part for part in re.split(r'<(?:section|div)(?=[^>]* id=")', page) if "<h2>" in part]
        shown = [(re.search(r' id="([^"]+)"', part)[1], re.search(r"<h2>(.+?)</h2>", part)[1]) for part in parts]
        self.assertEqual(page.count("<h2>"), len(shown))
        listed = [row[:2] for row in self.contents(page)]
        self.assertEqual(listed, [part for part in shown if part[0] != "contents"])

    def test_the_contents_show_the_page_where_each_part_was_printed(self):
        guide = build.read_guide()
        numbers = {row[0]: n for n, row in enumerate(self.contents(build.render(guide, "guide.html.j2")), 40)}
        rows = self.contents(build.render({**guide, "page_numbers": numbers}, "guide.html.j2"))
        self.assertEqual({row[0]: row[2] for row in rows}, {name: str(n) for name, n in numbers.items()})

    def test_the_page_of_changes_names_exactly_the_marked_cards(self):
        guide = build.read_guide()
        page = build.render(guide, "guide.html.j2")
        changes = page.split('<section class="sheet" id="changes">')[1].split("</section>")[0]
        marked = {"New": set(), "Updated": set()}
        for card_id, mark in re.findall(r'<article class="card" id="([^"]+)">\s*<h3>\s*<a class="answers".*?</svg>\s*</a>\s*<span class="mark">(\w+)</span>', page):
            marked[mark].add(card_id)
        rows = set(re.findall(r'<div class="addon" id="([^"]+)">\s*<a class="answers".*?</svg>\s*</a>\s*<span><span class="mark">New</span>', page))
        self.assertLess({"missives-timer", "skyclimb-nl", "skee-leak"}, rows)
        self.assertNotIn("obis-scripts", rows)
        marked["New"] |= rows
        self.assertEqual(marked["Updated"], set(guide["changes"]["updated"]))
        self.assertEqual(marked["New"] | marked["Updated"], set(re.findall(r'href="#([^"]+)"', changes)))
        for conflict in guide["changes"]["conflicts"]:
            self.assertIn(str(build.to_html(conflict["effect"])), changes)

    def change_sections(self, guide):
        """Returns {heading: HTML} for the sections of the page of changes, in the order of the page."""
        page = build.render(guide, "guide.html.j2")
        changes = page.split('<section class="sheet" id="changes">')[1].split("</section>")[0]
        parts = re.split(r"<h3>(.+?)</h3>", changes)
        return dict(zip(parts[1::2], parts[2::2]))

    def test_the_page_of_changes_has_a_section_for_what_is_added_updated_and_removed(self):
        guide = build.read_guide()
        new, old = list(guide["entries"].values())[:2]
        new["mark"] = "New"
        guide["changes"].update(general={"added": ["A page."], "updated": ["A label."], "removed": ["A reason."]}, updated={old["id"]: "A risk."}, removed=["A mod."])
        shown = self.change_sections(guide)
        self.assertEqual(list(shown), ["Added", "Updated", "Removed"])
        for heading, texts in {"Added": ["A page.", new["name"]], "Updated": ["A label.", "A risk."], "Removed": ["A reason.", "A mod."]}.items():
            for text in texts:
                self.assertEqual([name for name, html in shown.items() if str(build.escape(text)) in html], [heading])

    def test_a_section_of_changes_without_content_has_no_heading(self):
        guide = build.read_guide()
        guide["changes"].update(general={"added": [], "updated": [], "removed": ["Gone."]}, updated={}, removed=[], conflicts=[])
        for entry in guide["rated"]:
            entry.pop("mark", None)
        self.assertEqual(list(self.change_sections(guide)), ["Removed"])

    def test_the_list_of_new_mods_only_shows_when_there_is_one(self):
        guide = build.read_guide()
        sentence = str(build.escape(guide["changes"]["new_text"]))
        for entry in guide["rated"]:
            entry.pop("mark", None)
        self.assertNotIn(sentence, build.render(guide, "guide.html.j2"))
        next(iter(guide["entries"].values()))["mark"] = "New"
        self.assertIn(sentence, build.render(guide, "guide.html.j2"))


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
        """Reads the guide and the texts of the Nexus page in the form the player gets, without the two pages in the author's own words."""
        guide = build.read_guide()
        guide["no_guide"] = {"title": "", "text": []}
        guide["explanation"] = {"title": "", "before": [], "examples": [], "after": []}
        texts = {name: build.render(guide, name) for name in ("nexus-page.bbcode.j2", "guide.html.j2")}
        texts.update(guide["nexus"])
        del texts["not_mods"]
        texts.update(build.render_wiki(guide))
        texts.update(build.render_llms(guide))
        texts["CHANGELOG.md"] = (guide_data.ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertGreater(len(texts), 3)
        for name, text in texts.items():
            self.assertEqual(self.REFUSED.findall(text), [], name)

    # Guides by other authors, and the word as the kind of an entry.
    OTHER_GUIDES = re.compile(r"DXVK guide|CAO 64 guide|setup guide|guide (?:of RHI|for Skyrim|to choosing|to follow)|\bThis guide makes the game draw|a setting, a guide, models|call this (?:document )?a (?:performance )?guide anymore|isn't any other guide")

    def test_no_text_calls_these_notes_a_guide(self):
        """Reads every output without its link addresses. The page "Performance notes" names the word to refuse it."""
        guide = build.read_guide()
        texts = {"pdf": build.render(guide, "guide.html.j2").split("</style>")[1], "nexus": build.render(guide, "nexus-page.bbcode.j2")}
        texts.update({"summary": guide["nexus"]["summary"], "note": guide["nexus"]["requirement_note"]}, **build.render_wiki(guide), **build.render_llms(guide))
        texts["footer"] = (ROOT / "templates/guide.css").read_text(encoding="utf-8").split("content: ")[1].split(";")[0]
        for name, text in texts.items():
            plain = self.OTHER_GUIDES.sub("", re.sub(r"<[^>]*>|\]\([^)]*\)|\[/?url[^\]]*\]", "", html.unescape(text)))
            self.assertEqual(re.findall(r".{0,40}\bguides?\b.{0,40}", plain, re.I), [], name)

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
        texts += [*guide["changes"]["updated"].values(), *[line for lines in guide["changes"]["general"].values() for line in lines], *[text for part in guide["contents"] for text in part["texts"].values()], *guide["ai_note"], *guide["intro"], *guide["modders"]]
        texts += [text["meaning"] for part in guide["circle"]["slices"].values() for text in part["states"].values()]
        texts += [guide["circle"]["intro"]] + [label["meaning"] for label in guide["labels"].values()] + [conflict["effect"] for conflict in guide["conflicts"]]
        texts += [path[key] for path in guide["paths"] for key in ("title", "hint") if key in path]
        texts += [text for section in guide["sections"] for text in [section["summary"], *section["text"]]]
        texts += [cell for section in guide["sections"] if "table" in section for row in section["table"]["rows"] for cell in (row["use"], row["text"])]
        texts += [item["text"] for item in [*guide["advice"], *guide["assistant"], *guide["files"]]]
        texts += [*guide["my_setup"]["intro"], *[group["text"] for group in guide["my_setup"]["groups"]]]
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

    def test_the_example_for_fps_stabilizer_has_ten_full_levels_and_the_announced_target(self):
        parser = configparser.ConfigParser(delimiters=("=",), inline_comment_prefixes=("#",), allow_no_value=True)
        parser.read_string((ROOT / "settings/SKSE/Plugins/SSEFpsStabilizer.ini").read_text(encoding="utf-8"))
        levels = [dict(parser[f"Level{number}"]) for number in range(10)]
        self.assertGreater(len(levels[0]), 0)
        for level in levels:
            self.assertEqual(set(level), set(levels[0]))
            self.assertTrue(all(float(value) > 0 for value in level.values()))
        [text] = [file["text"] for file in guide_data.load()["files"] if file["name"] == "SSEFpsStabilizer.ini"]
        self.assertIn(f"{parser['Settings']['TargetFps']} FPS (TargetFps)", text)


def plugin_bytes(masters=("Skyrim.esm",), records=()):
    """Returns the bytes of a small plugin, whose records are all in one group."""
    fields = b"".join(b"MAST" + struct.pack("<H", len(name) + 1) + name.encode() + b"\0" for name in masters)
    body = b"".join(kind + struct.pack("<III", len(data), flag, form) + bytes(8) + data for kind, flag, form, data in records)
    group = b"GRUP" + struct.pack("<I", 24 + len(body)) + b"CELL" + bytes(12) + body
    return b"TES4" + struct.pack("<III", len(fields), 0, 0) + bytes(8) + fields + (group if records else b"")


FAULTY = """<00:00:01.000> [Skyrim.esm] Processing completed
    FULL - Name -> <Error: No strings file for lstring ID 000020E6>
    NAME - Base -> [00FFFFF1] <Error: Could not be resolved>
  Above errors were found in: REFR - Placed Object [0500083C] (places [00FFFFF1] <Error: Could not be resolved> in GRUP Cell)
  Above errors were found in: GRUP Top "WRLD"
    XLKR - Link -> Found a NULL reference, expected: REFR
    XOWN - Owner -> Found a STAT reference, expected: FACT "<Error: No strings file for lstring ID 000020E6>"
  Above errors were found in: ACHR - Placed NPC [0500083D]
<00:00:02.000> All Done."""


class Plugins(unittest.TestCase):
    """What the tool says of a plugin, with the answers of xEdit written by hand."""

    def verdict(self, data, output="All Done.", others=("Skyrim.esm",)):
        """Returns the verdict on a plugin that is alone with the other files in its folder."""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "Mine.esp").write_bytes(data)
            for name in others:
                (Path(folder) / name).write_bytes(b"")
            with mock.patch.object(plugins.subprocess, "run", return_value=mock.Mock(stdout=output.encode("cp1252"), returncode=3)):
                return plugins.check("xedit", Path(folder), "Mine.esp")

    def test_a_plugin_without_an_error_is_clean(self):
        self.assertEqual(self.verdict(plugin_bytes(records=[(b"REFR", 0, 0x01000801, b"abc")])), ("clean", []))

    def test_a_reference_to_nothing_is_an_error_and_an_empty_one_is_a_note(self):
        verdict, lines = self.verdict(plugin_bytes(records=[(b"REFR", 0, 0x01000801, b"")]), FAULTY)
        self.assertEqual(verdict, "errors")
        self.assertEqual(lines, [
            "NAME - Base -> [00FFFFF1] <Error: Could not be resolved>   in REFR - Placed Object [0500083C]",
            'XOWN - Owner -> Found a STAT reference, expected: FACT "<Error: No strings file for lstring ID 000020E6>"   in ACHR - Placed NPC [0500083D]',
            "note: XLKR - Link -> Found a NULL reference, expected: REFR   in ACHR - Placed NPC [0500083D]",
        ])

    def test_a_deleted_navigation_mesh_counts_only_when_it_comes_from_a_master(self):
        for form, expected in ((0x000A1234, ("errors", ["deleted navigation mesh 000A1234"])), (0x01000801, ("clean", []))):
            with self.subTest(form=form):
                self.assertEqual(self.verdict(plugin_bytes(records=[(b"CELL", 0, 0x3C, b"x"), (b"NAVM", 0x20, form, b"")])), expected)

    def test_a_check_that_did_not_finish_is_never_clean(self):
        record = [(b"REFR", 0, 0x01000801, b"abc")]
        for data, output, others, reason in (
            (plugin_bytes(records=record), "Loading file\r\nUnexpected Error\r\n", ("Skyrim.esm",),
             "xEdit stopped before the end, with the exit code 3. Its last line: Unexpected Error"),
            (plugin_bytes(records=record), "", ("Skyrim.esm",),
             "xEdit stopped before the end, with the exit code 3. Its last line: nothing"),
            (plugin_bytes(records=record),
             "      FormID -> Access violation at address 00000000009AC1A1 in module 'SSEDump64.exe'.\r\n<00:00:00.040> All Done.\r\n",
             ("Skyrim.esm",), "xEdit crashed on a record"),
            (plugin_bytes(records=record), "All Done.", (), "missing in the folder: Skyrim.esm"),
            (plugin_bytes(records=record)[:-1], "All Done.", ("Skyrim.esm",), "the file is cut"),
            (b"<html>", "All Done.", ("Skyrim.esm",), "this isn't a plugin"),
        ):
            with self.subTest(reason):
                self.assertEqual(self.verdict(data, output, others), ("not checked", [reason]))


if __name__ == "__main__":
    unittest.main()
