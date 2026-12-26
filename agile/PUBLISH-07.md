# Sprint 7 release handoff — `0.7.0`

This is a procedure, not a release receipt or permission to publish. Pushing `v0.7.0` starts the workflow that can publish `ghcr.io/mathijstak/tscmod-hub:0.7.0`. That workflow uploads a **GitHub Actions artifact**; it does **not** attach `TSC-ModManager-0.7.0.zip` as a **GitHub Release asset**. The latter is an explicit authorized step below. Never publish a `latest` tag, mark the release as Latest, or announce a matched pair until both public checks pass.

## 1. Pin the accepted source and verify a candidate

The release operator needs a checkout of `MathijsTak/tsc-modmanager`, Git, `gh`, Bash, `jq`, Python 3, curl and Docker on a disposable test host. Keep both the authorization and the Client verdict: **`satisfied` for the exact candidate revision and ZIP**, with all independent gates passed. Mathijs must separately authorize publication of that exact revision to both destinations before any release write, including tag creation/push. A candidate dispatch is allowed only on an explicitly authorized branch; use an existing successful candidate if it already covers the exact approved build. Do not use the tag workflow as a candidate test. If the workflow, runbook or any shipped file changes, verify the new candidate and obtain acceptance for it before tagging.

Run the snippets in one Bash session. Fill the values from the accepted evidence, not from the current tip of `main`. Turn off shell tracing. Use a new private temporary directory; delete it and any disposable Docker resources when finished, retaining only the sanitized receipts.

```bash
set +x
set -euo pipefail
umask 077
repo=MathijsTak/tsc-modmanager
version=0.7.0
release_tag="v$version"
zip="TSC-ModManager-$version.zip"
image=ghcr.io/mathijstak/tscmod-hub
workflow=hub-image.yml
read -r -p 'Accepted full commit: ' commit
read -r -p 'Authorized candidate branch: ' branch
read -r -p 'Accepted candidate ZIP SHA-256: ' accepted_sha
read -r -p 'Accepted candidate ZIP build ID: ' accepted_id
[[ "$commit" =~ ^[0-9a-f]{40}$ && "$accepted_sha" =~ ^[0-9a-f]{64}$ && "$accepted_id" =~ ^[0-9a-f]{16}$ ]]
git check-ref-format "refs/heads/$branch"
test "$(git rev-parse "$commit^{commit}")" = "$commit"
test "$(git remote get-url origin)" = "https://github.com/$repo.git"
test "$(git remote get-url --push --all origin)" = "https://github.com/$repo.git"
test "$(git ls-remote --exit-code --refs origin "refs/heads/$branch")" = "$commit"$'\t'"refs/heads/$branch"
gh repo view "$repo" --json nameWithOwner,visibility |
  jq -e --arg repo "$repo" '.nameWithOwner == $repo and .visibility == "PUBLIC"' >/dev/null
scratch=$(mktemp -d)
mkdir "$scratch/source" "$scratch/candidate" "$scratch/tag" "$scratch/draft" "$scratch/docker-anonymous"
git archive "$commit" | tar -x -C "$scratch/source"
python3 "$scratch/source/tools/make_release.py" --check --expected-version "$version"
```

If the authorized branch needs a candidate run, dispatch **only** the branch name (no tag or arbitrary image input), then select the resulting `workflow_dispatch` run. The workflow uses the dispatched revision, so check `headSha` again even if the branch was just checked. If it moved, stop; do not use that run as evidence. A candidate run must pass its Docker smoke without a publish job running.

```bash
# Only if needed and authorized; otherwise select the existing exact run.
gh workflow run "$workflow" --repo "$repo" --ref "$branch"
gh run list --repo "$repo" --workflow "$workflow" --event workflow_dispatch \
  --branch "$branch" --commit "$commit" --json databaseId,headSha,event,status,conclusion,url
```

Select the approved run, then verify its workflow identity on the run page, its SHA and event, and record its URL/attempt. If the accepted evidence came from a PR run, use it only if its `headSha` is the exact accepted commit (not an unrelated generated merge commit) and the candidate checks listed below passed. Do not select a run solely because it is newest.

```bash
read -r -p 'Verified candidate run ID: ' candidate_run
gh run watch "$candidate_run" --repo "$repo" --exit-status
gh run view "$candidate_run" --repo "$repo" --json workflowName,event,headSha,conclusion,jobs,url |
  jq -e --arg sha "$commit" '.workflowName == "Check Hub and ZIP; publish tagged Hub image"
    and (.event == "workflow_dispatch" or .event == "pull_request")
    and .headSha == $sha and .conclusion == "success"
    and any(.jobs[]; .name == "candidate" and .conclusion == "success")
    and all(.jobs[]; .name != "publish" or .conclusion == "skipped")' >/dev/null
artifact="release-$version-$commit"
gh run download "$candidate_run" --repo "$repo" --name "$artifact" --dir "$scratch/candidate"
```

Verify each downloaded ZIP with the same function. It loads the **trusted accepted** packager from the exported commit, checks the exact ordered allowlist and CRC, compares each archived byte to the source, and checks the internal and sidecar manifests, build ID and archive SHA-256 against the accepted candidate. Review the allowlisted docs and fixtures for credentials, private paths or real data; matching a source hash does not establish that its contents are safe to ship. Inspect the candidate job evidence for the explicit image copy inventory, UID/GID `568:568`, write to a disposable `/data`, exact public `200 /healthz` payload, protected `401`, protected `0.7.0` with synthetic auth, and package metadata and bytes surviving restart. A skipped smoke, absent log or mismatched hash is a blocker.

```bash
verify_zip() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$scratch/source" "$1" "$version" "$commit" "$accepted_id" "$accepted_sha" <<'PY'
import hashlib
import json
from pathlib import Path
import runpy
import sys
import zipfile

source, bundle = map(Path, sys.argv[1:3])
version, commit, accepted_id, accepted_sha = sys.argv[3:]
packer = runpy.run_path(str(source / 'tools/make_release.py'))
packer['check_versions'](version)
paths = packer['INCLUDE']
assert len(paths) == len(set(paths))
name = f'TSC-ModManager-{version}.zip'
zip_path = bundle / name
sha = lambda data: hashlib.sha256(data).hexdigest()
prefix = 'tsc-modmanager/'
files = []
with zipfile.ZipFile(zip_path) as z:
    assert z.testzip() is None, 'ZIP CRC failed'
    assert z.namelist() == [prefix + p for p in paths] + [prefix + 'RELEASE.json']
    for p in paths:
        packer['audit'](p)
        data = z.read(prefix + p)
        assert data == (source / p).read_bytes(), f'CI ZIP differs from accepted source: {p}'
        files.append({'path': p, 'size': len(data), 'sha256': sha(data)})
    build_id = sha('\n'.join(f"{f['path']}:{f['sha256']}" for f in files).encode())[:16]
    meta = {'version': version, 'git_commit': commit, 'build_id': build_id, 'files': files}
    assert json.loads(z.read(prefix + 'RELEASE.json')) == meta
actual_sha = sha(zip_path.read_bytes())
assert json.loads((bundle / 'RELEASE.json').read_text()) == {
    **meta, 'archive': name, 'archive_sha256': actual_sha,
}
assert (build_id, actual_sha) == (accepted_id, accepted_sha), 'ZIP differs from the accepted candidate'
print(name, commit, build_id, actual_sha)
PY
}
unset PYTHONOPTIMIZE
verify_zip "$scratch/candidate"
```

## 2. Create a new tag and follow its exact run

With acceptance and release authorization double-checked, confirm in GitHub Releases and the GHCR package version view that no release/asset or image tag for this version already exists. Do not interpret an auth failure or an ambiguous result as absence. If anything exists, stop and reconcile the observed revision and receipts with the release owner; do not overwrite or rerun a publishing step blindly. Reserve this version to one release operator. The workflow can push GHCR as soon as the tag arrives; the two systems do not offer an atomic publish.

```bash
# A nonempty result is an existing tag; a Git/network error also stops.
remote_tag=$(git ls-remote --refs origin "refs/tags/$release_tag")
test -z "$remote_tag"
if git show-ref --verify --quiet "refs/tags/$release_tag"; then
  printf 'Local tag already exists; stop and reconcile.\n' >&2
  exit 1
fi
git tag -a "$release_tag" "$commit" -m "TSC Mod Manager $version"
test "$(git rev-parse "refs/tags/$release_tag^{commit}")" = "$commit"
git push --no-follow-tags origin "refs/tags/$release_tag:refs/tags/$release_tag"
check_release_tag() {
  test "$(git ls-remote --exit-code origin "refs/tags/$release_tag^{}")" = \
    "$commit"$'\t'"refs/tags/$release_tag^{}"
}
check_release_tag
gh run list --repo "$repo" --workflow "$workflow" --event push \
  --branch "$release_tag" --commit "$commit" --json databaseId,headBranch,headSha,event,status,conclusion,url
```

Inspect the specific `push` tag run on its run page and record the run URL/attempt. If the command returns no run yet, wait and observe; do not push again or dispatch a replacement. Both `candidate` and `publish` must succeed for this same run. Compare the run summary's ZIP name/commit/build ID/SHA and image `:0.7.0@sha256:…`/commit to your receipts. Do not use the candidate artifact as a substitute for the tag artifact.

```bash
read -r -p 'Verified tag push run ID: ' tag_run
gh run watch "$tag_run" --repo "$repo" --exit-status
gh run view "$tag_run" --repo "$repo" --json workflowName,event,headBranch,headSha,conclusion,jobs,url |
  jq -e --arg tag "$release_tag" --arg sha "$commit" '.workflowName == "Check Hub and ZIP; publish tagged Hub image"
    and .event == "push" and .headBranch == $tag and .headSha == $sha and .conclusion == "success"
    and any(.jobs[]; .name == "candidate" and .conclusion == "success")
    and any(.jobs[]; .name == "publish" and .conclusion == "success")' >/dev/null
check_release_tag
gh run download "$tag_run" --repo "$repo" --name "$artifact" --dir "$scratch/tag"
verify_zip "$scratch/tag"
```

## 3. Verify the exact GHCR image before exposing a release

Read the registry digest from the **tag run's** push summary. On a clean Docker host with no stored registry login, use a new, empty Docker client config (no credential helper or `docker login`). An authenticated pull is not evidence. Pull both the semantic tag and the digest; require the tag's reported digest and revision/version labels to match. Check the tag run's smoke job log as in step 1: the workflow transfers the tested image to publish rather than building it again. On the pulled digest, recheck startup, health and protected version with a disposable volume. Use only a generated smoke token; never print container env, full inspect output or the token.

```bash
read -r -p 'Exact GHCR digest from tag workflow: ' digest
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
unset DOCKER_AUTH_CONFIG
printf '{}\n' > "$scratch/docker-anonymous/config.json"
docker_anon() { docker --config "$scratch/docker-anonymous" "$@"; }
verify_image_tag() {
  docker_anon pull "$image:$version" | tee "$scratch/semantic-pull.log"
  grep -Fx "Digest: $digest" "$scratch/semantic-pull.log" >/dev/null
}
verify_image_tag
docker_anon pull "$image@$digest"
test "$(docker_anon image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image@$digest")" = "$commit"
test "$(docker_anon image inspect --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' "$image@$digest")" = "$version"
(
  volume=$(docker_anon volume create)
  container=''
  cleanup() {
    if [[ -n "$container" ]]; then docker_anon rm -f "$container" >/dev/null; fi
    docker_anon volume rm "$volume" >/dev/null
  }
  trap cleanup EXIT
  TSCMM_HUB_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
  export TSCMM_HUB_TOKEN
  container=$(docker_anon run -d --mount "type=volume,source=$volume,target=/data" \
    --env TSCMM_HUB_TOKEN --health-interval 1s --health-start-period 0s "$image@$digest")
  for _ in {1..45}; do
    [[ $(docker_anon inspect --format '{{.State.Health.Status}}' "$container") == healthy ]] && break
    sleep 1
  done
  test "$(docker_anon inspect --format '{{.State.Health.Status}}' "$container")" = healthy
  docker_anon exec -i "$container" python - "$version" <<'PY'
import http.client
import json
import os
import sys

assert (os.getuid(), os.getgid()) == (568, 568)
def request(path, status, authenticated=False):
    headers = {'Authorization': 'Bearer ' + os.environ['TSCMM_HUB_TOKEN']} if authenticated else {}
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=5)
    try:
        conn.request('GET', path, headers=headers)
        response = conn.getresponse()
        assert response.status == status
        return response.read()
    finally:
        conn.close()

assert json.loads(request('/healthz', 200)) == {'ok': True}
request('/api/health', 401)
health = json.loads(request('/api/health', 200, True))
assert health['ok'] is True and health['version'] == sys.argv[1]
assert health['mods'] == health['packages'] == 0
PY
)
```

## 4. Attach only the verified ZIP to a draft, then verify publicly

Reconfirm the remote tag and inspect the release list with the operator's account (including drafts). If a release/draft exists, or a previous request had an uncertain result, **observe it before any further write**; do not upload over it or use `--clobber`. Use a sanitized notes file in the temporary directory. Include the release scope and known limits, accepted commit, tag run URL, ZIP build ID/SHA-256 and image digest. Do not include tokens, private paths, raw logs or unrelated data. Do not upload `hub-image.tar`, sidecars, or GitHub's generated source ZIP in place of the one verified release asset.

```bash
# Prepare and review this notes file manually before executing the create command.
test -s "$scratch/release-notes.md"
check_release_tag
gh release create "$release_tag" "$scratch/tag/$zip" --repo "$repo" \
  --verify-tag --draft --latest=false --title "TSC Mod Manager $version" \
  --notes-file "$scratch/release-notes.md"
draft=$(gh api --paginate --slurp "repos/$repo/releases" |
  jq -ec --arg tag "$release_tag" --arg zip "$zip" '
    [.[][] | select(.tag_name == $tag)] | select(length == 1) | .[0]
    | select(.draft and ([.assets[].name] == [$zip]))')
asset_id=$(jq -er '.assets[0].id | select(type == "number")' <<< "$draft")
gh api "repos/$repo/releases/assets/$asset_id" -H 'Accept: application/octet-stream' > "$scratch/draft/$zip"
cmp "$scratch/tag/$zip" "$scratch/draft/$zip"
check_release_tag
verify_image_tag
# Expose only after both exact counterparts are ready and the operator approves this step.
gh release edit "$release_tag" --repo "$repo" --draft=false --latest=false
```

From an unauthenticated client download the exact named release asset over HTTPS. `curl -q` ignores user configuration; supply no credential, cookies or authorization header. Verify the public release metadata and compare the actual public ZIP to the tag-run bytes. Recheck the anonymous semantic image tag/digest. A missing counterpart, 403/404, changed hash/digest, unhealthy container, or inability to obtain evidence means **not a verified matched release**. If a write already succeeded, record that partial state and stop for the release owner; do not move the tag, overwrite an asset, rebuild from `main`, delete anything, or silently retry.

```bash
curl -q --fail --silent --show-error --proto '=https' \
  "https://api.github.com/repos/$repo/releases/tags/$release_tag" |
  jq -e --arg tag "$release_tag" --arg zip "$zip" '.tag_name == $tag and (.draft | not)
    and ([.assets[].name] == [$zip])' >/dev/null
curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
  "https://github.com/$repo/releases/download/$release_tag/$zip" -o "$scratch/public-$zip"
cmp "$scratch/tag/$zip" "$scratch/public-$zip"
test "$(sha256sum "$scratch/public-$zip" | cut -d ' ' -f 1)" = "$accepted_sha"
verify_image_tag
```

Keep the Client verdict and any new release/QA attestation outside the archive hash for this release. The packager includes `agile/*.md` from the tagged tree: writing a verdict or receipt there and rebuilding changes the ZIP. Tag the exact tested commit; after verification, append the attestation on `main` separately, without moving `v0.7.0` or regenerating its artifacts. Record the accepted commit, verdict reference, run URLs/attempts, public release and asset URLs, ZIP build ID/SHA-256, pinned image digest, and actual anonymous/runtime results. Leave every unresolved gate explicitly marked as unverified.
