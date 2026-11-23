# IDF Compatibility Implementation Plan

Use executing-plans inline, with one fresh whole-change reviewer. User explicitly requested implementation after root-cause analysis; no repeat approval gate. No Git repository: code/SQLite backup and isolated test data replace worktree setup.

Spec: ../specs/2026-11-17-idf-compatibility-design.md

## Constraints and review focus

- Preserve raw symbol/extension records for native transfer and physical cuts.
- Do not infer a four-character known SKEY by searching arbitrary fields; read the structural suffix.
- Explicit locator geometry overrides standard symbol heuristics.
- Endpoint inference requires a unique compatible symbol, projected direction and continuous native pipe axis; ambiguous candidates stay unresolved.
- No writes to original inputs or production jobs and no production process termination.

## Tasks

1. Parser: add failing real/synthetic tests for501/502, extension columns, malformed/empty SKEY and fixed-width headers. Implement parsers/idf_fields.py and call from idf.py. Keep Record.text intact. Verify parser/native-cut regressions.
2. Locator: add failing tests for VTSW center and explicit locator precedence, ces21/21 and conservative terminal evidence (multiple symbols, broken axis, wrong direction, conflict, cross-page). Implement services/terminal_matching.py and integrate locating.py with shared-point rejection. Verify paired native fixtures.
3. Verify: run full backend, broad project-folder parse audit, isolated real-PDMS restoration of both project inputs and paired/native UI checks. One fresh-context read-only reviewer; Important/Critical findings one RED→GREEN fix pass. Archive evidence, confirm original/production data integrity and document restart requirements.
