# Paired plotting repair implementation plan

> Use superpowers:executing-plans inline and a fresh whole-change review at the end.

Goal: reliable native paired-file annotations, with original layout preserved and missing mappings explicit.
Architecture: separate symbol extraction and component-local evidence from the existing exact/manual-first locator. Add a paired-input report and user-visible result counts; retain PDMS-only project templates.
Spec: ../specs/2026-11-16-paired-locating.md
Global constraints: source files and production database unchanged; no production service termination; no runtime dependency on old projects; isolated QA and backups (no Git repository).

1. RED native fixture tests: full26 original connections, page1 subset, dashed socket, anchor calibration, wrong-kind and ambiguous candidates. Implement focused symbol/port locator helpers; verify existing branch native/manual protections and sample regressions.
2. RED paired input/template/render tests: report reference coverage and page gaps, ignore project template, prevent zero-label false success; implement shared report and rendering checks. Existing source/cut geometry and human edits remain stable.
3. UI: display uploaded-layout mode and locator counts, show actual missing-map messages, select annotated preview after generation. Verify desktop/mobile and drawing flows in isolated browser; rebuild frontend.
4. Run full backend and targeted paired/native browser regression; review once, fix important findings with RED→GREEN; archive evidence and data-integrity proof.

Review focus: legend/dimension false positives; one symbol claimed twice; a partial drawing mistaken for a complete pipe; manual/reference priority; paired modes accidentally applying a project template or invoking PDMS.
