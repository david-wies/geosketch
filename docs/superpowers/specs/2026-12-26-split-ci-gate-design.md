# Separate lint and test stages in CI

Status: approved 2026-12-26.

## Goal

Lint and tests report separately, so a lint failure no longer hides the test results. The gate also has fewer copies to keep in step.

## Approaches

- **Parallel `lint` and `test` jobs (chosen).** Both results always show. Each job installs the dependencies, which costs about 20 seconds more runner time.
- **`test` waits for `lint`.** Saves runner time when lint fails, but hides test results and makes every passing run slower.

## Design

- `ci.yml` has three jobs: `lint` (the eight static checks), `test` (`pytest --cov`) and `build-wheel`.
- In `lint`, a failed check does not stop the ones after it, so one run shows every failure. The checks are skipped if the dependencies fail to install.
- `release.yml` calls `ci.yml` as a reusable workflow in place of its own copy of the checks. The release job runs only if it passes.
- Only the release job can write to the repository, and its checkout does not save the token.
- `scripts/check.sh` takes `lint`, `test` or `all` (the default). Like CI, it runs every check and then reports the failures.

## Rollout

Branch protection on `main` requires a check called `lint-and-test`, which no longer exists. Right before the pull request merges, and once its checks pass, the required checks change to `lint`, `test` and `build-wheel`. Pull requests opened earlier must merge `main` to get the new checks.

## Left out

A virtual display for UI tests is #110. It belongs in the `test` job.
