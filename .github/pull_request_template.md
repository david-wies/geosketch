## Summary

<!-- What does this PR do? Link any related issues with "Closes #N". -->

## Changes

- 
- 

## Test plan

- [ ] Ran `./scripts/check.sh` — the lint stage (ruff check, ruff format, pylint, yamllint, pymarkdown, Markdown tables, mdformat, pyright) and the test stage (pytest with coverage) pass locally
- [ ] `git add`-ed any new files before running the gate (pylint/CI only sees tracked files)
- [ ] Manually verified the feature / fix on the canvas

## Checklist

- [ ] Branch is **not** `main` (all changes must come from a feature branch)
- [ ] New Python files include the Apache 2.0 license header
- [ ] `CLAUDE.md` updated if the domain model, layout, or commands changed
- [ ] No debug prints or commented-out code left in
