"""Builds the guide from its data: the texts of the Nexus page, the wiki, the files for AI agents, HTML and PDF, and the archive."""

import argparse
import calendar
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import jinja2
import yaml
from markupsafe import Markup, escape

import guide_data

BOLD = re.compile(r"\*\*(.+?)\*\*")
PDF_TIMEOUT_SECONDS = 60
SUMMARY_LIMIT = 350
FACTS = ("Gain", "Cost", "Backup", "Versions")
# The texts where a mod name gets a link. Titles of entries and lists are left out: the templates link them.
LINKED_KEYS = ("intro", "tags", "setup", "dates_note", "tags_note", "range_note", "conflicts", "files", "assistant", "assistant_example", "modders", "retired", "method", "fps_note", "start_note")
LINKED_ENTRY_KEYS = ("text", "gain", "cost", "backup", "versions")


def to_html(text):
    """Turns the links and bold marks of a data text into HTML, after escaping everything else."""
    text = str(escape(text))
    text = guide_data.LINK.sub(r'<a href="\2">\1</a>', text)
    return Markup(BOLD.sub(r"<strong>\1</strong>", text))


def facts(entry):
    """Returns the (label, value) pairs to show under an entry, without the ones it does not have."""
    return [(label, entry[label.lower()]) for label in FACTS if label.lower() in entry]


def month_name(month):
    """Returns a month such as 2026-01 in words."""
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def percent(share):
    """Returns a percentage of endorsements in words, the same way everywhere."""
    return f"{share:.1f}%"


def labels(entry, tags):
    """Returns the (tag id, text) pairs to show for an entry, then its months under the id "month"."""
    shown = [(tag, tags[tag]["label"]) for tag in entry["tags"]]
    if "released" in entry:
        updated = f", updated {month_name(entry['updated'])}" if "updated" in entry else ""
        shown.append(("month", month_name(entry["released"]) + updated))
    return shown


def endorsements(entry, kinds):
    """Returns the percentage of an entry and the range of its kind as text, for the outputs that cannot draw them."""
    low, median, high = (percent(entry["range"][name]) for name in ("low", "median", "high"))
    return f"{percent(entry['endorsed'])} endorsed ({kinds[entry['kind']]}: {low} to {high}, median {median})"


def published_data(version, file):
    """Returns the data of a guide file as it was in a published version, read from the git tag of that version."""
    shown = subprocess.run(["git", "show", f"{version}:guide/{file}"], cwd=guide_data.ROOT, capture_output=True)
    if shown.returncode != 0:
        raise guide_data.GuideError(f"guide/{file} of version {version} cannot be read: {shown.stderr.decode(errors='replace').strip()}")
    return yaml.safe_load(shown.stdout.decode("utf-8"))


def add_changes(guide, old_ids, old_conflicts):
    """Marks what changed since the published version, for the PDF.

    An entry whose id is not in old_ids gets the mark "New", and one with a sentence in changes["updated"] gets
    "Updated". changes["conflicts"] receives the incompatibilities whose pair of mods is not in old_conflicts.
    Raises GuideError for a sentence about an entry that is new or does not exist, because no card could show it.
    """
    changes = guide["changes"]
    updated = changes["updated"]
    wrong = [i for i in updated if i not in old_ids or i not in guide["entries"]]
    if wrong:
        raise guide_data.GuideError(f"changes.yaml: not an entry of both versions: {', '.join(wrong)}")
    for entry in guide["entries"].values():
        if entry["id"] not in old_ids:
            entry["mark"] = "New"
        elif entry["id"] in updated:
            entry["mark"] = "Updated"
    changes["conflicts"] = [c for c in guide["conflicts"] if c["mods"] not in old_conflicts]


def read_guide():
    """Loads the guide, with the texts, figures and marks that only the PDF needs, and links the mod names."""
    extra = yaml.safe_load((guide_data.ROOT / "guide" / "pdf.yaml").read_text(encoding="utf-8"))
    guide = {**guide_data.load(), **extra}
    guide["changes"] = yaml.safe_load((guide_data.ROOT / "guide" / "changes.yaml").read_text(encoding="utf-8"))
    since = guide["changes"]["since"]
    old_sections = published_data(since, "mods.yaml")["sections"]
    old_ids = {item["id"] for items in old_sections.values() for item in items}
    add_changes(guide, old_ids, {conflict["mods"] for conflict in published_data(since, "guide.yaml")["conflicts"]})
    link_texts(guide)
    return guide


def link_texts(guide):
    """Puts a link on each mod name of the displayed texts, in place."""
    urls = guide_data.name_urls(guide)
    pattern = guide_data.name_pattern(urls)
    targets = [(guide, LINKED_KEYS), (guide["changes"], ("general", "updated", "conflicts"))]
    targets += [(section, ("summary", "text", "table")) for section in guide["sections"]]
    targets += [(path, ("hint",)) for path in guide["paths"]]
    targets += [(entry, LINKED_ENTRY_KEYS) for entry in guide["entries"].values()]
    for holder, keys in targets:
        for key in keys:
            if key in holder:
                holder[key] = guide_data.link_names(holder[key], urls, pattern)


def file_name(title):
    """Returns the name GitHub gives to the wiki page of this title: it shows the dashes as spaces."""
    return title.replace(" ", "-")


def wiki_pages(guide):
    """Returns {title: (template, section or None)} for each wiki page, in the order of the side bar."""
    pages = {"Home": ("home", None), "Quick start": ("quick-start", None)}
    pages[guide["conflicts_title"]] = ("conflicts", None)
    pages.update({section["title"]: ("section", section) for section in guide["sections"]})
    pages[guide["assistant_title"]] = ("assistant", None)
    pages[guide["files_title"]] = ("files", None)
    pages[guide["modders_title"]] = ("modders", None)
    pages[guide["retired_title"]] = ("retired", None)
    return pages


def render_wiki(guide):
    """Returns {file name: Markdown} for the whole wiki, side bar included.

    The links between pages are full addresses, because the wiki shows its home page at two addresses
    and a relative link would only work from one of them.
    """

    def page(title):
        return f"{guide['repository']}/wiki/{file_name(title)}"

    pages = wiki_pages(guide)
    sections = {section["id"]: section["title"] for section in guide["sections"]}
    entry_page = {i: page(sections[entry["section"]]) for i, entry in guide["entries"].items()}
    common = {**guide, "page": page, "entry_page": entry_page, "titles": list(pages)}
    files = {
        f"{file_name(title)}.md": render({**common, "section": section}, f"wiki/{template}.md.j2")
        for title, (template, section) in pages.items()
    }
    files["_Sidebar.md"] = render(common, "wiki/sidebar.md.j2")
    return files


def render_llms(guide):
    """Returns {file name: Markdown} for AI agents: llms.txt, the summary with its links, and llms-full.txt, the whole guide.

    Both start with the same advice for the agent, because a player may hand over only one of them.
    The links of the summary lead to the Markdown source of the wiki pages, which has no page layout around the text.
    """
    raw_repository = guide["repository"].replace("https://github.com", "https://raw.githubusercontent.com")
    raw_wiki = guide["repository"].replace("https://github.com", "https://raw.githubusercontent.com/wiki")

    def raw_page(title):
        return f"{raw_wiki}/{file_name(title)}.md"

    wiki = render_wiki(guide)
    pages = {title: wiki[f"{file_name(title)}.md"].strip() for title in wiki_pages(guide)}
    common = {**guide, "raw_repository": raw_repository, "raw_page": raw_page, "pages": pages}
    return {name: render(common, f"{name}.j2") for name in ("llms.txt", "llms-full.txt")}


def write_wiki(guide, folder):
    """Writes the wiki pages, and deletes the pages of an earlier build so that a renamed one leaves nothing behind."""
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.md"):
        old.unlink()
    for name, text in render_wiki(guide).items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")


def render(guide, template_name):
    """Fills one template. A name the data does not define stops the build."""
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(guide_data.ROOT / "templates"),
        undefined=jinja2.StrictUndefined,
        autoescape=lambda name: ".html" in name,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["html"] = to_html
    env.filters["facts"] = facts
    env.filters["labels"] = labels
    env.filters["percent"] = percent
    env.filters["endorsements"] = endorsements
    return env.get_template(template_name).render(**guide)


def nexus_texts(guide, changelog):
    """Returns {name: text} for the fields of the Nexus page that show plain text: the summary, and the changes of this version.

    The changes come from the changelog, one per line, without link codes. Raises GuideError when the
    summary is longer than Nexus accepts or when the changelog has no change for this version.
    """
    summary = guide["nexus"]["summary"]
    if len(summary) > SUMMARY_LIMIT:
        raise guide_data.GuideError(f"the Nexus summary has {len(summary)} characters, more than {SUMMARY_LIMIT}")
    section = re.search(rf"^## {re.escape(guide['version'])}\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    changes = re.findall(r"^- (.+)$", section[1], re.M) if section else []
    if not changes:
        raise guide_data.GuideError(f"CHANGELOG.md has no change for the version {guide['version']}")
    return {"summary": summary + "\n", "changelog": guide_data.LINK.sub(r"\1", "\n".join(changes)) + "\n"}


def find_chrome():
    """Returns the path of Google Chrome, or None when it is not installed.

    Edge cannot replace it: its launcher exits before the PDF is written.
    """
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            path = Path(base) / "Google/Chrome/Application/chrome.exe"
            if path.is_file():
                return path
    return None


def print_pdf(html, pdf):
    """Prints the HTML file to PDF with Chrome, in a throwaway browser profile.

    The previous PDF is deleted first, so a failed print can never pass for a new file.
    Raises RuntimeError when Chrome is absent or leaves no PDF.
    """
    chrome = find_chrome()
    if chrome is None:
        raise RuntimeError("Google Chrome was not found, so the PDF cannot be printed")
    pdf.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        command = [chrome, "--headless", "--disable-gpu", f"--user-data-dir={profile}", "--no-pdf-header-footer"]
        command += [f"--print-to-pdf={pdf}", html.as_uri()]
        subprocess.run(command, check=True, capture_output=True, timeout=PDF_TIMEOUT_SECONDS)
    if not pdf.is_file() or pdf.stat().st_size == 0:
        raise RuntimeError("Chrome ended without writing the PDF")


def write_archive(archive, documents, settings_dir):
    """Packs the documents, at the root, and the settings files. The settings folder already has the layout of the archive."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for document in documents:
            z.write(document, document.name)
        for file in sorted(settings_dir.rglob("*")):
            if file.is_file():
                z.write(file, file.relative_to(settings_dir).as_posix())


def main():
    """Builds everything into dist, and the files for AI agents at the root. Returns 1 when the data breaks a rule."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-pdf", action="store_true", help="write only the text files")
    args = parser.parse_args()
    try:
        guide = read_guide()
        nexus = nexus_texts(guide, (guide_data.ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    except guide_data.GuideError as error:
        print(error, file=sys.stderr)
        return 1
    dist = guide_data.ROOT / "dist"
    dist.mkdir(exist_ok=True)
    stem = f"Free FPS {guide['version']}"
    outputs = {
        "guide.html.j2": dist / f"{stem}.html",
        "nexus-page.bbcode.j2": dist / f"{stem} - Nexus description.bbcode.txt",
    }
    for template, path in outputs.items():
        path.write_text(render(guide, template), encoding="utf-8", newline="\n")
        print(path)
    for name, text in nexus.items():
        path = dist / f"{stem} - Nexus {name}.txt"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path)
    shutil.copyfile(guide_data.ROOT / "templates" / "banner.jpg", dist / f"{stem} - Nexus banner.jpg")
    write_wiki(guide, dist / "wiki")
    print(dist / "wiki")
    for name, text in render_llms(guide).items():
        (guide_data.ROOT / name).write_text(text, encoding="utf-8", newline="\n")
        print(guide_data.ROOT / name)
    shutil.copyfile(guide_data.ROOT / "templates" / "cover.jpg", dist / "cover.jpg")
    if not args.no_pdf:
        pdf = dist / f"{stem}.pdf"
        print_pdf(outputs["guide.html.j2"], pdf)
        archive = dist / f"{stem}.zip"
        write_archive(archive, [pdf, guide_data.ROOT / "llms-full.txt"], guide_data.ROOT / "settings")
        print(pdf, archive, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
