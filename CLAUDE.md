# Version
3

# Coding Rules (Pointer)

This project's rules live in two files in the project root:

- `CODING_RULES.md` — code quality and conventions. BINDING for all code work in
  this repository, always.
- `IMPLEMENTATION_FLOW.md` — the end-to-end flow to follow when planning and
  implementing a change (checks, gates, Definition of Done).

MANDATORY: Before writing or editing ANY code, you MUST Read BOTH files in full
**in the current session**. Do not rely on memory of a previous session, a
summary, or partial reads.

If you are about to make a code change and have not read both files in this
session: STOP, read them, then continue.

An external tool may orchestrate the implementation itself. When a skill or run
states that the implementation is orchestrated, ignore `IMPLEMENTATION_FLOW.md`
entirely — the orchestrator runs those steps as its own phases. `CODING_RULES.md`
stays binding either way.

Next to `CODING_RULES.md`, apply also writes `CODING_RULES_PLAN.md`,
`CODING_RULES_REVIEW.md` and `CODING_RULES_CODE.md`. When an orchestrator's run
instructions name one of these step files, that file replaces `CODING_RULES.md`
for that run; without such an instruction, `CODING_RULES.md` stays binding in full.

Do not inline rules back into this file and do not use `@import` for either file —
they are intentionally referenced, not imported.


# graphify scan root

This project's graphify graph is built from `src/` only:
`/graphify src --directed` (run from the repo root, writes the live graph to `graphify-out/`).
Never `/graphify .` — it drags in `*.md` and forces the paid LLM pass.

## Code Analysis

After a feature, a finished plan, or a bug fix, run the changed-files analyzer and fix every reported issue before considering the work complete.

**Changed-files run (default):**

```bash
powershell -Command "cd 'D:\GIT\BenjaminKobjolke\intelephense-lsp-mcp'; cmd /c '.\tools\analyze_changed_and_new_files.bat'"
```

This uses `--only-changed`, so the report is filtered to new or modified files compared with Git `HEAD`, including untracked files. Project-wide analyzers can still run; only the report is filtered.

**Full run (whole-project audits):**

```bash
powershell -Command "cd 'D:\GIT\BenjaminKobjolke\intelephense-lsp-mcp'; cmd /c '.\tools\analyze_code.bat'"
```

Use the full run for explicit audits, exception maintenance, before a release or merge, after refactors that touch shared code, or when the working tree is clean compared with `HEAD`.

Results are written to `code_analysis_results/` as per-rule CSV files. A missing CSV means that rule found nothing. Fix reported issues before committing.
