# Merge policy and required CI (#102)

## One-time owner configuration (required)

As of 2026-12-19, [BranchProtect](https://github.com/Motrish/Guildwatch/rules/29755502) is active for main with all five checks pinned to GitHub Actions, strict up-to-date checks, pull requests, resolved conversations, blocked force pushes/deletions and no bypass actors. The classic protection endpoint remains inaccessible to the integration (HTTP 403). The classic-policy operator guard must remain fail-closed; use the independently verified ruleset-only manual process described below. The negative enforcement probe #243 and authenticated Owner inspection on 2026-12-20 are documented in [#102](https://github.com/Motrish/Guildwatch/issues/102): no additional classic protection rules, exactly one active ruleset, no bypass. This issue-specific acceptance is complete; runtime checks remain mandatory.

- Require a pull request before merging. For a single-maintainer repository, zero required approvals is acceptable; enable one independent approval when a second reviewer is available. Require conversation resolution. Do not allow bypass allowances.
- Require status checks to pass before merging; require branches to be up to date before merging. Select the five checks below, each from the GitHub Actions app. Names are case-sensitive; do not select the separate CodeQL check from GitHub Advanced Security in place of codeql.
- Do not allow bypassing the above settings (including administrators). Leave allow force pushes and allow deletions disabled. Keep merge commits enabled.
- Leave auto-merge disabled until the protection is verified. Protect changes to CI, merge guard and protection configuration with independent review whenever possible. Do not grant workflow write or admin tokens to ordinary development jobs.

Required checks: test, secret-scan, codeql, dependency-audit, guildwatch-merge-gate. The gate runs even when a prerequisite fails or is skipped, and only succeeds when all four jobs succeed. It rejects PRs targeting a branch other than main; it also runs on pushes for post-merge verification. No path filters. A failed, cancelled, skipped or missing check must never be treated as success. The individual checks are required in addition to the aggregate gate.

## Operator merge procedure

Use a trusted checkout of main with Python 3 and authenticated GitHub CLI (gh). The account needs read access to branch protection (repository Administration read) and merge permission if executing. Do not execute code from a PR to make the merge decision. Review the exact PR head SHA and workflow changes first.

    python scripts/merge_pr.py 123 --sha FULL_REVIEWED_HEAD_SHA
    python scripts/merge_pr.py 123 --sha FULL_REVIEWED_HEAD_SHA --merge

Default is a dry run. The guard checks the classic protection configuration, exact target repo/main, reviewed head, mergeability, main ancestry, latest matching pull_request run of Server CI, all expected jobs and current refs. It fails closed for missing information, push-only checks, fork PRs, or pending/failed/skipped checks. The merge API receives the reviewed SHA; strict server-side rules protect against a concurrent main change. No force push, no admin override. Fork PRs and ruleset-only configurations require a separately verified manual process. Never bypass failures.

## Stacked work

Each feature gets a branch and PR. Prefer independent PRs targeting main. A dependent PR may use a feature branch for review, but its integration gate is intentionally red until retargeted to main and tested. If an intermediate merge is unavoidable, use Refs #number rather than Closes/Fixes/Resolves, and record the eventual main integration PR. Only the final main PR may close issues whose acceptance criteria are actually complete. Live checks remain open until documented. After integration verify main CI and ancestry, and retain backup branches until the cleanup review.

## Owner acceptance (do not deliberately merge broken code)

1. Confirm the new gate is visible on the latest main CI. Save the protection rule and read it back (Settings or gh api repos/Motrish/Guildwatch/branches/main/protection). Verify strict, all five expected check sources, PR requirement, no bypass, no force/deletion.
2. On a disposable feature branch, create a PR with a failing harmless test. Verify GitHub blocks merge, including for the owner. Revert the test on that branch; verify pending CI also blocks merging. Close the test PR without merging.
3. On a normal green PR with classic protection, verify the dry-run command passes; a wrong SHA and a non-main PR must be refused. For ruleset-only, the unchanged CLI is expected to refuse if it cannot verify classic protection; independently verify the same target, exact reviewed SHA, current main ancestry, latest matching PR and push CI all five jobs, mergeability, resolved review threads and active pinned/no-bypass ruleset before invoking the normal GitHub PR merge with expected SHA. No bypass or weakening. Confirm actual merge via PR only.
4. Record screenshots or sanitized API evidence, PR, SHA and CI links on #102. Keep issue open until enforcement is confirmed.

References: https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches and https://docs.github.com/en/rest/branches/branch-protection .
