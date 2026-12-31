<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/branding/mac-media-assets-logo-dark.webp" />
    <source media="(prefers-color-scheme: light)" srcset="assets/branding/mac-media-assets-logo.webp" />
    <img src="assets/branding/mac-media-assets-logo.webp" alt="Med Auto Cast Assets logo" width="132" decoding="async" />
  </picture>
</p>

<p align="center"><strong>English</strong> | <a href="./README.md">中文</a></p>

<h1 align="center">Med Auto Cast Assets</h1>

**Characters, scenes, anatomy, and sound for medical explainer animation.**

Med Auto Cast Assets is a public media library for clinicians, health educators, and medical content creators, and the companion library to [Med Auto Cast (MAC)](https://github.com/gaofeng21cn/med-autocast). It brings together hand-drawn collage elements, layered anatomy, character actions, everyday props, music, and sound effects, giving you a starting point so you can spend more time on the story and its presentation.

Let MAC find and import assets for your project, or download the source media for your own animation and editing tools.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/branding/mac-media-assets-overview-dark.webp" />
    <source media="(prefers-color-scheme: light)" srcset="assets/branding/mac-media-assets-overview.webp" />
    <img src="assets/branding/mac-media-assets-overview.webp" alt="Med Auto Cast Assets workflow overview" width="100%" decoding="async" loading="lazy" />
  </picture>
</p>

| Characters and actions | Anatomy | Everyday life |
| :---: | :---: | :---: |
| [![A young man reading a report in an armchair, with both feet on the floor and a stool beside him](payloads/paper-theatre/mac_young_man_seat_report_stand_v1/ac16dc26346a141b72a7/samples/keyframes/15.webp)](payloads/paper-theatre/mac_young_man_seat_report_stand_v1/ac16dc26346a141b72a7/samples/sample.mp4) | [![A coronal kidney section with an overview and structure labels](payloads/paper-theatre/mac_kidney_structure_reveal_v1/87e27d778734f4cecfd9/samples/complete-background-light.webp)](payloads/paper-theatre/mac_kidney_structure_reveal_v1/87e27d778734f4cecfd9/samples/sample.mp4) | [![Separate paper elements for preparing and stirring food](payloads/paper-theatre/mac_cooking_action_v1/42d682eb6e16a5bcf8e4/samples/keyframes/14.webp)](payloads/paper-theatre/mac_cooking_action_v1/42d682eb6e16a5bcf8e4/samples/sample.mp4) |
| Sitting down, picking up a report, and standing up | From an overview to a layered explanation | From preparation to stirring and serving |

Select a preview image to open its MP4 sample.

[Coverage and scope](docs/asset-coverage.md) · [Explore motion packages](docs/asset-coverage.md) · [Get started](#get-started)

## What's in the library

Default discovery organizes entries across the categories in `collections/taxonomy.json`, counting historical revisions once per asset; run `python3 tools/query_assets.py` for current entries and live counts. A component package can contain several source images.

| Category | What you can use it for |
| --- | --- |
| Characters and poses | Choose adults, children, older people, pregnant women, and generic clinicians in standing, seated, reaching, and other poses |
| Anatomy | Explain organs and anatomical relationships with overviews, close-up explainers, and simplified variants |
| Physiology | Editable process diagrams for gas exchange, insulin signaling and glucose transport, and negative feedback |
| Pathology | Vessel narrowing, inflammatory cell recruitment, and metastasis diagrams |
| Clinical procedures | Local endoscopic observation and targeted sampling |
| Risk and decision communication | Absolute risk with equal denominators and screening outcome tables |
| Motion and code components | Animate walking, sitting and standing, light assistance, home monitoring, and anatomical reveals and opening sequences |
| Scenes and stages | Build clinic, waiting-room, home, and kitchen scenes with doors, windows, tables, chairs, and beds |
| Food and lifestyle | Show meal composition, food preparation, cutting, and cooking |
| Tests and home monitoring | Assemble glucose meters, strips, blood-pressure monitors, cuffs, probes, and specimen tubes |
| Documents and time | Connect tests and follow-up visits with reports, notebooks, calendars, envelopes, and paper sheets |
| Paper and fasteners | Add paper textures, tracing paper, tape, clips, pins, and stamps |
| Treatment and care | Show medicine bottles, packaging, inhalers, and dressings |
| Music | Choose mood tracks, stems, and editable MIDI to support narration and pacing |
| Event sound effects | Add sound to paper contact, footsteps, sitting, clothing, instruments, and cooking |

## From assets to a shot

**Search for what you want to explain.** Discovery supports Chinese names, aliases, roles, poses, and actions. For home blood-pressure monitoring, look for a cuff, monitor, and wearing sequence. For a kidney explanation, start with an overview and choose layered assets for a closer view.

**Start with an assembly, then adjust its parts.** `collections/assemblies.json` and `collections/event-kits.json` provide assemblies and event kits for situations such as handing over a report, recording follow-up, home monitoring, and preparing food. Motion packages include editable code, source media, and samples. Each package explains which parts can be separated and how they connect; adapt the composition, scale, timing, and sound to your story.

**Inspect the source before using it.** Previews help you judge style and suitability. Preserve provenance and version information when importing, then review proportions, contact, motion, sound, and medical meaning in your own shot. Adapt or create new material when the available assets do not fit.

Medical discovery also supports systems, patient tasks, topics, and audiences. Editable code components include independent source code and interactive previews, while medical and current-shot review remain pending. See the [process components](collections/rigs.json) and [coverage and gaps for 20 educational tasks](collections/medical-coverage.json).

Source builds now default to a small catalog package, with exact-version media fetched into a shared cache when selected. The complete source library retains the original bytes. See [lightweight installation and offline use](docs/media-storage.md).

## Get started

### Use with Med Auto Cast

Installing MAC through OPL also installs this library:

```bash
opl pack install med-autocast --json
```

Start a new MAC task and describe your topic, audience, and production folder. For example:

> "Make an explainer for patients starting to measure blood pressure at home. First find a monitor, cuff, and wearing sequence in the asset library. Show me suitable assets, then plan the shots."

MAC discovers and imports assets as the project needs them. See [Med Auto Cast](https://github.com/gaofeng21cn/med-autocast) for the full production workflow.

### Browse and download independently

Use `tools/query_assets.py` or the local preview pages (see [coverage and scope](docs/asset-coverage.md)) to inspect source files, provenance, and reuse scope. After downloading the library, discovery and previews work offline. You need Git, Python 3.11 or newer, and a modern browser.

```bash
git clone --depth 1 https://github.com/gaofeng21cn/med-autocast-assets.git
cd med-autocast-assets
python3 tools/query_assets.py --query 肾脏 --limit 5
python3 tools/query_assets.py --character-role 老年男性 --pose seated --limit 5
```

These examples search for kidneys and a seated older man. Add `--json` for source-file paths, provenance records, and full metadata. Images, audio, and motion source code live in `payloads/`.

To play motion samples, scrub timelines, or listen to audio, serve the repository locally:

```bash
python3 -m http.server 8000 --bind 127.0.0.1
```

Then open [motion samples](http://127.0.0.1:8000/tools/preview-engine/motion.html), [assembly previews](http://127.0.0.1:8000/tools/preview-engine/index.html), or [music and sound effects](http://127.0.0.1:8000/tools/preview-engine/audio.html).

## Further reading

The detailed guides below are currently in Chinese.

- [Documentation index](docs/README.md): full guide index and verification workflow.
- [Motion packages](docs/asset-coverage.md): choose character, anatomy, and everyday actions, with import instructions and scope.
- [Coverage and assemblies](docs/asset-coverage.md): explore character poses, combinations, and remaining gaps.
- [Lightweight installation and cache](docs/media-storage.md): on-demand fetch, topic prefetch, offline bundle, and storage layout.
- [Governance, first-draft prep, and review](docs/governance-and-review.md): search, inspection, representative shots, and review tier boundaries.
- [Maintenance and contribution](docs/README.md#维护验证): repository structure, asset registration, verification, and publication.

## License and provenance

Original tool code and documentation use [Apache-2.0](LICENSE). Media and third-party content retain their own recorded licenses, attribution requirements, and reuse scope. Read the corresponding source record before use; the code license does not change media rights. See [NOTICE](NOTICE).

The public library provides generic assets. Author-specific likenesses, licensed voice identities, private branding, and branded episode samples stay in their respective private author profiles. See [governance and review](docs/governance-and-review.md) for asset review scope.
