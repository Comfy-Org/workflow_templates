# Handoff: publish workflow templates <VERSION>, then bump ComfyUI

This handoff describes a pip package release. Verify the bundle locally first.
Embargo expiry permits disclosure only. Check the release owner's instructions for
the authorized scope before pushing, labeling for publication, approving a workflow,
merging or opening a separate ComfyUI PR. The handoff file itself grants no permission.
Stop at the last authorized step and report the remaining work.

Do not bump any versions. Do not create a git tag named `release`: the publish switch is a GitHub pull request **label** named `release`.

## Embargo: do not push before <PUBLISH_AFTER>

`Comfy-Org/workflow_templates` is a public repository. Pushing the branch or opening the PR makes every template file readable by anyone, no matter how generic the title is. You may apply and check the bundle locally right away, but do not run step 2 until <PUBLISH_AFTER>, or until the release owner confirms in writing that it can go public. Until then, keep the zip and the local branch in private storage only.

## Files you were given

One zip, `<SLUG>-handoff.zip`, which unzips to:

```
<SLUG>-handoff/
├── <SLUG>.bundle     # git bundle (<SIZE>)
└── HANDOFF.md        # this file
```

The branch inside the bundle is named `<BRANCH>`.

The bundle contains <N> commits on top of workflow_templates `main` at `<BASE_SHA>`. Binary assets are inside the bundle.

## Version bump (already committed, do not change)

| Package | `main` | This release |
|---------|--------|--------------|
| `comfyui-workflow-templates` (root) | <OLD_VERSION> | <VERSION> |
<SUB_PACKAGE_ROWS>

Packages not listed (the frozen `media-api`, `media-image`, `media-video`, `media-other`, `media-assets-01`, `media-assets-02`, `media-assets-03`) keep their current versions. The root `pyproject.toml` already pins the new sub-package versions with `==`.

Commits that carry the bump:

- `<BUMP_SHA>` Bump version to <VERSION> (root `pyproject.toml`)
- `<AUTOBUMP_SHA>` Auto-bump package versions and sync manifests for template changes (sub-packages, manifests, MCP index)

Because the sub-package auto-bump and manifest sync are already committed, `version-check` should not push another commit. Expect one CI pass.

## Repositories

- Templates: https://github.com/Comfy-Org/workflow_templates (default branch `main`)
- ComfyUI: https://github.com/Comfy-Org/ComfyUI (default branch `master`)
- ComfyUI pin today: `comfyui-workflow-templates==<COMFYUI_CURRENT_PIN>` in `requirements.txt`

## 1. Apply the bundle

```bash
unzip /path/to/<SLUG>-handoff.zip -d /tmp
BUNDLE=/tmp/<SLUG>-handoff/<SLUG>.bundle

cd workflow_templates
git fetch origin
git checkout main
git pull origin main
git bundle verify "$BUNDLE"
git fetch "$BUNDLE" "HEAD:<BRANCH>"
git checkout "<BRANCH>"
git log --oneline origin/main..HEAD
```

`verify` must say the bundle is okay and require `<BASE_SHA>`. If the prerequisite is missing, fetch `origin` again. Do not recreate commits by hand.

Expected commits, newest first:

<COMMIT_LIST>

Check that the versions match the "Version bump" table and that `<VERSION>` is not on PyPI yet:

```bash
rg '^version' pyproject.toml packages/*/pyproject.toml
curl -sS -o /dev/null -w "%{http_code}\n" https://pypi.org/pypi/comfyui-workflow-templates/<VERSION>/json   # expect 404
```

If a version differs, or `<VERSION>` already returns 200, stop and ask the sender. Do not bump on your own.

If `origin/main` has moved past `<BASE_SHA>`, rebase onto the latest `origin/main` and resolve conflicts without changing any versions.

## 2. Open the pull request and add the release label

Start only after clearance, human review of the diff and permission to open the PR. Keep the title short. Do not put model or template names in the title.

```bash
git push -u origin HEAD
gh pr create --repo Comfy-Org/workflow_templates --base main --head "<BRANCH>" --title "Update templates" --body "$(cat <<'EOF'
## Summary
- Template updates
- Bump version to <VERSION> (sub-packages already auto-bumped: <SUB_PACKAGE_SUMMARY>)

## Test plan
- [ ] CI passes
- [ ] Publish to PyPI succeeds after merge
EOF
)"
```

Only for an authorized PyPI release, set `PR_NUMBER` to the verified PR number and add the label.

```bash
gh pr edit "$PR_NUMBER" --repo Comfy-Org/workflow_templates --add-label release
gh pr view "$PR_NUMBER" --repo Comfy-Org/workflow_templates --json labels,url,headRefOid,reviewDecision
gh pr checks "$PR_NUMBER" --repo Comfy-Org/workflow_templates
```

If a run needs approval, report its URL and head commit to a maintainer for review.
Do not automatically approve runs or merge after green checks. Merge only with
authorization, required reviews and passing checks on the verified head.
If the head changes, repeat the review.

## 3. Confirm <VERSION> is on PyPI

```bash
gh run list --repo Comfy-Org/workflow_templates --workflow "Publish to PyPI" --branch main --limit 5
gh run watch <RUN_ID> --repo Comfy-Org/workflow_templates --exit-status
curl -fsS https://pypi.org/pypi/comfyui-workflow-templates/<VERSION>/json >/dev/null && echo "<VERSION> is on PyPI"
```

If publication is missing or incomplete, inspect the original workflow, label,
quota gate and package versions. Report what succeeded. Do not retry or force
publish without explicit authorization for that recovery.

Do not touch ComfyUI until the curl check succeeds.

## 4. Bump the ComfyUI dependency only if separately authorized

```bash
cd ComfyUI
git fetch origin
git checkout -b chore/workflow-templates-<VERSION> origin/master
# requirements.txt: comfyui-workflow-templates==<COMFYUI_CURRENT_PIN>  ->  ==<VERSION>
git add requirements.txt
git commit -m "chore: update workflow templates to v<VERSION>"
git push -u origin HEAD
gh pr create --repo Comfy-Org/ComfyUI --base master --title "Update workflow templates to v<VERSION>" --body "$(cat <<'EOF'
## Update workflow templates to v<VERSION>

- PyPI: https://pypi.org/project/comfyui-workflow-templates/<VERSION>/
- Release: https://github.com/Comfy-Org/workflow_templates/releases/tag/v<VERSION>

Updated `requirements.txt`: `comfyui-workflow-templates==<COMFYUI_CURRENT_PIN>` to `==<VERSION>`.
EOF
)"
```

Change only that one line. ComfyUI does not use the `release` label.

## Done when

- workflow_templates `main` is at version `<VERSION>`
- PyPI has `comfyui-workflow-templates` `<VERSION>`
- GitHub Release `v<VERSION>` exists and is published to PyPI
- If requested, a ComfyUI PR pins `comfyui-workflow-templates==<VERSION>`
