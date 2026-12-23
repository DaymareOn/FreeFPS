# Updating and publishing the guide

## Add or change a mod

1. Read the mod's Nexus page: requirements, incompatibilities, game versions, last update, and what it asks of a player who is in the middle of a playthrough or who already has the mod it replaces (a new game, a save to clean, files to delete). Such a step goes into the text or the table row, because a player who misses it can break a save.
2. Edit its entry in `guide/mods.yaml`.
   - `tags`: what the player risks. `guide/guide.yaml` holds the label and the meaning of each one, and the build refuses a combination that breaks the rules below.
     - One of `undo`, `baked` or `unknown` for what happens to a save when the player removes the mod. `undo`: the page says that it is safe, or the mod has no plugin and no script and can write nothing in a save (a program, meshes, textures). `baked`: it adds a plugin or scripts, and the page doesn't say that removing them is safe. `unknown`: the page doesn't say. Never guess.
     - `crash`, `feature` or `saves`: only when players or an author report it, never because it could happen. Read the newest comments and the bug list of the Nexus page. The mod must be the cause: the problem stopped without it, a crash log names it, or several players describe the same problem with it. That takes two players, or one with a crash log or the author's confirmation. The reports must date from the current version or the three months before it, unless a newer one says that the problem is still there. `text` says when it happens.
     - `files`: it changes files on the PC. `backup` then says what to copy first.
   - `patch: true`: the mod fixes a single bug. It then shows no endorsements, because all that matters is whether it breaks something.
   - For a new mod, run `tools/endorsements.py` afterwards. The guide shows the share of the players who endorsed each mod of less than a year that isn't a patch, and the build refuses such a mod without its numbers.
   - `released`: the month of `createdAt` in the Nexus API.
   - `text`: talk to the player as you would to a friend. Say what it does for them, and when they don't need it. Use literal words: no metaphor, no personification, no exaggeration ("The CPU is the limit", not "My CPU can't keep up"). Read it aloud: if it sounds like a data sheet or a list of warnings, write it again.
   - Question each sentence of `text`, and rewrite it when one answer is no. Is it true, and does the mod's page or a named source say it ("faster", not "better"; no "essential", "best" or "most people")? Is it about the mod or the player, not about what the author knows, likes or forgot? Does it tell the player exactly what to do or choose, not "try a few things"? Does it leave their choices to them, and give the reason with each instruction? Would they lose something if the sentence was removed?
   - `gain`: only when there is a figure. It comes from the mod's author, otherwise say from whom.
   - `cost`: only when the player loses something.
   - `versions`: only when the page or its Files tab restricts the game versions, VR or the hardware. Read the names and dates of the files: a mod can have no file for the current game version while its description says nothing about it.
   - `checked`: the day you read the page, when it differs from the default at the top of the file. The guide does not show it, `tools/check.py` uses it.
3. Write mod names without a link: the generator puts one on each name it knows, in the PDF and the wiki. It knows the `name` of each entry, and the other names listed in its `short` field. A mod or a tool without an entry goes in `guide/names.yaml`. The Nexus description and `CHANGELOG.md` are written by hand, so write the links there yourself. The tests refuse a known name without a link.
4. Add each incompatibility with another mod of the guide to `conflicts` in `guide/guide.yaml`.
5. A mod that leaves the guide goes to `retired`, with the reason.
6. When the advice about a mod changes so that a player can act differently (another setting, a new risk to avoid, another mod to choose), add one sentence for it under `updated` in `guide/changes.yaml`. The PDF then lists it in "What's new" and puts the mark "Updated" on its card. A reworded text gets no sentence. The build finds the new mods and the new incompatibilities by itself.

## Change the shipped files

`settings/` has the layout of the archive, and the build adds the PDF and `llms-full.txt` at its root. `SKSE/Plugins` holds whole files that a mod manager installs. Each one is the default file of its mod, with only the announced values changed, so the player never has to copy lines by hand. The ini files of the game (SkyrimPrefs.ini and SkyrimCustom.ini) are not shipped: they hold the screen, sound and controls of the player, and Bethini Pie changes the same settings. Describe every file in `files` in `guide/guide.yaml`. Before each version, compare each whole file with the current version of its mod: the names of its settings, and their default values.

## Publish a version

1. Run `tools/check.py`. A `missing`, `hidden` or `dead` line blocks the publication. Open each `unread` link in a browser, because its site refuses scripts. Read the page behind each other line; most `obsolete` and `conflict` lines quote a sentence that is harmless or already in the guide.
2. Run `tools/endorsements.py`, set `version` and `date` in `guide/guide.yaml`, and add the version to `CHANGELOG.md`.
3. Have someone who did not write the entries compare each new or changed one with its mod page: function, figure, game versions, incompatibilities, saves in progress. Correct what they find.
4. Run the tests, then `tools/build.py`, and look at every page of the PDF. No page is empty, the quick start holds on one page, and no card or table row is cut between two pages. Compare the number of pages with the previous version: one page more can mean that a text a few words too long pushed a card onto a page of its own, so shorten it.
5. Commit, with the `llms.txt` and `llms-full.txt` of the build, and push. Copy the pages of `dist/wiki/` over those of the wiki repository, `FreeFPS.wiki.git`, delete the pages that `dist/wiki/` no longer has, then commit and push it too.
6. Create the GitHub release `<version>` with the archive `dist/Free FPS <version>.zip`, and the lines of this version in `CHANGELOG.md` as its notes. When you replace a release that is already online, replace both its archive and its notes, because GitHub keeps the old notes when only the archive changes.
7. Compare the summary and the description that are on the Nexus page with those of the last version. When they were edited on the page, copy the edits into `nexus.summary` in `guide/guide.yaml` and into `templates/nexus-page.bbcode.j2`, then build again, because the next paste would erase them. On Nexus, upload the same archive as a new version of the main file, then paste the `Nexus description` text, which presents the guide, into the description, in BBCode mode, and the `Nexus summary` text into the summary. When the banner changed, upload `Nexus banner.jpg` as the header image.
8. The requirements list of the mod page holds every mod the guide mentions. Run `tools/requirements.py`: `Nexus requirements.tsv` gives what to remove and what to add, with the note to put on each line.
9. Copy the `Nexus changelog` text, which has one change per line, into the changelog of the mod page.
10. Once the version is on Nexus, set `since` in `guide/changes.yaml` to it, and `general` to `[]` and `updated` to `{}`, so that the next version shows only what changes after it. The build reads the published version from the git tag of that name.
