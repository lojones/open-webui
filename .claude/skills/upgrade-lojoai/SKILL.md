---
name: upgrade-lojoai
description: Upgrade LojoAI (the lojones/open-webui fork) to an upstream Open WebUI release, publish the new image to GHCR, and deploy it to Azure Container Apps. Use when asked to upgrade, update or bump LojoAI/Open WebUI, merge an upstream version into the fork, rebuild or push the LojoAI image, deploy LojoAI to Azure, or roll back a LojoAI deploy.
argument-hint: '[version, e.g. 0.14.3]'
---

# Upgrade LojoAI from upstream and deploy to Azure

```
upstream tag --upgrade.py--> lojoai-customization --push--> GHCR :latest
                                     |
                                     +--PR, merge commit--> main --push--> Azure Container Apps
```

GitHub Actions does the image build and the deploy. Do not build or push images locally;
`build-docker-image.ps1` targets an old Docker Hub repo that Azure does not use.

Run every command from the root of the `open-webui` repository, on `lojoai-customization`.

| Thing           | Value                                                        |
| --------------- | ------------------------------------------------------------ |
| Upgrade script  | `scripts/upgrade.py`, documented in `docs/lojoai-upgrade.md` |
| Fork / upstream | `lojones/open-webui` / `open-webui/open-webui`               |
| Branches        | `lojoai-customization` (builds image), `main` (deploys)      |
| Image           | `ghcr.io/lojones/open-webui:latest`                          |
| Image workflow  | `docker-lojoai-ghcr.yml`, about 6 min                        |
| Deploy workflow | `deploy-to-azure.yml`, about 1 min                           |
| Azure           | resource group `lojoweb-rg`, container app `openwebui-app3`  |
| Live site       | https://ai.loginjones.com                                    |

## Rules

- **Get the user's OK at the two gates below.** Gate 1 is before the push, gate 2 before the merge to `main`.
- **Treat the push to `lojoai-customization` as able to reach production.** It overwrites `:latest`, the
  tag the live app references, and the app scales to zero. Whether a cold start re-pulls the tag has not
  been verified, so the backup comes before the push, not before the deploy.
- **Database migrations run at container startup** and there is no staging database. Rolling back the
  image does not roll back the schema.
- **Never merge to `main` before the image build for that exact commit has succeeded.** The deploy starts
  immediately and would ship the old `:latest`.
- **Merge the PR with a merge commit, never squash or rebase.** A squash drops the shared history and
  makes the next upgrade PR conflict.
- Never print secret values. Do not dump the full `az containerapp show` output or its `env` values; query
  names only.
- This repository is public. Never commit credentials, database dumps or production logs to it.

## 1. Preflight (read-only)

If no version was given, propose the latest stable release and confirm it.

```bash
gh release list -R open-webui/open-webui -L 5
gh auth status && az account show --query name -o tsv
curl -sS -m 120 https://ai.loginjones.com/api/version    # current version; may cold start

git status --short                                       # must be empty
git fetch --no-tags origin
git log --oneline origin/lojoai-customization..lojoai-customization   # must be empty
```

If there are uncommitted changes or unpushed commits, stop and ask; `upgrade.py` will refuse to run.

Record the rollback image. `main`'s builds are tagged `git-<short sha>`:

```bash
ROLLBACK_TAG="git-$(git rev-parse --short=7 origin/main)"
docker buildx imagetools inspect "ghcr.io/lojones/open-webui:$ROLLBACK_TAG" --format '{{.Manifest.Digest}}'
```

Note the tag and digest in your reply; shell variables do not survive between tool calls. If the tag is
missing, use the version tag instead (for example `:0.13.5`).

Dry-run the merge without touching the working tree:

```bash
V=0.14.3   # target version
git fetch --no-tags upstream "refs/tags/v$V"
git merge-tree --write-tree --name-only origin/lojoai-customization FETCH_HEAD   # lists conflicts
git diff --name-status origin/lojoai-customization FETCH_HEAD -- backend/open_webui/migrations/versions
git show FETCH_HEAD:CHANGELOG.md | less -FX   # read every version between current and target
```

Look in the changelog for breaking changes, new required environment variables, and destructive or
one-way migrations. New environment variables for production go in `deploy-to-azure.yml`. Some existing
ones (`WEBUI_NAME`, `WEBUI_LOGO_URL`, Google Drive settings) are set only on the Azure app; the deploy
workflow leaves them in place on update, but would not recreate them if the app were deleted.

### Gate 1

Report: current and target version, expected conflicts, new migrations, breaking changes, rollback image.
Then ask the user to confirm that a database backup exists and that you may merge and push.

The database is Supabase Postgres. Either the user confirms a recent backup in the Supabase dashboard, or,
with their explicit OK to read the production credential, take a dump outside any Git repository:

```bash
mkdir -p ~/backups && umask 077
pg_dump "$(az containerapp secret show -g lojoweb-rg -n openwebui-app3 --secret-name database-url --query value -o tsv)" \
  -Fc -f ~/backups/lojoai-$(date +%Y%m%d-%H%M%S).dump
```

`pg_dump` must be at least the server's major version and needs a session connection (Supabase's
transaction pooler, port 6543, does not work). Check the result with `pg_restore --list <file>`.
The app also has a `PGVECTOR_DB_URL`; if that is a different database, back it up too.

## 2. Merge upstream, check, push

Merge locally first. Nothing is pushed:

```bash
python3 scripts/upgrade.py <version> --no-push
```

The script stops rather than discard uncommitted changes or unpushed commits. If it does, show the user
what it listed and ask. It also switches `origin` and `upstream` to HTTPS and runs `gh auth setup-git`.

### If it stops on conflicts

Resolve them: take upstream's changes, and re-apply only the fork's
customizations:

| File                                                                             | Keep from the fork                                                                                                                                                                                              |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Dockerfile`                                                                     | An 8 GB Node heap, or the image build runs out of memory. If upstream has `ARG NODE_OPTIONS`, use `ARG NODE_OPTIONS="--max-old-space-size=8192"`                                                                |
| `src/app.html`                                                                   | `<title>LojoAI</title>` and default theme `'light'`; keep upstream's new tags and conditions around them                                                                                                        |
| `src/lib/constants.ts`                                                           | `APP_NAME = 'LojoAI'`                                                                                                                                                                                           |
| `backend/open_webui/env.py`                                                      | Nothing: take upstream's version. The fork's `WEBUI_NAME` / `WEBUI_FAVICON_URL` block is overridden by upstream's definitions further down. The live name comes from the `WEBUI_NAME` variable on the Azure app |
| `static/`, `backend/open_webui/static/`                                          | LojoAI icons, logos, splash images, `site.webmanifest`                                                                                                                                                          |
| `scripts/upgrade.py`, `docs/lojoai-upgrade.md`, `.claude/skills/upgrade-lojoai/` | The upgrade tooling itself                                                                                                                                                                                      |
| `.github/workflows/`                                                             | `docker-lojoai-ghcr.yml`, `deploy-to-azure.yml`; `release-pypi.yml` stays deleted                                                                                                                               |

For anything outside this table, prefer upstream; ask if the fork's intent is unclear.

```bash
git diff --check                # no conflict markers left
git add <resolved files>
git commit -m "Merge upstream v<version> into lojoai-customization"
```

To give up: `git merge --abort`.

### Check the customizations survived

Do this before pushing, after clean merges too:

```bash
grep '"version"' package.json
grep -n 'NODE_OPTIONS' Dockerfile
grep -n "APP_NAME = " src/lib/constants.ts
grep -nE "<title>|localStorage.theme = 'light'" src/app.html
ls .github/workflows/docker-lojoai-ghcr.yml .github/workflows/deploy-to-azure.yml scripts/upgrade.py
```

Commit any fixes on `lojoai-customization`.

### Push and open the PR

This starts the image build. Run the script again without `--no-push`:

```bash
python3 scripts/upgrade.py <version>
```

It sees that the branch already contains the tag, lists the unpushed commits, pushes them, and opens (or
finds) the PR to `main`.

## 3. Wait for the image

Watch the run for the pushed commit, not just the newest run. Run the watch in the background.

```bash
SHA=$(git rev-parse origin/lojoai-customization)
gh run list -R lojones/open-webui -w docker-lojoai-ghcr.yml -c "$SHA" --json databaseId,status,conclusion
gh run watch <run-id> -R lojones/open-webui --exit-status
```

On failure: `gh run view <run-id> -R lojones/open-webui --log-failed`. A heap out-of-memory error means the
`NODE_OPTIONS` customization was lost. Fix on `lojoai-customization`, push, and wait for the new run.

## 4. Merge to main, which deploys

```bash
gh pr list -R lojones/open-webui --head lojoai-customization --base main --json number,url,mergeable,headRefOid
gh pr checks <number> -R lojones/open-webui
```

- `headRefOid` must equal the commit whose image was built.
- `Frontend Build` ("Ensure working tree is clean") and `Python CI` (Ruff format) also failed on the 0.13.5
  deploy. Those formatting failures do not block; look into any other failure.
- If the PR is `CONFLICTING`, an earlier squash merge is the likely cause. Run
  `git log --no-merges --oneline origin/lojoai-customization..origin/main`. If that shows only old squashed
  deploys, `git merge -s ours origin/main` on `lojoai-customization` records them without changing files;
  push and repeat step 3. If it shows real work, do a normal merge instead.

### Gate 2

Say that the image is built and that merging deploys to production and runs the migrations. Ask for the OK.

```bash
gh pr merge <number> -R lojones/open-webui --merge    # never --squash; never --delete-branch
MERGE_SHA=$(gh pr view <number> -R lojones/open-webui --json mergeCommit --jq .mergeCommit.oid)
gh run list -R lojones/open-webui -w deploy-to-azure.yml -c "$MERGE_SHA" --json databaseId,status,conclusion
gh run watch <run-id> -R lojones/open-webui --exit-status
```

To redeploy the current `:latest` without a merge:
`gh workflow run deploy-to-azure.yml -R lojones/open-webui --ref main -f environment=production`.

The push to `main` also starts upstream's `docker.yaml` (about 15 min), which rebuilds `:latest` from the
same code and publishes the `git-<sha>` tag used for the next rollback. Its `copy-to-dockerhub` jobs always
fail because the fork has no Docker Hub credentials; only `merge (main)` needs to pass.

## 5. Verify

A green deploy run only means Azure accepted the update. Check the app itself:

```bash
az containerapp show -g lojoweb-rg -n openwebui-app3 \
  --query '{latest:properties.latestRevisionName,ready:properties.latestReadyRevisionName}' -o json
curl -sS -m 120 -o /dev/null -w '%{http_code}\n' https://ai.loginjones.com/health
curl -sS -m 30 https://ai.loginjones.com/api/version
az containerapp logs show -g lojoweb-rg -n openwebui-app3 --type console --tail 100
```

Done means: `latest` equals `ready` and is the new `rev-<timestamp>`, health is 200, the version is the
target, and the logs show no migration errors or tracebacks. Startup can take several minutes while
migrations run. If the version is still the old one, the deploy picked up a stale image: confirm step 3
succeeded, then redeploy.

Ask the user to sign in and check chat history, sending a message, and the LojoAI branding. Report the old
and new versions, the revision name, the PR and the rollback image.

## Rollback

Reactivating an old revision is not a rollback: they all reference `:latest`. Deploy the image recorded
in step 1, after the user approves:

```bash
az containerapp update -g lojoweb-rg -n openwebui-app3 \
  --image ghcr.io/lojones/open-webui@<rollback digest> \
  --revision-suffix "rollback-$(date +%Y%m%d-%H%M%S)"
```

If the new version ran migrations, the old code may not work with the new schema. Restoring the backup
loses everything written since it was taken, so explain that and let the user decide; fixing forward is
often better. The next deploy workflow run switches the app back to `:latest`.
