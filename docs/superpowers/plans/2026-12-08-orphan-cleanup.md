# Orphan Cleanup and Removal Consent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace inconsistent Arch cleanup with protected iterative pacman removal and make deliberate removal refusals nonfatal across all backends.

**Architecture:** Keep native package managers and existing functional backend modules. The CLI supplies the declaration union; backends return explicit cleanup completion/skip status, raise on error, and retain exact verification. No dependency solver or broad exception suppression.

**Tech Stack:** Python 3.10+, standard library, unittest, zipapp, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-08-orphan-cleanup-design.md`

## Global Constraints
- D-01–D-09 as recorded in spec, including supersession of D-03; no -s, -n, force, dependency bypass or delete-data.
- Only consented removals; revalidate before mutation; explicit refusal is not EOF, interrupt, subprocess failure or unverifiable success.
- Keep existing flags, backend selection, preflight checks, installation/marking behavior, stdout contract of -n and no rollback.
- PR #2 branch v0.3.0 only; no merge/release. Baseline 9a87fa6, 123 tests across 2 Python versions and 2 hash seeds.
- Each task: RED commit, observe expected failure (not broken fixture), minimal GREEN commit, full suite, review. Existing obsolete expectations replaced only where approved semantics change.
- Run targeted suites with PYTHONPATH=src python -m unittest discover -s tests -p 'test_legacy.py' -v (substitute relevant filename); full PYTHONPATH=src python -m unittest discover -s tests -v. CI runs both 3.10 and 3.14 with seeds 1,42. If no local checkout, use branch CI/logs for RED/GREEN; never claim unrun tests.

## File map
- src/backends/pac.py: native orphan algorithm, protected set, exact snapshots.
- src/cli.py: pass protection, report skips truthfully, continue phases, gate app/tool deletion.
- src/backends/fp.py: distinguish explicit runtime refusal; app uninstall no second consent.
- src/backends/uv.py: no change expected (native uninstall already noninteractive).
- tests/test_legacy.py, tests/test_multi_cli.py, tests/test_backends.py: regression and failure scenarios, stateful mocks.
- README.org, historical design/plan docs and CLI help: document superseded semantics and limitations.

## Review Focus
1. Protected & orphan stays installed, including after pruning demotes it; no remove/reinstall.
2. New unprotected orphan appears after first removal; separate consent; only protected orphans remain -> success, no prompt.
3. Concurrent inventory/target drift after consent, unexpected additional removal or reason change -> stop before/after transaction respectively.
4. Declined Flatpak apps do not authorize deleting them or skipping runtime consent; UV and installs continue; EOF/nonzero command remains fatal.
5. Native no-op success, inconsistent orphan inventory, or cancellation after accepted consent -> technical error, no subsequent writes.

---

### P-01: Unified Arch orphan cleanup (D-01,02,05,08)
**Files:** src/backends/pac.py; src/cli.py; tests/test_legacy.py; tests/test_multi_cli.py.
**Interfaces:** `remove_orphans(pm: str, protected: set[str]) -> bool`: True when no eligible orphans remain, False on explicit refusal, raises on error. Keep pm argument for existing installed-reason inventory, but always query orphan_names() using pacman and execute sudo pacman regardless of helper. CLI passes desired["pac"] | desired_deps, logs verified completion only on True, and checks all previously installed declared Arch names/reasons remain unchanged. Preserve standalone -o with empty protection.

- [ ] RED: replace legacy helper-specific cleanup expectations; stateful fake native DB tests for all three manager selections (yay, paru, sudo pacman) assert exactly ["sudo","pacman","-R","--noconfirm",*sorted(targets)] with check=True and no helper cleanup, -s/-n or dependency bypass. test_protected_orphans: initial deps={"libxml2-legacy","keep"}, protected={"keep"}, remove only legacy, keep remains, True. test_only_protected_no_prompt: return True, no mutation or prompt. test_iterative_orphans: initial orphan={"leaf"}, deps={"leaf","parent","keep"}, after removing leaf query reveals parent; after removing parent only keep, assert two separately confirmed batches, two exact transactions. test_no_orphans, test_orphan_query_error, test_remove_error, test_false_success, test_decline_first, test_decline_second (first removed, next retained, False), test_orphan_drift_after_consent, test_inventory_drift_after_consent, test_extra_removal, test_unexpected_addition, test_reason_change, test_inconsistent_orphan_inventory (raw orphans not subset of dependency set), test_eof_error. Assert protected package remains and no later mutations on error. CLI regression tests use real stateful backend or faithful mock contract: test_full_mixed_phases and test_requery_after_prune_and_no_double_mark must no longer expect reinstalling &c or &b; test_declared_optional_survives_standalone_o; test_declared_regular_but_dependency_survives_o. test_arch_refusal_continues_mixed_install: cleanup returns False, UV/FP cleanup and all necessary installations still run, code 0; test_arch_cleanup_error_stops_mixed: exception prevents later mutations, code 1. Adapt test fixtures only for changed behavior; retain assertions for selection and marking.
- [ ] Run RED; expected failures on old helper cleanup, protected set, refusal and exact verification; record commit/CI.
- [ ] GREEN: read state=(explicit,deps) and raw orphan set, validate raw subset deps. Compute targets=raw-protected; if empty return True. Ask once displaying exact sorted targets; negative input prints skip and returns False. EOF/interrupt propagate. On yes, re-read both state and raw orphan set; if either differs fail before mutation. Execute exact command above; compare get_installed_packages(pm) == (explicit,deps-targets); mismatch fails. Repeat from verified state, requery; strict decrease in installed names bounds progress. Never remove declared regular or & targets. CLI retains preflight and verifies protected preexisting state; do not claim verified cleanup on False.
- [ ] Run targeted suites and full suite; verify all green. Commit "fix: use protected iterative pacman orphan cleanup".

### P-02: Refusal semantics for Flatpak and UV (D-04,06,07,09)
**Files:** src/cli.py, src/backends/fp.py, tests/test_backends.py, tests/test_multi_cli.py.
**Interfaces:** CLI _confirm(message: str) -> bool (only called by Flatpak/UV removal); fp.remove_unused(scope: str) -> bool, True native verified no-op/completion, False explicit refusal. fp.uninstall(scope, refs) retains verified snapshot contract; is called only after affirmative CLI consent, scope/refs validated, with native --assumeyes. UV API unchanged.
- [ ] RED: change test_unused_refusal to assert False and no uninstall, test_unused_refusal_stops_all to test_unused_refusal_continues (False, UV removal/install called, exit 0). Add test_decline_fp_apps_still_offers_runtime_cleanup_and_uv (first consent "n"; fp apps unchanged; runtime cleanup called independently; UV consent "yes"); test_decline_uv_removal_continues_install (tools unchanged except requested installations, exit 0); test_all_removal_refusals_exit_zero; test_mixed_decline_then_failure_returns_one; test_removal_confirmation_eof_stops; test_install_reason_refusal_still_stops. Add assertions that no misleading "Verified ... cleanup" message is emitted on skip. test_exact_uninstall expects --assumeyes, exact app ref/scope, no --delete-data; test_cancelled_uninstall still raises on no-op after accepted consent. Retain all Flatpak runtime progress, scope, drift and exact verification tests. Add runtime confirmation drift regression: snapshot apps and runtimes before asking, changed snapshot after consent => no uninstall. Existing native no-op tests expect True. No native command on explicit negative.
- [ ] Run RED and inspect expected failures.
- [ ] GREEN: return bool from CLI removal consent; branch on True before existing drift checks/mutation, otherwise print skip to stderr and continue. For FP apps, separate runtime cleanup remains independently confirmed; use --assumeyes after positive consent to avoid unclassifiable native refusal. fp.remove_unused captures apps/runtime snapshots before prompt and compares again after affirmative input; False on no; True only after verified native no-op; retain strict progress and all technical exceptions. UV negative skips entire batch, other phases continue; do not change _mark or installation cancellation. Update CLI logs to report verified vs skipped truthfully. Do not catch RuntimeError or CalledProcessError as user refusal.
- [ ] Run targeted and full suites, record GREEN. Commit "fix: continue remaining operations after explicit removal refusal".

### P-03: Documentation, final regression and release gate
**Files:** README.org, src/cli.py help, docs/superpowers/specs/2026-12-05-pipac-v0.3.0-design.md, docs/superpowers/plans/2026-12-05-pipac-v0.3.0.md and execution log; tests/test_entrypoint.py if help assertions need updating.
- [ ] Write/update CLI help test for protected orphan semantics, no new flags. RED then adjust -o help. README: explain declaration protection, iterative -Qdtq/-R, per-batch consent, retained pacsave, no cleanup of cycles, explicit refusal -> skip+0 if otherwise successful, technical failure -> 1, other consent policies unchanged. Link ArchWiki. Mark older cancellation and cleanup rules superseded by new approved spec only for removal operations. Record RED/GREEN commit/run IDs and counts.
- [ ] Full CI matrix and zipapp build/run; review diff for bypass flags, removed safeguards, exact set checks, changes outside approved scope. Ensure PR remains draft/unmerged; report actual results, not estimates. Commit docs/test and verify final head CI.
- [ ] Native acceptance (manual; no unattended removal on user's machine): build from branch, run ./pipac -n; test ./pipac -o --backend pac with own config, inspect displayed unprotected orphan list and decline (exit 0, no mutation), then only if user approves remove real libxml2-legacy and verify subsequent pacman -Qdtq and protected set. Test mixed -poi with deliberately declined removal and subsequent operations (inspect all prompts, avoid unwanted installs). For actual FP/UV app/tool removal use disposable packages/refs or deliberate approval; verify native scope/runtime behavior and PKGBUILD separately before recommending merge. If unavailable, explicitly leave native gate open.

## Coverage self-review
D-01/02/05/08: P-01. D-03 superseded by D-05: P-01. D-04/06/07/09: P-01, P-02. Compatibility, docs and final verification: P-03. No implementation authorized by this plan alone.

## Follow-up — Flatpak unused detection (approved 2026-12-09)

- [x] RED: introduce tests for scoped API, missing bindings, query failures, malformed candidates, empty no-prompt, candidate drift, native removal, unexpected mutations, partial progress and renewed consent, plus CLI preflight/isolation. Commit 8fa9b6b, CI 48236414202: 144 tests, 7 expected failures and 10 errors on Python 3.14 (missing API and changed behavior).
- [x] GREEN: `fp.unused_refs(scope: str) -> set[str]` lazy binding, complete inventory subset check, consented native cleanup loop, preflight API query. Commit 4d92505, CI 48236526066: 144/144 tests on Python 3.10 and 3.14, hash seeds 1 and 42 (576 executions).
- [x] Update README, packaging template and design/execution record.
- [ ] Native integration: rebuild zipapp on Arch, validate selected user/system scope where configured, compare native candidate listing, decline a nonempty batch and verify exit 0, approve a disposable batch and verify exact removal, repeat when empty and verify no prompt. The user's direct API probe passed; new integrated implementation has not yet been run on their host. No merge/release.

## Follow-up — native Flatpak simplification (approved 2026-12-09; supersedes preceding follow-up)

- [x] RED: replace obsolete API and candidate consent tests with native scoped invocation, no Python prompt/bindings, related runtime removal, nonzero status, inventory changes and failed post-query tests; CLI regression for stopping on native refusal/failure. Commit 34aacfd, CI 48240425429: 136 tests, 10 expected failures and 5 errors on both Python versions.
- [x] GREEN: one interactive subprocess with check=True; retain read-only preflight and postchecks, remove unused_refs and bool result for runtime cleanup. Commit c6d4179, CI 48240510802.
- [x] Documentation and PKGBUILD template restore standard-library-only rule and document explicit runtime-cleanup exception to D-09. Earlier follow-up and acceptance criteria are historical, not current requirements.
- [ ] Native integration: rebuild and run `./pipac -o --backend fp`; check no-op, native refusal (exit 1), native consent including related refs, unchanged apps. Test only disposable/approved removals. No merge or release.
