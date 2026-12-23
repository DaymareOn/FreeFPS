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
import guide_data
import requirements

GUIDE = """
paths: [{title: Start, ids: [%s]}]
sections: [{id: engine, title: Engine}]
"""
MODS = """
defaults: {checked: 2026-01-10}
sections:
  engine:
    - {id: alpha, name: Alpha Lighting, mod: 11, tier: established, gain: big, text: "See [Beta Shadows](https://www.nexusmods.com/skyrimspecialedition/mods/22)."}
    - {id: gamma, name: Gamma, url: "https://example.org", %s}
"""


NAMES = """
names: [{name: Omega Water, short: [OW], mod: 44}]
"""


def load_sample(ids="alpha", gamma="tier: recent, gain: none, text: words", names=NAMES):
    """Loads a guide of two entries and one other name, written to a temporary folder."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "guide.yaml").write_text(GUIDE % ids, encoding="utf-8")
        (folder / "mods.yaml").write_text(MODS % gamma, encoding="utf-8")
        (folder / "names.yaml").write_text(names, encoding="utf-8")
        return guide_data.load(folder)


def nexus_mod(name, description="", status="published", updated="2026-01-05T00:00:00Z"):
    """Returns a mod shaped like one node of the Nexus API answer."""
    return {"name": name, "description": description, "status": status, "updatedAt": updated}


class DataRules(unittest.TestCase):
    def test_every_broken_rule_is_reported_at_once(self):
        with self.assertRaises(guide_data.GuideError) as caught:
            load_sample("alpha, delta", "tier: great")
        message = str(caught.exception)
        for part in ("unknown id 'delta'", "gamma: 'text' is missing", "the tier 'great'"):
            self.assertIn(part, message)

    def test_a_check_date_that_is_not_a_date_is_refused(self):
        with self.assertRaisesRegex(guide_data.GuideError, "'checked' is not a date"):
            load_sample(gamma="tier: recent, gain: none, text: words, checked: soon")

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
        self.assertIn(f"Version {guide['version']}", text)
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


class Wording(unittest.TestCase):
    # Vague praise, the author's knowledge or tastes, orders, and advice the player cannot act on.
    REFUSED = re.compile(
        r"\b(?:run|runs|perform) (?:a lot )?better|everything I know|I (?:don't|do not|couldn't) (?:know|find)|not for me"
        r"|\bessential(?:s|ly)?\b|\bmust-have\b|\bmost common\b|of course|obviously|go play|try a few|try and see"
        r"|go slowly|please don't|you (?:probably|already) know|if that's your thing|good evening|at a glance|quick paths?|to know about",
        re.I,
    )

    def test_each_refused_wording_is_found(self):
        for text in ("Skyrim can run a lot better", "everything I know of", "try a few things", "go play now", "the essentials", "Go slowly"):
            self.assertRegex(text, self.REFUSED)

    def test_the_texts_the_player_reads_have_no_refused_wording(self):
        """Reads the guide and the texts of the Nexus page in the form the player gets."""
        guide = build.read_guide()
        texts = {name: build.render(guide, name) for name in ("nexus-page.bbcode.j2", "guide.html.j2")}
        texts.update(guide["nexus"])
        del texts["not_mods"]
        texts.update(build.render_wiki(guide))
        texts.update(build.render_llms(guide))
        self.assertGreater(len(texts), 3)
        for name, text in texts.items():
            self.assertEqual(self.REFUSED.findall(text), [], name)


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
