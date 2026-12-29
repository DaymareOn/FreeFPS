"""Counts the pages of a printed guide, and lists its nearly empty pages and the cards cut between two pages or two columns.

Usage: python tools/pages.py [pdf]. Without a path, it reads the PDF of the current version in dist.
"""

import argparse
import re
import sys
from pathlib import Path

from pypdf import PdfReader

import build
import guide_data

ENDS = 40
OPENING = 2
FOOTER = 14 / 210
THIRD = 1 / 3


def letters(text):
    """Returns the letters and digits of a text, because a PDF loses its spaces and hyphens at the end of a line."""
    return re.sub(r"[\W_]+", "", text)


def read_pages(pdf):
    """Returns one (letters, heights) pair for each page.

    heights[n] is the distance of letters[n] from the bottom, as a share of the height of the page.
    """
    pages = []
    for page in PdfReader(pdf).pages:
        found, heights, full = [], [], float(page.mediabox.height)

        def keep(text, cm, tm, font, size):
            kept = letters(text)
            found.append(kept)
            heights.extend([(cm[1] * tm[4] + cm[3] * tm[5] + cm[5]) / full] * len(kept))

        page.extract_text(visitor_text=keep)
        pages.append(("".join(found), heights))
    return pages


def whole(page, start, end):
    """Tells if a page holds the start of a text and its end, with the end lower on the page than the start.

    A text that goes on in the next column ends higher than it starts, or at the same height. The start and the end of a
    text of one line are at the same height too, so a text that short passes.
    """
    found, heights = page
    first = found.find(start)
    last = found.find(end, max(first, 0))
    if first < 0 or last < 0:
        return False
    return heights[last + len(end) - 1] < heights[first] or last - first < 2 * ENDS


def cut_cards(pages, entries):
    """Returns the ids of the entries whose text isn't whole in one column of one page."""
    cut = []
    for entry in entries:
        text = letters(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", entry["text"]))
        if not any(whole(page, text[:ENDS], text[-ENDS:]) for page in pages):
            cut.append(entry["id"])
    return cut


def thin_pages(pages):
    """Returns the numbers of the nearly empty pages, where the end of a text that is too long for its page lands.

    On such a page, all the text above the footer is in the first third. A page without text is empty.
    The cover and the page about AI are the OPENING pages, and hold few words on purpose.
    """
    ends = [min((height for height in heights if height > FOOTER), default=1) for _, heights in pages]
    return [n for n, end in enumerate(ends, 1) if n > OPENING and end > 1 - THIRD]


def main():
    """Prints the number of pages, the cut cards and the nearly empty pages. Returns 1 when there is one of either."""
    guide = build.read_guide()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, nargs="?", default=guide_data.ROOT / "dist" / f"Free FPS {guide['version']}.pdf")
    pages = read_pages(parser.parse_args().pdf)
    cut = cut_cards(pages, guide["entries"].values())
    print(f"{len(pages)} pages, {len(guide['entries'])} cards, {len(cut)} cut or not found")
    for i in cut:
        print(f"cut: {i}")
    thin = thin_pages(pages)
    for n in thin:
        print(f"nearly empty: page {n}")
    return 1 if cut or thin else 0


if __name__ == "__main__":
    sys.exit(main())
