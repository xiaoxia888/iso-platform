# Weld compatibility implementation plan

> Use superpowers:executing-plans inline, then one fresh whole-change reviewer.

Goal: PDMS-compatible per-port classification and verified EP3D-inspired numbering, independent of installed source software.
Architecture: a literal SKEY importer and bundled snapshot feed a domain resolver; connection identification is separate from numbering and display. Existing jobs persist human edits.
Spec: ../specs/2026-11-16-ep3d-weld-compatibility.md

Global constraints: no changes to EP3D/PDMS installations, no production job mutations, no production process termination; backups and isolated QA (repository has no Git).

1. SKEY catalogue: RED extraction/condition/override tests; implement services/skey_extraction.py and domain/skeys.py with built-in data snapshot. Verify imports never execute Lua.
2. Connection resolver: RED per-port, explicit SW/SC, flange-face, wall root and native override tests; implement domain/connections.py and integrate welds/branches/locators. Preserve physical identity and human edits.
3. Numbering: RED same-prefix group, all/none counters, full endpoint code, reverse traversal, manual and no-anchor cases; implement numbering/rules, retain two order modes and physical cuts.
4. UI/import/export: extend common type labels and optional advanced prefixes, update explanations, import validation and table mapping; build and browser verify.
5. Regression: backend suite, isolated real IDF/native draw and rule matrix, CSV/manual reparse; capture evidence. Fresh reviewer checks changes, fix important findings and rerun relevant suite.

Review focus: conditional SKEY ambiguity; coincident wall-root and adjacent weld; mixed flange/neck port order; manual identity after kind correction; pipe-end composites and collision handling.
