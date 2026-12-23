# Updating and publishing the guide

## Add or change a mod

1. Read the mod's Nexus page: requirements, incompatibilities, game versions, last update.
2. Edit its entry in `guide/mods.yaml`.
   - `tier`: `established` (released before the current year, or a normal setting), `recent` (released in the current year) or `experimental` (replaces a part of the game, or was just released).
   - `text`: talk to the player as you would to a friend. Say what it does for them, and when they don't need it. Use literal words: no metaphor, no personification, no exaggeration ("The CPU is the limit", not "My CPU can't keep up"). Read it aloud: if it sounds like a data sheet or a list of warnings, write it again.
   - Question each sentence of `text`, and rewrite it when one answer is no. Is it true, and does the mod's page or a named source say it ("faster", not "better"; no "essential", "best" or "most people")? Is it about the mod or the player, not about what the author knows, likes or forgot? Does it tell the player exactly what to do or choose, not "try a few things"? Does it leave their choices to them, and give the reason with each instruction? Would they lose something if the sentence was removed?
   - `gain`: only when there is a figure. It comes from the mod's author, otherwise say from whom.
   - `cost`: only when the player loses something.
   - `versions`: only when the page or its Files tab restricts the game versions, VR or the hardware. Read the names and dates of the files: a mod can have no file for the current game version while its description says nothing about it.
   - `checked`: the day you read the page, when it differs from the default at the top of the file. The guide does not show it, `tools/check.py` uses it.
3. Write mod names without a link: the generator puts one on each name it knows, in the PDF and the wiki. It knows the `name` of each entry, and the other names listed in its `short` field. A mod or a tool without an entry goes in `guide/names.yaml`. The Nexus description and `CHANGELOG.md` are written by hand, so write the links there yourself. The tests refuse a known name without a link.
4. Add each incompatibility with another mod of the guide to `conflicts` in `guide/guide.yaml`.
5. A mod that leaves the guide goes to `retired`, with the reason.

## Change the shipped files

`settings/` has the layout of the archive, and the build adds the PDF and `llms-full.txt` at its root. `SKSE/Plugins` holds whole files that a mod manager installs. Each one is the default file of its mod, with only the announced values changed, so the player never has to copy lines by hand. The ini files of the game (SkyrimPrefs.ini and SkyrimCustom.ini) are not shipped: they hold the screen, sound and controls of the player, and Bethini Pie changes the same settings. Describe every file in `files` in `guide/guide.yaml`. Before each version, compare each whole file with the current version of its mod: the names of its settings, and their default values.

## Publish a version

1. Run `tools/check.py`. A `missing`, `hidden` or `dead` line blocks the publication. Open each `unread` link in a browser, because its site refuses scripts. Read the page behind each other line; most `obsolete` and `conflict` lines quote a sentence that is harmless or already in the guide.
2. Set `version` and `date` in `guide/guide.yaml`, and add the version to `CHANGELOG.md`.
3. Have someone who did not write the entries compare each new or changed one with its mod page: function, figure, game versions, incompatibilities, saves in progress. Correct what they find.
4. Run the tests, then `tools/build.py`, and look at every page of the PDF. No page is empty, the quick start holds on one page, and no card or table row is cut between two pages. Compare the number of pages with the previous version: one page more can mean that a text a few words too long pushed a card onto a page of its own, so shorten it.
5. Commit, with the `llms.txt` and `llms-full.txt` of the build, and push. Copy the pages of `dist/wiki/` over those of the wiki repository, `FreeFPS.wiki.git`, delete the pages that `dist/wiki/` no longer has, then commit and push it too.
6. Create the GitHub release `<version>` with the archive `dist/Free FPS <version>.zip`, and the lines of this version in `CHANGELOG.md` as its notes. When you replace a release that is already online, replace both its archive and its notes, because GitHub keeps the old notes when only the archive changes.
7. On Nexus, upload the same archive as a new version of the main file, then paste the `Nexus description` text, which presents the guide, into the description, in BBCode mode, and the `Nexus summary` text into the summary. When the banner changed, upload `Nexus banner.jpg` as the header image.
8. The requirements list of the mod page holds every mod the guide mentions. Run `tools/requirements.py`: `Nexus requirements.tsv` gives what to remove and what to add, with the note to put on each line.
9. Copy the `Nexus changelog` text, which has one change per line, into the changelog of the mod page.
