# Ledger — 2026-11-16-ep3d-weld-compatibility.md

- Setup: database backup and code.zip in data/backups/latest-ep3d-compat-backup.txt; no implementation from the interrupted attempt was present.
- Ruling: native means validated port connection data, not Q WELDTYPE (an output display option); PROCESS TRANSFERFILE does not restore a DESIGN model. Start with PDMS port semantics plus independently extracted EP3D extensions.
- Pre-flight: classification feeds row kind, identity, locator and numbering; all consumers must understand advanced kinds. Composite labels use base anchor codes before automatic shop/field suffixes.

- Final review: fresh read-only reviewer review_weld_compatibility returned five Important, no Critical/Minor. All five reproduced by RED tests and corrected: root/cut ID collision, explicit main seam hidden by wall root, mixed description predicates/uncertainty, reservations across edit APIs, tap following SW numbering.
- Final: corrected fractional root precision RED→GREEN; primary-source PDMS valve precedence RED→GREEN; WW/WS/WF status symbol versus connection mechanism RED→GREEN. Whole final backend 163/163 (72.782s); final browser 12/12 (1.5m), including actual PDMS 12-combination matrix; 22 unique browser scenarios covered across reviewed/final runs.
- Final: 100-IDF request timeout reproduced; shared immutable catalogue and exact/pattern indexes corrected repeated lookup cost. 100-IDF folder test passed (8.0s entire scenario); micro-benchmark 100 parse/build operations 0.239s.
- Final: new browser test initially read nonexistent GET /api/projects/{id}; corrected to assert the actual successful PUT response. Product save was successful; no API addition was needed.
- Ruling: internal tap follows sw prefix, counter, and duplicate scope (EP3D wrapper lines 72–79); advanced form exposes only so/boss/pad. No independent tap counter is advertised.
- Ruling: verified PDMS standard valves precede shape-only EP3D overrides. Concrete end evidence may supplement defaults. Cost: corrected classifications may differ from EP3D wildcard bugs.
- Ruling: native DESIGN/COCO collection and compiled iterator equivalence remain explicit boundaries; source-only conditions affecting ends warn for review. Cost: custom/ambiguous inputs require checking instead of a false claim of complete equivalence.
- Tasks 1–5: complete. Build, actual IDF, CSV, paired replay, physical cuts, manual editing and project persistence checked. Production data digest unchanged: 24 jobs / 1517 entities. Validated frontend build staged; existing backend needs a manual restart, production process not stopped.
- Evidence and exhaustive decisions: output/verification-weld-compatibility-20261116/result.md. No deferred minors.

- Tasks 1–4: catalogue 4 tests, connection 8 tests (including manual migration/native unknown RED→GREEN), numbering 6 compatibility tests; initial whole backend 152/152; frontend build passed. Latest manual migration adds 2 tests, full rerun pending.
- Ruling: update previous numeric-only composite expectations to source-confirmed full base codes; retain manual strings verbatim. Correct synthetic set-on fixture to a 45/46/47 tee; code-40 TESO is an OLET-shaped mapping in EP3D. Cost: existing automatic cut labels can change on reparse; human labels stay intact.
