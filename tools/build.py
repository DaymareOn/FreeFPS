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
from urllib.parse import unquote

import jinja2
import yaml
from markupsafe import Markup, escape
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject, TextStringObject

import guide_data

BOLD = re.compile(r"\*\*(.+?)\*\*")
MOD_NUMBER = re.compile(r"(?:skyrimspecialedition/mods/|\bmod: )(\d+)")
PDF_TIMEOUT_SECONDS = 60
SUMMARY_LIMIT = 350
# The start of the links that the PDF template puts around the status circles. add_notes turns them into notes.
NOTE_SCHEME = "status-circle:"
HIDDEN = 2
FACTS = ("Gain", "Cost", "Backup", "Versions")
# The texts where a mod name gets a link. Titles of entries and lists are left out: the templates link them.
LINKED_KEYS = ("intro", "labels", "setup", "dates_note", "tags_note", "range_note", "advice", "conflicts", "files", "assistant", "assistant_example", "modders", "explanation", "retired", "considered", "considered_note", "method", "gains_note", "fps_note", "start_note")
LINKED_ENTRY_KEYS = ("text", "gain", "cost", "backup", "versions")


def to_html(text):
    """Turns the links and bold marks of a data text into HTML, after escaping everything else."""
    text = str(escape(text))
    text = guide_data.LINK.sub(r'<a href="\2">\1</a>', text)
    return Markup(BOLD.sub(r"<strong>\1</strong>", text))


def plain(text):
    """Returns a data text with the words of its links and without their addresses."""
    return guide_data.LINK.sub(r"\1", text)


def facts(entry):
    """Returns the (label, value) pairs to show under an entry, without the ones it does not have."""
    return [(label, entry[label.lower()]) for label in FACTS if label.lower() in entry]


def month_name(month):
    """Returns the words for a month written as a year, a hyphen and a number."""
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def percent(share):
    """Returns a percentage of endorsements in words, the same way everywhere."""
    return f"{share:.1f}%"


def labels(entry, texts):
    """Returns the (tag id, text) pairs to show for an entry, then its months under the id "month".

    Only the tags that have a label in the texts are shown, because the circle says the others.
    """
    shown = [(tag, texts[tag]["label"]) for tag in entry["tags"] if tag in texts]
    if "released" in entry:
        updated = f", updated {month_name(entry['updated'])}" if "updated" in entry else ""
        shown.append(("month", month_name(entry["released"]) + updated))
    return shown


def endorsements(entry, kinds):
    """Returns the percentage of an entry and the range of its kind as text, for the outputs that cannot draw them."""
    low, median, high = (percent(entry["range"][name]) for name in ("low", "median", "high"))
    return f"{percent(entry['endorsed'])} endorsed ({kinds[entry['kind']]}: {low} to {high}, median {median})"


def circle_words(entry, slices):
    """Returns the (title, short answer) pairs of the circle of an entry, for the outputs that cannot draw it."""
    return [(part["title"], part["states"][entry["circle"][name]]["word"]) for name, part in slices.items()]


def shown_states(entries, name=None):
    """Returns the states that at least one entry has, in one slice or in any of them."""
    return {state for entry in entries for slice_name, state in entry["circle"].items() if name in (None, slice_name)}


def columns(sections, count):
    """Shares the entries of all sections between the columns of the summary page, in the order of the guide.

    A section title takes the room of two entries. A section that doesn't fit is cut, and its title is repeated in the
    next column. The last column takes everything that is left. Returns a list of {"title", "entries"} for each column.
    """
    room = -(-sum(len(section["entries"]) + 2 for section in sections) // count) + 1
    result, used = [[]], 0
    for section in sections:
        rows = section["entries"]
        while rows:
            if used + 4 > room and len(result) < count:
                result.append([])
                used = 0
            take = len(rows) if len(result) == count else room - used - 2
            result[-1].append({"title": section["title"], "entries": rows[:take]})
            used += len(rows[:take]) + 2
            rows = rows[take:]
    return result


def published_data(version, file):
    """Returns the data of a guide file as it was in a published version, read from the git tag of that version."""
    shown = subprocess.run(["git", "show", f"{version}:guide/{file}"], cwd=guide_data.ROOT, capture_output=True)
    if shown.returncode != 0:
        raise guide_data.GuideError(f"guide/{file} of version {version} cannot be read: {shown.stderr.decode(errors='replace').strip()}")
    return yaml.safe_load(shown.stdout.decode("utf-8"))


def published_mods(version):
    """Returns the numbers of the Skyrim mods that the entries and the tables of a published version name or link.

    A mod that was only in the list "Considered but not included" isn't among them. A version without addons.yaml
    links the add-on mods in its tables. Raises GuideError when the version cannot be read.
    """
    tables = [section["table"] for section in published_data(version, "guide.yaml")["sections"] if "table" in section]
    data = [published_data(version, "mods.yaml"), tables]
    listed = subprocess.run(["git", "ls-tree", "--name-only", version, "guide/addons.yaml"], cwd=guide_data.ROOT, capture_output=True, check=True)
    if listed.stdout.strip():
        data.append(published_data(version, "addons.yaml"))
    return {int(number) for number in MOD_NUMBER.findall(yaml.safe_dump(data))}


def add_changes(guide, old_ids, old_conflicts, old_mods):
    """Marks what changed since the published version, for the PDF.

    An entry whose id is not in old_ids gets the mark "New", and one with a sentence in changes["updated"] gets
    "Updated". An add-on whose mod number is not in old_mods gets "New" too.
    changes["conflicts"] receives the incompatibilities whose mods are not in old_conflicts. A row that joins rows
    of the published version names them in "merges", and is not new.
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
    for addon in guide["addons"].values():
        if addon["mod"] not in old_mods:
            addon["mark"] = "New"
    changes["conflicts"] = [c for c in guide["conflicts"] if old_conflicts.isdisjoint([c["mods"], *c.get("merges", [])])]


def read_guide():
    """Loads the guide, with the texts, figures and marks that only the PDF needs, and links the mod names."""
    extra = yaml.safe_load((guide_data.ROOT / "guide" / "pdf.yaml").read_text(encoding="utf-8"))
    guide = {**guide_data.load(), **extra}
    guide["changes"] = yaml.safe_load((guide_data.ROOT / "guide" / "changes.yaml").read_text(encoding="utf-8"))
    since = guide["changes"]["since"]
    old_sections = published_data(since, "mods.yaml")["sections"]
    old_ids = {item["id"] for items in old_sections.values() for item in items}
    add_changes(guide, old_ids, {conflict["mods"] for conflict in published_data(since, "guide.yaml")["conflicts"]}, published_mods(since))
    link_texts(guide)
    guide["page_numbers"] = {}
    return guide


def link_texts(guide):
    """Puts a link on each mod name of the displayed texts, in place."""
    urls = guide_data.name_urls(guide)
    pattern = guide_data.name_pattern(urls)
    targets = [(guide, LINKED_KEYS), (guide["changes"], ("general", "updated", "removed", "conflicts"))]
    tables = [section["table"] for section in guide["sections"] if "table" in section]
    targets += [(section, ("summary", "text")) for section in guide["sections"]]
    targets += [(table, ("text",)) for table in tables]
    targets += [(row, ("use", "text")) for table in tables for row in table["rows"]]
    targets += [(path, ("hint",)) for path in guide["paths"]]
    targets += [(row, ("where",)) for row in guide["fps"]]
    targets += [(part, ("intro", "text")) for part in (guide["my_setup"], *guide["my_setup"]["groups"])]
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
    pages[guide["advice_title"]] = ("advice", None)
    pages[guide["conflicts_title"]] = ("conflicts", None)
    pages[guide["my_setup"]["title"]] = ("my-setup", None)
    pages.update({section["title"]: ("section", section) for section in guide["sections"]})
    pages[guide["assistant_title"]] = ("assistant", None)
    pages[guide["files_title"]] = ("files", None)
    pages[guide["modders_title"]] = ("modders", None)
    pages[guide["considered_title"]] = ("considered", None)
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
    env.filters["plain"] = plain
    env.filters["facts"] = facts
    env.filters["labels"] = labels
    env.filters["percent"] = percent
    env.filters["endorsements"] = endorsements
    env.filters["circle_words"] = circle_words
    env.filters["shown_states"] = shown_states
    env.filters["columns"] = columns
    return env.get_template(template_name).render(note_scheme=NOTE_SCHEME, **guide)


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
    return {"summary": summary + "\n", "changelog": plain("\n".join(changes)) + "\n"}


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


def page_numbers(pdf):
    """Returns {id: page number} for the parts and entries of a printed guide that a link of the guide leads to."""
    reader = PdfReader(pdf)
    return {name.removeprefix("/"): reader.get_destination_page_number(place) + 1 for name, place in reader.named_destinations.items()}


def add_notes(pdf):
    """Turns each link around a status circle into a note with the answers of the circle, and returns how many there are.

    The address of the link holds the name of the mod, then one answer per line. Chrome shows the text of a note when the
    mouse is over it, even when the note is marked as hidden. Hidden, it adds no comment icon in Edge.
    """
    writer = PdfWriter(clone_from=pdf)
    count = 0
    for page in writer.pages:
        for reference in page.get("/Annots", []):
            note = reference.get_object()
            address = note.get("/A", {}).get("/URI", "")
            if not address.startswith(NOTE_SCHEME):
                continue
            name, answers = unquote(address.removeprefix(NOTE_SCHEME)).split("\n", 1)
            del note["/A"]
            note[NameObject("/Subtype")] = NameObject("/Circle")
            note[NameObject("/F")] = NumberObject(HIDDEN)
            note[NameObject("/T")] = TextStringObject(name)
            note[NameObject("/Contents")] = TextStringObject(answers)
            count += 1
    writer.write(pdf)
    return count


def print_guide(guide, html, pdf):
    """Prints the guide twice, because the page of contents needs the page numbers that only a printed guide has.

    The printing happens in a temporary folder, and only a finished guide is written over the previous PDF, which is never
    deleted: the PDF viewer of VS Code closes its tab when the file is deleted, but reloads it when the content changes.
    Raises RuntimeError when the numbers moved the parts to other pages, since the page of contents would then be wrong.
    Raises it too when a status circle has no note. The previous PDF then stays as it was.
    """
    with tempfile.TemporaryDirectory() as folder:
        printed = Path(folder) / pdf.name
        print_pdf(html, printed)
        numbers = page_numbers(printed)
        html.write_text(render({**guide, "page_numbers": numbers}, "guide.html.j2"), encoding="utf-8", newline="\n")
        print_pdf(html, printed)
        if page_numbers(printed) != numbers:
            raise RuntimeError("the parts of the PDF moved when the page numbers were added")
        circles = html.read_text(encoding="utf-8").count(f'href="{NOTE_SCHEME}')
        notes = add_notes(printed)
        if notes != circles:
            raise RuntimeError(f"{circles} status circles were drawn, but {notes} have a note in the PDF")
        shutil.copyfile(printed, pdf)


def write_archive(archive, documents, settings_dir):
    """Packs the documents, at the root, and the settings files. The settings folder already has the layout of the archive."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for document in documents:
            z.write(document, document.name)
        for file in sorted(settings_dir.rglob("*")):
            if file.is_file():
                z.write(file, file.relative_to(settings_dir).as_posix())


def main():
    """Builds everything into the output folder, and the files for AI agents at the root. Returns 1 when the data breaks a rule."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-pdf", action="store_true", help="write only the text files")
    parser.add_argument("--output", type=Path, default=guide_data.ROOT / "dist", help="the folder to write into, for a draft that leaves dist as it is")
    args = parser.parse_args()
    try:
        guide = read_guide()
        nexus = nexus_texts(guide, (guide_data.ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    except guide_data.GuideError as error:
        print(error, file=sys.stderr)
        return 1
    dist = args.output.resolve()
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
        print_guide(guide, outputs["guide.html.j2"], pdf)
        archive = dist / f"{stem}.zip"
        write_archive(archive, [pdf, guide_data.ROOT / "llms-full.txt"], guide_data.ROOT / "settings")
        print(pdf, archive, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
