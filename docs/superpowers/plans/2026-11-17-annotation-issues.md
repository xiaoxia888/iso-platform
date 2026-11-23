# Annotation Issues Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline, with one fresh whole-change reviewer at the end.

**Goal:** Searchable, paginated batch annotation diagnostics with direct object repair and a reusable object-type contract.

**Architecture:** Pure object providers project job state; SQLite stores a replaceable current-state index and compact job summaries in the job transaction. Task/job query routes serve the common anomaly list; UI reuses existing task/workspace/table controls. Rendering records actual labelled weld IDs.

**Tech Stack:** FastAPI, SQLite, Python, React/shadcn, Playwright.

**Spec:** ../specs/2026-11-17-annotation-issues-design.md

## Global Constraints

- Preserve the 24-column business CSV, manual numbering/classification and original inputs.
- No production service termination or production task testing; use backups and isolated QA (no Git repository).
- Index/query interface accepts future object types without changing list schema; no empty support/component menus.
- Backend pagination and scoped CSV; missing position is not proof that a model object or sheet is absent.

## Review Focus

- Partial rendering misses a label even when a location exists: verify actual rendered IDs.
- A manual location fixes geometry but old output remains invalid: retain pending output state.
- Job/issue writes roll back together, and reparse removes obsolete objects.
- Missing legacy summaries backfill without changing job revision/updated_at.
- Thousands of pipelines query with SQL LIMIT and stable ordering, and CSV obeys the same filters.

### Task 1: Projection, transactional index, query and export

Files: services/annotations/{catalog,welds,index,query}.py; services/storage.py; services/jobs.py; API annotation routes; tests/test_annotation_issues.py.

Interfaces: project(job)->objects+summary; sync(database,job); AnnotationQueries.page(task_id,job_id,search,object_type,code,severity,page,limit), summary(job_ids), csv(...).

- [x] Write and observe failing tests for state distinctions, backfill, rollback, pagination, isolation, repair and future provider registration.
- [x] Implement providers and transaction hooks; run new tests and existing storage/task regressions.

### Task 2: Actual output audit and task aggregation

Files: rendering/export.py; services/job_execution.py; services/tasks.py; services/task_exports.py; tests/test_annotation_rendering.py.

- [x] Write failing tests for located-but-unlabelled objects and incomplete batch exports.
- [x] Record actual weld IDs and structured label issues, aggregate current summaries and include separate anomaly CSV; verify no zero-label false success.

### Task 3: Batch exception UI and repair navigation

Files: features/annotations/*; PipelineListDialog.tsx; TaskWorkspace.tsx; WeldTable.tsx; JobWorkspace.tsx; TasksPage.tsx; lib/types.ts,api.ts; frontend tests/annotation-issues.spec.ts.

- [x] Exercise failing UI expectations, then add summary links, server-paginated filters, CSV export and focused navigation.
- [x] Keep workspace height bounded; verify desktop/mobile and manual repair followed by regenerate.

### Task 4: Verify and deliver

- [x] Full backend suite, targeted batch/browser/native regression, frontend build.
- [x] One fresh-context whole-change review; one fix pass for important findings with regressions.
- [x] Archive evidence, verify production/input integrity, sync tested frontend/dist and stop own QA only.
