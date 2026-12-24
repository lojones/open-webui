# Open WebUI Fork Upgrade Tool

`scripts/upgrade.py` is a helper script that upgrades the
[`lojones/open-webui`](https://github.com/lojones/open-webui) fork to a selected
upstream release tag from
[`open-webui/open-webui`](https://github.com/open-webui/open-webui), then pushes
the result and (optionally) opens a pull request.

It exists so the upgrade-from-upstream workflow is repeatable and does not rely
on remembering the exact git/`gh` incantations each time.

Run it from the root of this repository. The `upgrade-lojoai` skill in
`.claude/skills/` wraps it with the image build, Azure deploy and rollback steps.

---

## What it does (high level)

Given an upstream version (for example `0.10.2`), the script will:

1. Make sure the fork is cloned locally (or reuse an existing clone).
2. Point `origin` at the fork and `upstream` at the official repo.
3. Check out the customization branch (`lojoai-customization`).
4. Fetch the requested upstream tag and merge it into the customization branch.
5. Push the customization branch to the fork.
6. Open (or reuse) a pull request from `lojoai-customization` → `main`
   (unless `--no-pr` is given).

---

## Prerequisites

Before running the script you need:

- **Python 3** (standard library only — no packages to install).
- **`git`** on your `PATH`.
- **GitHub CLI (`gh`)** on your `PATH`, and authenticated:
  ```bash
  gh auth login
  gh auth status
  ```
  The script runs `gh auth status` and `gh auth setup-git` for you, so Git will
  use `gh`'s HTTPS credentials automatically.
- **Git identity** configured (`user.name` and `user.email`), either globally or
  in the target repo. The script will stop with a clear message if these are
  missing:
  ```bash
  git config --global user.name "Your Name"
  git config --global user.email "your-email@example.com"
  ```

---

## Usage

```bash
python3 scripts/upgrade.py <version> [--directory <path>] [--no-push] [--no-pr]
```

### Arguments

| Argument      | Required | Default         | Description                                                                                          |
| ------------- | -------- | --------------- | ---------------------------------------------------------------------------------------------------- |
| `version`     | yes      | —               | Upstream version to merge. Accepts `0.10.2` or `v0.10.2` (normalized to `v0.10.2`). Must be numeric. |
| `--directory` | no       | this repository | Repository to upgrade; cloned if it does not exist.                                                  |
| `--no-push`   | no       | off             | Merge locally and stop, so you can check the result. Run again without it to push.                   |
| `--no-pr`     | no       | off             | Push the customization branch without creating a pull request.                                       |

### Examples

Upgrade to `v0.10.2` and open a PR (default behavior):

```bash
python3 scripts/upgrade.py 0.10.2
```

Use a specific clone location:

```bash
python3 scripts/upgrade.py v0.10.2 --directory ~/repos/open-webui
```

Merge locally, check the result, then push and open the PR:

```bash
python3 scripts/upgrade.py 0.10.2 --no-push
# check the merge, commit any fixes
python3 scripts/upgrade.py 0.10.2
```

Merge and push only, no pull request:

```bash
python3 scripts/upgrade.py 0.10.2 --no-pr
```

---

## Step-by-step: what the script performs

### 1. Verify prerequisites and GitHub auth

- Confirms `git` and `gh` are installed.
- Runs `gh auth status` to confirm you are logged in.
- Runs `gh auth setup-git` so Git uses `gh`'s credentials for HTTPS pushes.
- Confirms `git user.name` and `user.email` are set.

### 2. Prepare the repository (`prepare_repository`)

- If the target directory does **not** contain a clone, it runs:
  ```bash
  git clone --no-tags https://github.com/lojones/open-webui.git <directory>
  ```
- If the directory already exists as a clone, it is reused as-is.
- Ensures `origin` points at the fork (`lojones/open-webui`).
- Ensures `upstream` points at the official repo (`open-webui/open-webui`),
  adding the remote if missing.
- Runs `git fetch --no-tags origin --prune` to refresh fork refs.

> Note: tags are intentionally **not** fetched (`--no-tags`) to avoid pulling in
> upstream tags that could collide with local naming.

### 3. Check out the customization branch (`checkout_dev_branch`)

The customization branch is `lojoai-customization`.

- If `origin/lojoai-customization` exists, it force-resets the local branch to
  match the remote:
  ```bash
  git checkout -B lojoai-customization origin/lojoai-customization
  ```
- If it does **not** exist yet, it creates it from `origin/main`:
  ```bash
  git checkout -B lojoai-customization origin/main
  ```

Local work is never discarded. The script stops if there are uncommitted changes
to tracked files, an unfinished merge, or unpushed commits on
`lojoai-customization`. The one exception is when those unpushed commits already
contain the requested version (after `--no-push` or a resolved conflict): the
script then keeps them and carries on to the push.

### 4. Merge the upstream tag (`merge_tag`)

- Fetches **only** the requested tag from upstream into `FETCH_HEAD` (without
  creating a local tag):
  ```bash
  git fetch --no-tags upstream refs/tags/v0.10.2
  ```
- Merges it into the current branch:
  ```bash
  git merge --no-edit FETCH_HEAD
  ```

#### If the merge has conflicts

The script lists the conflicted files and exits non-zero. Nothing has been pushed.
Resolve them, commit, and run the script again:

```bash
# edit the conflicted files...
git add <resolved-files>
git commit -m "Merge upstream v0.10.2"
python3 scripts/upgrade.py 0.10.2   # pushes and opens the PR
```

To abandon the merge instead:

```bash
git merge --abort
```

### 5. Push the customization branch (`push_dev_branch`)

Skipped when `--no-push` is set; the script stops here.

```bash
git push -u origin lojoai-customization
```

### 6. Create or reuse the pull request (`create_or_find_pull_request`)

Skipped when `--no-pr` is set. Otherwise:

- Lists open PRs in `lojones/open-webui` with head `lojoai-customization` and
  base `main`. If one already exists, its URL is printed and no new PR is made. If this
  script created it for another version, its title and description are updated.
- Refreshes `origin/main`, then counts commits between `origin/main` and
  `origin/lojoai-customization`.
- If there are **no** differing commits, it reports that no PR is needed.
- Otherwise it creates a PR titled `Upgrade Open WebUI to v0.10.2` with a short
  body linking to the upstream source.

---

## Key constants

These are defined at the top of `scripts/upgrade.py` and can be edited if the fork,
branches, or upstream ever change:

| Constant            | Value                                          |
| ------------------- | ---------------------------------------------- |
| `FORK_URL`          | `https://github.com/lojones/open-webui.git`    |
| `UPSTREAM_URL`      | `https://github.com/open-webui/open-webui.git` |
| `GITHUB_REPOSITORY` | `lojones/open-webui`                           |
| `DEV_BRANCH`        | `lojoai-customization`                         |
| `MAIN_BRANCH`       | `main`                                         |

---

## Quick reference (the commands you'll actually type)

```bash
# 1. Make sure you're authenticated to GitHub
gh auth status

# 2. Run the upgrade (e.g. to v0.10.2)
python3 scripts/upgrade.py 0.10.2

# 3. If a merge conflict happens, resolve it, then:
git add .
git commit -m "Merge upstream v0.10.2"
python3 scripts/upgrade.py 0.10.2
```

---

## Notes & gotchas

- The script always operates on the **`lojoai-customization`** branch and opens
  PRs against **`main`**. It never commits directly to `main`.
- The script refuses to run over uncommitted changes or unrelated unpushed
  commits. Commit, stash or push your work first.
- Pushing `lojoai-customization` starts the image build, which overwrites the
  `:latest` image. Use `--no-push` to check the merge first.
- Tags are deliberately not fetched to keep the local repo clean and avoid
  name collisions; only the specific requested tag is fetched via `FETCH_HEAD`.
- The script is safe to re-run: it reuses an existing clone, reuses an existing
  open PR, and skips PR creation when there is nothing new to merge.
- All commands the script runs are printed (prefixed with `$ `) so you can see
  exactly what is happening and reproduce steps by hand if needed.
