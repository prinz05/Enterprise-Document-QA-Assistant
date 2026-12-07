---
name: release
description: Prepare a release branch (version bump + CHANGELOG), or after the user has merged it, tag the release and draft the GitHub release notes.
disable-model-invocation: true
argument-hint: "<x.y.z> | tag <x.y.z>"
---

# /release

`$ARGUMENTS` is either `x.y.z` (prepare) or `tag x.y.z` (after merge). If no version is given,
read the current one from `backend/app/__init__.py`, look at "Unreleased" in `CHANGELOG.md`,
suggest the next version (new features → minor, fixes only → patch) and ask before going on.

## Rules

- No AI attribution anywhere: no `Co-Authored-By`, no "Generated with Claude Code", in commits, tags
  or release notes.
- `main` is protected (PR required, squash merge). Push branches only; the user opens and merges the PR.
- Never force-push, rewrite history, delete branches or move existing tags.
- The version is written in exactly one place: `__version__` in `backend/app/__init__.py`.

## Prepare (`/release x.y.z`)

1. Check: working tree clean, on `main`, `git pull --ff-only` done, tag `vx.y.z` doesn't exist,
   and "## Unreleased" in `CHANGELOG.md` has entries. Stop and report if any fails.
2. `git switch -c release/x.y.z`
3. In `CHANGELOG.md`, rename `## Unreleased` to `## x.y.z - YYYY-MM-DD` (today). Leave the entries as
   they are, except fix obvious typos — show any wording change to the user.
4. Set `__version__ = "x.y.z"` in `backend/app/__init__.py`.
5. Run `backend/tests/test_version.py` (with `LLM_PROVIDER=fake`) and suggest `/check` before pushing.
6. Commit as `Release x.y.z` (only those two files), push with `git push -u origin release/x.y.z`.
7. Give the user the PR link GitHub printed and the PR text: title `Release x.y.z`, body = the
   changelog section.

## Tag (`/release tag x.y.z`) — only after the user says the PR is merged

1. `git switch main && git pull --ff-only`. Confirm `backend/app/__init__.py` says `x.y.z` and the
   CHANGELOG has the `x.y.z` heading; stop if not (the PR isn't merged yet).
2. `git tag -a vx.y.z -m "Release x.y.z"` on that commit, then `git push origin vx.y.z`.
3. Print release notes for the user to paste into the GitHub release (they publish it): the
   changelog section for x.y.z, unchanged.
4. Ask before deleting the merged `release/x.y.z` branch.
