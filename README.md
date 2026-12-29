# Free FPS

The source of [Free FPS](https://www.nexusmods.com/skyrimspecialedition/mods/51229), performance notes for Skyrim SE, AE and VR. You can read them in the [wiki](https://github.com/DaymareOn/FreeFPS/wiki).

For AI assistants, [llms.txt](https://raw.githubusercontent.com/DaymareOn/FreeFPS/main/llms.txt) is the summary, with a link to each page, and [llms-full.txt](https://raw.githubusercontent.com/DaymareOn/FreeFPS/main/llms-full.txt) has all the notes in one file. The notes explain to players [how to use these files](https://github.com/DaymareOn/FreeFPS/wiki/Use-these-notes-with-an-AI-assistant).

The text of the notes lives in data files, in the folder `guide/`. The wiki, the Nexus description, the PDF, the archive and the files for AI agents are generated from them.

## Files

| Path | Content |
|---|---|
| `guide/mods.yaml` | One entry per mod, tool or setting |
| `guide/addons.yaml` | The mods that improve or fix another mod, for the tables of the sections Scripts and Stability |
| `guide/names.yaml` | The mods and tools named in the texts without an entry, with their links |
| `guide/endorsements.yaml` | The endorsements and downloads of the recent mods, generated |
| `guide/updates.yaml` | The month of the newest file of each mod, generated |
| `guide/circle.yaml` | For the circle of each mod: is its source code public, were its tests changed, do its plugins have errors, were comments about it read |
| `guide/setup.yaml` | The page about the author's own setup: the mods that are active in that game, and how they are combined |
| `guide/guide.yaml` | Page about AI, page "Performance notes", introduction, general advice, quick start, incompatibilities, appendices, version |
| `guide/changes.yaml` | What changed since the version on Nexus, for the page "What's new" of the PDF |
| `guide/pdf.yaml` | Texts and figures that only the PDF needs |
| `templates/` | The layouts of the PDF, of the wiki, of the Nexus description and of the files for AI agents, the cover, and the banner of the Nexus page |
| `llms.txt`, `llms-full.txt` | The notes for AI agents, generated |
| `settings/` | The settings files shipped in the archive, in the archive's layout |
| `tools/` | The generator, the checker, and the tools for the Nexus page |
| `licenses/` | The licenses of files that come from other projects |
| `docs/PUBLISHING.md` | How to update and publish the notes |

`guide/guide-2025-11.bbcode` and `guide/nexus-page.bbcode` are the hand-written texts that version 2.0 replaces, kept as a reference.

## Install

Python 3.11 or newer, and Google Chrome for the PDF.

```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
```

## Use

```
.venv/Scripts/python tools/endorsements.py
.venv/Scripts/python tools/updates.py
.venv/Scripts/python tools/build.py
.venv/Scripts/python tools/pages.py
.venv/Scripts/python tools/plugins.py <SSEDump64.exe> <folder>
.venv/Scripts/python tools/check.py
.venv/Scripts/python -m unittest discover -s tests
.venv/Scripts/python tools/requirements.py
.venv/Scripts/python tools/banner.py
```

`endorsements.py` reads on Nexus the endorsements and downloads of the recent mods, and `updates.py` the month of the newest file of each mod. `build.py` writes everything into `dist/`, with the pages of the wiki in `dist/wiki/`, except `llms.txt` and `llms-full.txt`, which it writes at the root. With `--output <folder>`, it writes into that folder instead of `dist/`. `pages.py` counts the pages of the PDF and lists the nearly empty pages and the cards that are cut between two pages or two columns. `plugins.py <SSEDump64.exe> <folder>` looks for errors in copies of plugins, with the check of [xEdit](https://github.com/TES5Edit/TES5Edit). `check.py` reads each linked mod on Nexus and opens the other links. It lists the hidden pages, dead or wrong links, declared incompatibilities, and entries to check again. `requirements.py` compares the requirements list of the Nexus page with the mods the notes mention, and writes into `dist/` what to remove and add. `banner.py` draws `templates/banner.jpg` again from the cover.

## License

[GPL v3](LICENSE), with four exceptions:

- `settings/SKSE/Plugins/EngineFixes.toml` is the settings file of [Engine Fixes](https://github.com/aers/EngineFixesSkyrim64) with four values changed. Engine Fixes is under the [MIT license](licenses/EngineFixes-MIT.txt).
- `settings/SKSE/Plugins/SSEDisplayTweaks.ini` is the settings file of [SSE Display Tweaks](https://github.com/SlavicPotato/SSEDisplayTweaks) with five values changed. SSE Display Tweaks is under the [MIT license](licenses/SSEDisplayTweaks-MIT.txt).
- `settings/SKSE/Plugins/SSEFpsStabilizer.ini` is an example from 2021, based on the "HIGH Quality" settings file of [SSE FPS Stabilizer](https://www.nexusmods.com/skyrimspecialedition/mods/38438).
- `templates/cover.jpg`, and `templates/banner.jpg` which is made from it, come from an AI image model whose license excludes commercial use.
