# Maintainer Guide

LayerPal is maintained by [@pcamp96](https://github.com/pcamp96) (Patrick Campanale). This page covers repository setup and releases.

## Branch Protection Setup

To protect the `main` branch, go to **Settings > Rules > Rulesets > New ruleset > New branch ruleset**.

### Step 1: Basic Settings

| Field | Value |
|-------|-------|
| Ruleset name | `Protect main` |
| Enforcement status | `Active` |

### Step 2: Bypass List (optional)

Add yourself (`@pcamp96`) to bypass if you want to push directly in emergencies.
Set "Always" or "Pull requests only" based on preference.

### Step 3: Target Branches

Click **Add target** > **Include by pattern** and enter: `main`

### Step 4: Branch Rules

Enable these rules:

**Restrict deletions** - Prevents branch deletion

**Require a pull request before merging**
- Required approvals: `1`
- [x] Dismiss stale pull request approvals when new commits are pushed
- [ ] Require review from Code Owners (optional)
- [x] Require approval of the most recent reviewable push

**Require status checks to pass**
- [x] Require branches to be up to date before merging
- Add this one status check (it appears after CI runs once):
  - `CI Result`
- `CI Result` passes only when every gating job in `ci.yml` passed or was
  skipped, so new jobs are added to its `needs:` list, not to the rule.

**Block force pushes** - Prevents history rewriting

### Optional (stricter)

- [ ] Require conversation resolution before merging
- [ ] Require signed commits
- [ ] Require linear history

## CI Workflow

The CI workflow (`.github/workflows/ci.yml`) runs on:
- All pull requests to `main`
- All pushes to `main`

Pull requests into `dev` don't trigger it: the full suite runs locally
during review. PRs by the repository owner skip every job.

### Jobs

| Job | Purpose | Counts for `CI Result` |
|-----|---------|------------------------|
| `backend-lint` | Ruff linting + format check | Yes |
| `backend-typecheck` | basedpyright against the baseline (pinned env, `requirements-typecheck.lock`) | Yes |
| `backend-security` | pip-audit | No (warning: it also fails on advisories with no fix) |
| `backend-tests` | Backend tests, 4 shards | Yes |
| `spoolbuddy-tests` | SpoolBuddy daemon tests | Yes |
| `backend-postgres-upgrade` | Upgrade from older releases on PostgreSQL | Yes |
| `frontend-lint` | ESLint + knip | Yes |
| `frontend-security` | npm audit, fails on fixable high/critical | Yes |
| `frontend-typecheck` | TypeScript compilation | Yes |
| `frontend-tests` | Vitest unit tests | Yes |
| `frontend-build` | Vite production build | Yes |
| `docker-backend-tests` | Backend tests in the Docker image, 4 shards | Yes |
| `docker-test` | Docker image build, container health and API checks | Yes |
| `ci-result` | Fails unless every job above marked Yes passed or was skipped | Required |

### Fixing CI Failures

**Backend lint failures:**
```bash
ruff check --fix backend/
ruff format backend/
```

**Frontend lint failures:**
```bash
cd frontend
npm run lint -- --fix
```

**Frontend type errors:**
```bash
cd frontend
npm run typecheck
# Fix the errors shown
```

**Frontend test failures:**
```bash
cd frontend
npm run test:run
# Fix failing tests
```

## CODEOWNERS

`.github/CODEOWNERS` requests a review from `@pcamp96` for every change. Add more owners there by path if the project grows.

## Releases

`.github/workflows/release.yml` builds every release: the Docker image on `ghcr.io/pcamp96/layerpal`, the signed Windows installer, and the GitHub release. Read the comments at the top of that file for the details.

- **Stable and beta:** set `APP_VERSION` in `backend/app/core/config.py`, merge, then push a matching tag (`git tag v1.4.0b2 && git push origin v1.4.0b2`). The tag must match `APP_VERSION`, because the in-app updater compares the two.
- **Daily:** runs on a schedule from `main` while `APP_VERSION` is a beta, and only when `main` has new commits. Run the workflow by hand for an extra one.
- **`main` image:** `.github/workflows/publish-ghcr.yml` publishes `ghcr.io/pcamp96/layerpal:main` on every push to `main`.

If Bambu Studio has updated its HMS files since the last release, run `python scripts/generate_hms_catalog.py /path/to/BambuStudio` before tagging and review the diff of `backend/app/data/hms_catalog.json`.

`CHANGELOG.md` is Bambuddy's changelog, carried over from upstream. Leave it as it is; the release workflow quotes its section for the release's base version in the GitHub release notes.

## Upstream merges

`upstream` points at `https://github.com/maziggy/bambuddy.git`. Merge its releases into `main` periodically and keep LayerPal's changes in the driver layer and per-brand modules so the merges stay small.
