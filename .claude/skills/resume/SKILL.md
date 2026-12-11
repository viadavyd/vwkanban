---
name: resume
description: Recover the state of VWKanban work after a fresh start, a lost context or a lost memory, then continue it. Use when the user types /resume, says "continue", "where were we", "pick up where you left off", or when you start in this repo without knowing what is in progress.
---

# /resume

Goal: know in under a minute what is in progress and what the next step is. Read state,
not code. Everything you need is in git, GitHub and `docs/backlog.md`.

## 1. Read the state (one batch of cheap commands)
```
git status -sb
git branch --show-current
git log --oneline -10
git log --oneline main..HEAD          # what this branch adds
git diff --stat main...HEAD           # files this branch touches
git stash list
grep -n '\[~\]' docs/backlog.md       # items someone started
gh pr list --author @me --state open  # if gh is installed
gh pr view --json number,state,reviewDecision,statusCheckRollup  # on a branch
```

## 2. Work out where you are
| What you see | Where you are | Next step |
|---|---|---|
| On `main`, clean, no `[~]` item | Nothing in progress | Ask the user what to do; offer the top of "Next" in the backlog |
| On `main`, a `[~]` item | Started, branch not checked out | `git branch -a` for a matching `feat/` or `fix/` branch; switch to it |
| Branch with uncommitted changes | Mid-build | Read the diff (`git diff`), then run that area's tests |
| Branch, committed, not pushed | Built, not shipped | Run the full gate, then push and open the PR |
| Open PR, CI red | Fixing CI | Read the failing job's log tail (`gh run view --log-failed`) and use the `fix` skill |
| Open PR, review comments | Addressing review | `gh pr view --comments`; fix each one, then reply |
| PR merged, item still `[~]` | Bookkeeping left | Move the item to Done with the PR number; switch back to `main` and pull |

## 3. Load only what the task needs
- The branch name and backlog line tell you the area. Read that area in `docs/map.md`
  and only the files it lists. Don't read the whole design or the whole codebase.
- Then continue with the skill the task belongs to (`feature`, `fix`, `new-op`,
  `new-key`, `migration`) from the step you reached.

## 4. Tell the user
In ≤5 lines: the task, what's done, what's left, and the next action. If the state is
ambiguous (two `[~]` items, a stale branch, a diff that doesn't match its item), ask
before changing anything. Never discard uncommitted changes or stashes.
