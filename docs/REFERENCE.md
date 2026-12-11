# Reference: where the old code lives

v4.0.0 is a rebuild (D32). Nothing below is the base of v4; it is reference material.
Take ideas, tests and bug knowledge from it; when a file is copied, the commit message says why.

| Source | How to read it | What is worth taking |
|---|---|---|
| ArCoN v2.5 (the original Bash tool) | `legacy/v2.5/` in this repo (`setup.sh`, `pacs.txt`, `README.md`, byte-identical to `MrFedai/ArCoN` 771fb48) | The feature set and intent (registry source F01–F33), package lists, menu structure. Its unsafe operations are `fix`, not ported (rule 2). |
| FAI_LinOP v3.1.0 (Python, previous line) | `git show v3.1.0:<path>` | `core/` runner, journal and profile ideas; package mapping data; D18 golden tests; docs `AUDIT.md`, `PRIOR_AUDIT.md`, `FEATURE_MATRIX.md` (registry rows that must not drop, D36), `PACKAGE_REVIEW.md`, `PACKAGE_CATALOG.md`, `TESTING.md`, `MIGRATION.md`; CI container matrix (`.github/workflows/`). Verify before trusting. |
| Staged-flow tag (was branch `archive/kademeli-kurulum` until 2026-12-11) | `git show archive-kademeli-kurulum:<path>` | D30 staged per-module flow, D31 Linux-only cleanup, module package requests, font requirement for Terminator. |
| ArCoN Bash `v3.0` branch (2026-09-23) | `git -C <ArCoN clone> show origin/v3.0:<path>` | Bug-fix knowledge, `data/packages.catalog`, `data/optimizations.catalog` (re-verify), bats tests as behaviour spec (D17). Many docs it links do not exist. |

Never delete or rewrite: tag `v2.5.0`, tag `v3.1.0`, tag `archive-kademeli-kurulum`, ArCoN branch `v3.0`.
