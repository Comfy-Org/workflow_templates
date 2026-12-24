# Publishing Guide

## Choose the release path

| Change merged to main | GitHub Release | PyPI |
|---|---|---|
| Ordinary content PR with unchanged root version, even with a label | No | No |
| Root version increase without `release` | Yes | No |
| Root version increase with `release` | Yes, subject to workflow gates | Yes, subject to quota and package checks |

For ordinary template, MCP and blueprint changes, leave the root version and
`release` label alone. On an intentional release branch, raise the version in
`pyproject.toml` above the base version. Review CI-generated manifests, eligible
package bumps and dependency pins before merge. For an authorized PyPI release
also verify the `release` label on the PR. CCC draft sync is independent.

After merge, check the workflow on the merged commit and the GitHub Release tag.
For pip releases, verify the exact version at
`https://pypi.org/project/comfyui-workflow-templates/<version>/` before updating
ComfyUI. A release tag alone does not establish successful publication.

## Manual Publishing

For a missed release label, inspect the original run and published versions.
Only with explicit authorization to bypass the label for this release, proceed as follows.

1. Go to **Actions** tab
2. Select **"Publish to PyPI"** workflow
3. Click **"Run workflow"**
4. Check **"Force publish to PyPI"**
5. Click **"Run workflow"**

This bypasses the label check. It still only uploads packages whose **local version differs from PyPI** (recovery mode). See [Frozen legacy media bundles](../scripts/docs/frozen_bundles.md).

## Version Bumping

See [Frozen legacy media bundles](../scripts/docs/frozen_bundles.md) for the full policy. Summary:

1. **Template-only PRs** (root `pyproject.toml` unchanged): no auto-bump.
2. **Release PRs** (author increases the root version, independently of the label): CI auto-bumps non-frozen sub-packages.
3. **Frozen** packages listed in [version policy](../scripts/data/version_policy.json): never auto-bumped; pins stay fixed until a deliberate legacy release.

**Do not** bump root version for hub-only changes (archive, metadata) unless you intend a PyPI release.

## Label Management

### Creating the `release` Label

If the `release` label doesn't exist in your repository:

```bash
gh label create release \
  --description "Publish packages to PyPI when merged" \
  --color "0e8a16"
```

Or via GitHub web UI:
1. Go to **Issues** → **Labels**
2. Click **"New label"**
3. Name: `release`
4. Description: `Publish packages to PyPI when merged`
5. Color: Green (`#0e8a16`)

### Adding Label to PR

**Via GitHub UI:**
1. Open the PR
2. Click **"Labels"** in the right sidebar
3. Select `release`

**Via GitHub CLI:**
```bash
gh pr edit <PR-NUMBER> --add-label release
```

## Workflow Files

- `.github/workflows/version-check.yml` - Auto-bump versions on PR
- `.github/workflows/publish.yml` - Publish to PyPI and create GitHub releases

## Package layout (split bundles)

| PyPI package | Contents | Status |
|--------------|----------|--------|
| `comfyui-workflow-templates-json` | All workflow + index JSON | Active |
| `comfyui-workflow-templates-media-assets-04` | New template thumbnails/media | Active |
| `comfyui-workflow-templates-media-assets-02` | Previous asset shard | Frozen — see [`scripts/docs/frozen_bundles.md`](../scripts/docs/frozen_bundles.md) |
| `comfyui-workflow-templates-media-assets-03` | Previous asset shard | Frozen — see [`scripts/docs/frozen_bundles.md`](../scripts/docs/frozen_bundles.md) |
| `comfyui-workflow-templates-media-assets-01` | Older asset shard | Frozen — see [`scripts/docs/frozen_bundles.md`](../scripts/docs/frozen_bundles.md) |
| `comfyui-workflow-templates-media-{api,image,video,other}` | Legacy assets only (JSON stripped) | Frozen — see [`scripts/docs/frozen_bundles.md`](../scripts/docs/frozen_bundles.md) |

On release PRs, review the actual package changes in the CI version report. New templates assign assets via `bundles.json` → `media-assets-04`.

## Package Size Considerations

PyPI has a **~100 MB per-file** upload limit. That is the main reason the legacy `media-*` wheels are **frozen** — see [`scripts/docs/frozen_bundles.md`](../scripts/docs/frozen_bundles.md).

Check the current release quota report before publishing.

New template assets go to `media-assets-04`. Unfreezing a frozen wheel should only happen for a deliberate, larger change (split, cleanup, or redesign) — not routine template PRs.

Label-based publishing also avoids rebuilding wheels on every merge, which saves PyPI project quota (~10 GB per project).

## Troubleshooting

### Release created but packages not published?

Check the root version, merged PR label, quota gate and individual upload logs.
If a GitHub-only release was intended, no action is needed. Otherwise follow
[manual publishing](#manual-publishing) after confirming the intended recovery.

## Best Practices

1. **Use `release` label sparingly** - Only for public pip releases
2. **Test before labeling** - Verify the release PR before merging
3. **Coordinate team** - Communicate when publishing to PyPI
4. **Monitor package sizes** - Check workflow logs for size warnings
5. **Document breaking changes** - Update CHANGELOG.md before adding `release` label

## Recovery Mode

The publish workflow includes **automatic recovery mode**:
- Detects packages out-of-sync with PyPI
- Publishes missing versions automatically
- Validates dependencies before publishing meta package
- Use `workflow_dispatch` to trigger recovery manually

## Related Documentation

- [CLAUDE.md](../CLAUDE.md) - Repository overview
- [SPEC.md](SPEC.md) - Template specification
- [I18N_GUIDE.md](I18N_GUIDE.md) - Translation workflow
