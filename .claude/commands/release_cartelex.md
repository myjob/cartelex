---
description: Release the public cartelex tree - prepend release notes to RELEASE.md, make docs/ names Windows-safe, run scripts/release_cartelex.sh, then commit, open and merge the release PR, sync the clone and create the GitHub release
argument-hint: "[--dry-run] [VERSION] [TARGET_DIR]"
allowed-tools: Bash(git log:*), Bash(git diff:*), Bash(git status:*), Bash(git tag:*), Bash(git shortlog:*), Bash(.venv/bin/python src/tools/md_name_cleanser.py:*), Bash(scripts/release_cartelex.sh:*), Bash(gh release view:*), Bash(gh release list:*), Bash(gh pr view:*), Read, Edit
---

Release celex-facts to the public cartelex clone. Arguments: `$ARGUMENTS`
(`--dry-run` stops after the rsync preview; `VERSION` such as `v0.2.2`;
`TARGET_DIR` is passed through to the script). Work through the steps in
order and stop at the first failure.

## 1. Release notes -> top of RELEASE.md

1. Read the top entry of `RELEASE.md`. Its `**Period:**` line ends with the
   date of the previous release; everything committed after that date is new.
   If the top entry already covers today's date (notes written earlier today),
   show it and ask whether to rewrite or keep it.
2. Collect the changes since that date:
   - `git log --since=<date> --no-merges --format='%h %ad %s' --date=short`
   - `git diff --shortstat $(git rev-list -1 --before=<date> HEAD) HEAD`
   - read the closed `- [x]` items in `ISSUES.md` that the commits cite (`#NNN`)
     and the design docs under `docs/` the commits touch, to describe what
     changed for a user rather than repeating commit subjects.
3. If no VERSION was given, propose the next patch version and ask.
4. Insert the new entry ABOVE the previous one, in the same shape as the
   existing entries:
   - `# vX.Y.Z — <title>`, then `**Period:**` (previous date (version) to
     today) and `**Scope:**` (commits, files changed, +/- lines)
   - a short prose intro relative to the previous release, `---`
   - `## Highlights` (bullets), `## New features` (tables and bullets per
     area), then fixes, breaking/config changes and known issues where the
     commits give material for them
   - cite issue numbers as `#NNN` and design docs as `%20`-encoded links
   - no emoji; wrap placeholders such as `<date>` in backticks
5. Never edit older entries. Show the new entry to the user.

## 2. Markdown file-name check

Run the `/md_name_cleanser` procedure on `docs/`:
1. `.venv/bin/python src/tools/md_name_cleanser.py --dry-run`
2. On any CONFLICT line stop and ask the user which file keeps the name.
3. Otherwise apply (`.venv/bin/python src/tools/md_name_cleanser.py`), then
   gate with `.venv/bin/python src/tools/md_name_cleanser.py --check`
   (must exit 0). Relay renames and rewritten link files.

## 3. Commit gate

`scripts/release_cartelex.sh` builds from `git archive HEAD`, so uncommitted
release notes and renames would NOT be published.
1. Show `git status --short`.
2. If `RELEASE.md` or anything under `docs/` is uncommitted, ask the user to
   commit (offer `/commit`); do not commit without their go-ahead. Do not
   continue until the tree the user wants released is committed.

## 4. Build the public tree

`TARGET` below is TARGET_DIR, default `~/a/cartelex`.

1. Pre-flight on TARGET. The build must land on a clean clone of the current
   `origin/main`, so the release commit holds only this release:
   - `git -C TARGET fetch origin`, then `git -C TARGET status --short` and
     `git -C TARGET rev-list --left-right --count main...origin/main`.
   - If the clone has uncommitted changes, or local `main` is ahead of
     `origin/main`, show them and stop. Ask the user how to handle them, and
     never discard them yourself.
   - Otherwise `git -C TARGET switch main && git -C TARGET pull --ff-only`.
2. Always preview first: `scripts/release_cartelex.sh --dry-run [TARGET_DIR]`.
   Relay the rsync changes (new / deleted / modified files) and every
   leak-scan WARNING line verbatim. A leak hit means a path should go into
   `PRUNE` or a `sub()` call in the script; suggest which.
3. If `--dry-run` was passed, stop here.
4. Otherwise ask for confirmation, then run `scripts/release_cartelex.sh [TARGET_DIR]`.

## 5. Commit and sync cartelex

`main` on the public repo is protected, so a release goes in through a
`release-X.Y.Z` branch and a pull request, as releases 0.2.1 and 0.2.2 did.
Pushing publishes the code, so ask once for the go-ahead before the first
push, and show the `git -C TARGET status --short` summary along with the
question.

1. `git -C TARGET switch -c release-X.Y.Z` (version without the `v`),
   `git -C TARGET add -A`, `git -C TARGET commit -m "release X.Y.Z"`.
2. `git -C TARGET push -u origin release-X.Y.Z`.
3. Write the notes file. It holds the new top entry of `RELEASE.md`, from its
   `# vX.Y.Z` line up to the line before the next `# v` heading, with the
   trailing `---` separator dropped. Write it to the session scratchpad:
   `awk 'NR>1 && /^# v/{exit} {l[++n]=$(0)} END{while(n && l[n] ~ /^(---)?[[:space:]]*$/) n--; for(i=1;i<=n;i++) print l[i]}' RELEASE.md > <notes>`.
   Its first line must be `# vX.Y.Z`.
4. `gh pr create -R myjob/cartelex --base main --head release-X.Y.Z
   --title "release X.Y.Z" --body-file <notes>`. Relay the PR URL.
5. Merge: ask the user whether to merge now with
   `gh pr merge <n> -R myjob/cartelex --merge`. If they decline, or the merge
   is refused (required review or checks), stop here and print step 5.6
   and section 6 as the follow-up commands for the user to run after the merge.
6. Sync: `git -C TARGET switch main && git -C TARGET pull --ff-only`. Check
   that `git -C TARGET rev-list --left-right --count main...origin/main` is
   `0 0`, then delete the merged local branch with
   `git -C TARGET branch -d release-X.Y.Z`.

## 6. GitHub release

1. Check the tag is new: `gh release view vX.Y.Z -R myjob/cartelex` must fail.
   If it exists, stop and show it.
2. `gh release create vX.Y.Z -R myjob/cartelex --target main
   --title "vX.Y.Z" --notes-file <notes> --latest`. This only runs after the
   merge in step 5, so the tag points at the merged release commit.
3. Relay the release URL, then confirm with `gh release list -R myjob/cartelex -L 3`.
