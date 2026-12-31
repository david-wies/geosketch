---
name: merge-pr
description: Required pre-merge checks and post-merge cleanup for a GeoSketch PR — CI freshness, merging main into the branch first, checking main's CI afterwards, deleting the merged branch, pruning tracking refs, and removing any git worktree that held the branch. Load before merging any PR, right after `gh pr merge`, or when cleaning up a merged branch or worktree.
---

# Merging a PR

Merge only when asked, and only once every gate in `CLAUDE.md` is met: the PR
review and its Test Plan, the linked issue's Acceptance Criteria and Definition
of Done, and the "Git workflow" rules.

## Before merging

1. **Bring the branch up to date.** Check whether `main` has commits the branch
   lacks:

   ```sh
   git fetch origin
   git merge-base --is-ancestor origin/main <branch> && echo "up to date"
   ```

   If it does, merge `main` into the branch with a merge commit, never a rebase.
   Resolve any conflicts, run `./scripts/check.sh`, push, and wait for CI on the
   new head.

2. **Confirm CI is green on the current head.** Every check in
   `gh pr checks <N>` must have finished and passed.

3. **Confirm the green run is recent.** `requirements-dev.txt` pins the
   packages that `lint` and `test` use, but `build-wheel` installs the newest
   NumPy, SciPy, Shapely and matplotlib, so a new release can still break it.
   If the run is more than a day old, rerun it with `gh run rerun <run-id>` and
   wait for green.

## Merge

Use a merge commit pinned to the head that was reviewed and passed CI:

```sh
gh pr merge <N> --merge --match-head-commit <reviewed-head-sha>
```

## After merging

1. Confirm that `main`'s own CI run on the merge commit passes. If it fails,
   report it and fix it on a new branch from `main`.

2. If a git worktree held the branch, remove it from the main checkout before
   deleting the branch:

   ```sh
   git worktree list
   git worktree remove <worktree-path>  # no --force: refuses if it has changes
   git worktree prune
   ```

   If removal is refused because of uncommitted or untracked files, show them to
   the user and ask before discarding anything.

3. Clean up the local repo:

   ```sh
   git switch main
   git pull --ff-only origin main
   git branch -d <branch>     # -d, not -D: refuses an unmerged branch
   git fetch --prune origin   # GitHub deletes the remote branch on merge
   ```

   Uncommitted changes unrelated to the PR carry across the switch; leave them
   alone.
