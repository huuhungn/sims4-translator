# Changelog

## Version 2.4.0 - 2026-12-25

### Added

- File > Scan mod folder... (Ctrl+Shift+O) lists every .package below a folder with its string count, translated count and status, counts translations kept in separate packages, and opens the selected ones. The scan only reads files. Idea and status rules from Rahl81/lingo@ffb0bdf (MIT).
- Opening a mod from the scan also fills its untranslated strings from the separate translation packages the row names, marks them as needing review, and undoes in one step.
- With Vietnamese as the destination, the scan recognises a translation saved to the English slot without a language marker in its name: strings with letters only Vietnamese uses count as translated, and a package that is mostly such strings is paired as a translation. Romanian and Croatian text, which shares some of those letters, is not counted.

### Fixed

- A file opened twice under two spellings of its path (for example from a file dialog and from the mod scan) is loaded once; before, saving could write the old text over a translation typed in between.
- A damaged or cut-off package no longer freezes the app or fills the memory: impossible string counts, index counts and resource sizes are refused at once, and the message names the file. The other files of the same load still open.
- A file that cannot be opened (for example locked by another program) is reported and the other selected files still load. A package entry that claims to end after the file is refused instead of allocating up to 2 GB.
- A failed or cancelled save with backup on gives the original package its name back instead of leaving only the .backup file.
- Finalizing the same package twice with backup on works; the first backup is kept and .backup2 always holds the latest one.
- Importing a damaged .binary file shows the reason instead of doing nothing.
- Building the dictionaries no longer waits forever when one game file is damaged.
- Batch translation waits 5 and then 15 seconds and tries again when a service answers "too many requests", instead of stopping the batch. Cancel still works during the wait. Idea from natachabarbosa236-rgb/sims4-translator@a1667763.
- The Google engine uses HTTPS and reports an error when Google returns a page without a translation or with an empty one.
- The status filters, status badges, search modes, job log, token assistant, release validation labels, provider placeholders, pack summary and other labels that stayed English are translated in every interface language.
- Rows in the recent jobs drawer are no longer squashed into each other when the window is short, and the drawer and the provider list no longer paint a white or grey strip behind their content.
- Pill-shaped buttons and badges are rounded again instead of square, keyboard focus is visible on filter chips, tool buttons, check boxes, radio buttons and tabs, and the compiled stylesheet matches resources/theme.qss again.
- The sort arrow above the column header is no longer a clipped mark, the filter chips share one width, the pack summary in Options is no longer cut off, the translate dialog options no longer overlap, and disabled text is no longer drawn twice.
- In a window lower than 720 pixels, the text preview and the open jobs drawer no longer cover each other: opening one closes the other, and the drawer returns when there is room.
- Changing the interface language also updates the list of search modes, and a column header keeps its last word at 125% scale.
- In a narrow window, the package and instance lists give way before the buttons and the status label beside them are cut.
- The job drawer no longer calls background tasks "job offers" or "employment", a running task is no longer "jogging", and other labels with the wrong meaning (Open, Clear, Idle, Draft) are corrected in eleven interface languages.

## Version 2.3.9 - 2026-12-12

### Added

- New option in Settings: "Save as package writes to the English slot". The game only loads the string tables of its own language, so a package saved to the Vietnamese slot (0x14) never shows up in an English install. With the option on, Save as package writes to the English slot (0x00) so the translation shows in game. It is off by default; reopen the original package, not the output, to keep translating.

## Version 2.3.8 - 2026-12-10

### Fixed

- Release QA now reports a fully dropped singular/plural pair such as {S0.Simoleon}{P0.Simoleons} as a Warning instead of a Critical missing token, because languages without plural forms (such as Vietnamese) can drop the pair; dropping only one half, or any gender pair, is still Critical. The line-break check now also counts `\n` written inside tokens, and saving settings retries briefly when antivirus or an indexer holds `config.xml`.

## Version 2.3.7 - 2026-12-10

### Fixed

- Save settings atomically (temp file, fsync, replace) so a crash or full disk during save can no longer truncate `config.xml` and wipe saved API keys; an unreadable `config.xml` is now kept as a timestamped `config.xml.corrupt-*` copy before defaults are written; API keys, models, and URLs that look like numbers or `true`/`false` are no longer converted on load. Ported from the reliability work in caioohe/sims4-translator (MIT).
- Stop Release QA and the token checks from flagging translated conditional text: gender pairs such as {M0.he}{F0.she} and singular/plural pairs such as {S0.was}{P0.were} now pass when the words inside are translated, while dropped, extra, or reordered pairs and changed {0.SimFirstName}-style tokens are still reported.

## Version 2.3.6 - 2026-06-07

### Added

- Add a Termbase management card in Options so reviewers can inspect, export, import, open, and clear Release QA terminology overrides per destination language without editing hidden config files manually.

## Version 2.3.5 - 2026-06-07

### Added

- Move Vietnamese Release QA terminology checks to bundled and user-overridable termbase CSV files.

### Build

- Extend provider live smoke tooling to cover DeepL safely through the usage endpoint and document per-provider smoke commands.
- Clarify false-positive follow-up for the v2.3.0 Cylance, Microsoft Defender, and APEX detections using the generated evidence pack.

## Version 2.3.4 - 2026-06-07

### Added

- Add Vietnamese terminology consistency warnings to Release QA for common Sims localization terms such as Trait, Aspiration, Moodlet, and Household.

### Build

- Automate VirusTotal evidence-pack URL updates while keeping file upload/manual submission as an explicit separate action.

## Version 2.3.3 - 2026-06-07

### Added

- Add Translation Memory management in Options so users can export, import, and clear reusable translations by language pair, engine, or all entries.

## Version 2.3.2 - 2026-06-07

### Fixed

- Shortened the Batch Translate retry button label to avoid pseudo-localized footer overflow while keeping the full retry meaning in the tooltip.

## Version 2.3.1 - 2026-06-07

### Added

- Added Batch Translate retry support for failed or skipped records so interrupted provider runs can be retried without restarting the whole batch.
- Retry failed-only runs line by line and still reuses Translation Cache and Translation Memory before making provider calls.

## Version 2.3.0 - 2026-06-07

### Added

- Added persistent Translation Memory suggestions that reuse approved/draft translations across sessions without storing API keys.
- Added Translation Memory reuse to batch translation after exact cache misses and saved successful batch/editor translations back into memory.
- Added Consistency warnings to Release QA for repeated source strings with multiple translations and non-approved translations still identical to the original.

## Version 2.2.19 - 2026-05-27

### Build

- Added a changeset-inspired release notes workflow so every future GitHub release explains why the version exists before tags are published.
- Added release guards that fail release checks and GitHub Actions when a version is missing committed release-note changesets.
- Kept the existing checksum, immutable release attestation, GitHub artifact attestation, and cosign verification guidance in generated GitHub Release notes.

## Version 2.2.18 - 2026-05-27

- Updated the release workflow for GitHub immutable releases: releases are now created as drafts, populated with assets, published once, and verified with GitHub release attestations.
- Added release-attestation verification to the release download verifier while keeping older mutable releases verifiable with the existing provenance checks.
- Reviewed Konflux CI supply-chain practices and adopted the lightweight release-attestation verification pattern without adding Kubernetes/Tekton infrastructure.

## Version 2.2.17 - 2026-05-26

- Hardened bundled resource lookup so interface catalogs, language metadata, DLC metadata, and legacy config migration do not depend on the current working directory.
- Updated build and release smoke checks to start the app from a separate working directory and catch CWD-sensitive regressions.
- Added fork review notes documenting which community fork ideas were adopted or skipped.

## Version 2.2.16 - 2026-05-26

- Shortened the Options submenu label to `STBL group` while keeping the full mode wording in the tooltip.
- Added extra spacing around menu arrows so submenu labels do not collide with the arrow glyph.

## Version 2.2.15 - 2026-05-26

- Fixed the Options menu width so `STBL group mode` no longer overlaps the submenu arrow.
- Increased menu item padding for submenu arrows to prevent long localized labels from clipping.

## Version 2.2.14 - 2026-05-26

- Fixed STBL group mode switching so high-bit/low-bit actions no longer crash.
- Renamed the technical group options to clarify that they rewrite STBL resource groups.
- Removed the optional Status Overview Bar; status chips and workspace stats remain the primary progress summary.

## Version 2.2.13 - 2026-05-26

- Added privacy-safe diagnostics from the Help menu for bug reports without API keys or private paths.
- Added a Providers health summary in Options and markdown-friendly Release QA summaries.
- Added GitHub Actions visual i18n screenshot artifacts for release evidence.

## Version 2.2.12 - 2026-05-26

- Added visual i18n smoke tooling with pseudo-localization stress checks for localized desktop layouts.
- Kept workspace stats and Translation Studio action buttons readable when translated labels are longer.

## Version 2.2.11 - 2026-05-25

- Completed all bundled interface language catalogs for the current UI and added strict all-language localization checks.

## Version 2.2.10 - 2026-05-25

- Fixed main-table hover tooltips so XML-like tags and Sims tokens stay escaped, highlighted, and readable instead of being interpreted as broken tooltip HTML.

## Version 2.2.9 - 2026-05-25

- Tightened the selected-string preview so it no longer crowds or overlaps the table on laptop-height windows.
- Kept Recent jobs readable by putting finished job rows in a bounded scroll area instead of squeezing row text.

## Version 2.2.8 - 2026-05-25

- Removed configurable Batch AI limits; AI batch providers now always show a confirmation dialog before sending text.
- Simplified Providers options by removing session and daily character threshold fields.

## Version 2.2.7 - 2026-05-25

- Fixed editable model dropdowns reopening when Qt auto-hid the popup during a text-field click.

## Version 2.2.6 - 2026-05-25

- Made searchable model dropdown text-field clicks fully toggle the popup, matching the arrow button behavior.

## Version 2.2.5 - 2026-05-25

- Fixed searchable model dropdowns closing immediately when users clicked inside the editable text field.
- Kept dropdowns opening from the arrow button and from keyboard focus while preventing accidental mouse-wheel selection changes.

## Version 2.2.4 - 2026-05-25

- Added searchable model dropdowns for Gemini and OpenAI-compatible providers.
- Provider tests now validate keys and load available Gemini/OpenAI-compatible models in the background.
- Prevented combobox mouse-wheel changes while users scroll forms.

## Version 2.2.3 - 2026-05-25

- Moved translation provider settings and translation cache into a dedicated Providers tab.
- Added scrollable provider settings so Options remains usable on smaller screens.
- Kept provider test behavior and translation engine refresh behavior unchanged from v2.2.2.

## Version 2.2.2 - 2026-05-25

- Split Options provider settings into separate DeepL, Gemini, OpenAI-compatible, Ollama, and AI limit cards.
- Moved provider test buttons to background tasks with short Options-only timeouts so busy local providers no longer freeze the dialog.
- Refreshed Batch Translate and Translation Studio provider lists after Options changes and removed the large empty workspace onboarding panel.

## Version 2.2.1 - 2026-05-25

- Added guided Ollama setup in Options, including local executable/server/model detection.
- Added buttons to open the official Ollama download page and pull the recommended `translategemma:12b` model after an 8.1 GB size warning.
- Moved Ollama model refresh and recommended model download to background tasks with progress/cancel feedback.

## Version 2.2.0 - 2026-05-25

- Added an opt-in local Ollama translation provider with `translategemma:12b` as the recommended default model.
- Added Options controls to enable Ollama, refresh local model names, choose or type a model, and test the local server.
- Extended translation cache, batch cost confirmation, and provider smoke checks to cover Ollama without storing API keys.

## Version 2.1.0 - 2026-05-25

- Added Gemini and OpenAI-compatible translation providers with token-preserving prompts and mocked tests.
- Expanded Options into a provider settings panel for DeepL, Gemini, OpenAI-compatible endpoints, and AI character confirmation thresholds.
- Extended translation cache variants and redaction coverage for AI provider keys.

## Version 2.0.6 - 2026-05-25

- Added a persistent translation cache so interrupted or repeated batch translation can reuse exact successful results.
- Added heuristic length/layout warnings to Validate Release for translations that may overflow game UI.
- Added research notes comparing adjacent GitHub translation tools and the ideas worth borrowing.

## Version 2.0.5 - 2026-05-25

- Added a user-friendly crash dialog with copyable, redacted diagnostics.
- Added traceback details to background task errors for better bug reports.
- Added conservative PyInstaller excludes and optional pre-commit contributor checks.

## Version 2.0.4 - 2026-05-25

- Fixed startup resource lookup so bundled fonts load correctly outside the repository working directory.
- Limited the Windows Qt style override to Windows hosts.
- Modernized XML pretty-printing while preserving the existing binary writer contract.

## Version 2.0.3 - 2026-05-22

- Added a clearer first-run onboarding flow in the empty workspace.
- Polished Vietnamese interface wording and added a guard against mojibake regressions.
- Added a short Vietnamese quick-start flow and README demo visual for public sharing.

## Version 2.0.2 - 2026-05-22

- Added GitHub Artifact Attestations for Windows release artifacts.
- Added Sigstore/cosign keyless signature bundles for Windows ZIP releases.
- Added advanced release verification guidance for checksum, provenance, and cosign verification.
- Updated the release workflow so tagged releases are built and published by GitHub Actions.

## Version 2.0.1 - 2026-05-22

- Added a Trust & Safety guide for users and community moderators.
- Added release download verification guidance and a PowerShell verification script.
- Added a GitHub Actions release-artifact workflow for clean-runner Windows ZIP builds.
- Added redacted local app logging under the user data directory.
- Completed Vietnamese interface catalog coverage for the current UI.

## Version 2.0.0 - 2026-05-21

- Rebuilt the public app as a Vietnamese-first Translation Studio for package and STBL localization.
- Added community Vietnamese destination locale `VI_VN` and first-run `ENG_US -> VI_VN` defaults.
- Added a partial Vietnamese interface language with English fallback for untranslated strings.
- Added token highlighting, token safety warnings, and a Token Assistant in the editor.
- Added Pre-release Validation Report with Soft and Strict release profiles.
- Added Workspace Warnings for day-to-day issue scanning.
- Added DeepL key diagnostics, usage checks, batch cost guard, context, glossary ID support, and safer placeholder handling.
- Added a Windows build script for repeatable PyInstaller builds.
- Improved the table-first workspace, Selection Preview, Options, Pack Manager, and release QA documentation.

## Version 1.4 - 2025-08-05

- Resolved issues with Google Translate (It's not perfect, so check the results)
- Added support for MyMemory translator as an alternative to Google Translate
- Added support for translating multiple text selections simultaneously
- Added support for JSON and binary files used by Sims 4 Studio
- Added Danish language
- Added French language
- Added Indonesian language
- Added Ukrainian language

Many changes are taken from other forks, for which special thanks to their authors (TURBODRIVER, EliD-Dev, etc).

## Version 1.3.1 - 2024-08-02

- Added German language
- Fixed working with merged packages
- Variables in curly brackets are no longer translated using translators (such as {0.String}, {0.Number}, etc)

## Version 1.3 - 2024-07-09

- Added light and dark themes
- Added Polish language

## Version 1.2 - 2024-06-18

- Added a visual indicator of translation progress
- Fixed several bugs

## Version 1.2 RC - 2024-06-15

- Added the possibility of automatic translation
- Added DeepL support
- The translation files of this application are placed in separate files
- The Sims 4 language settings are placed in a separate file

## Version 1.1.2 - 2020-12-07

- Fixed translation using Google Translate
- Fixed a bug related to incorrect line selection when editing (Windows 7)

## Version 1.1 - 2020-11-18

- The list of extensions is made in a separate file, so that I don't have to upload a new version every time, and you download it (for those who use the dictionaries of the base game and extensions)
- Fixed crash with a large number of dictionaries

## Version 1.0.1 - 2020-09-24

- Fixed bug with access to settings

## Version 1.0 - 2020-09-24

- Added Chinese language
- Аdded 64-bit version (32-bit version will no longer be supported)
- A lot of fixes that are a bit lazy to list

## Version 1.0 RC - 2020-08-24

- Added support for STBL files
- Added support for exporting XML files for the Deaderpool's STBL editor
- Added the ability to insert new record
- Added the ability to set the high-bit for groups
- Added the ability to translate from dictionaries created for other mods
- Improved export
- Fixed an error when starting the program if there are non-Latin characters in the path

## Version 0.4 - 2020-07-10

- Added Google Translate
- Trying to get rid of virus warnings in Avast antivirus

## Version 0.3 - 2020-07-04

- Added support for import XML files created with Deaderpool's STBL editor
- Attempt to fix some problems in the interface

## Version 0.2 - 2020-07-02

- Added support for simplified Chinese (CHS_CN)
