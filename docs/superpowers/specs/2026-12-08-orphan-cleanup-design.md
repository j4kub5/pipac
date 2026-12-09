# Orphan cleanup and removal consent — approved design

Approved in discussion on 2026-12-08, D-01–D-09. Applies to PR #2 (v0.3.0). Motivating observation on Fractal: pacman -Qdtq reports libxml2-legacy, yay -Yc returns 0 but leaves it installed, and pacman -R --print accepts its removal. The exact yay v13.1.0 implementation was not verified; no dependency on that hypothesis.

## Approaches
- Selected: iterative native pacman query and nonrecursive removal, independent of AUR helper. One consistent source of truth; conservative about optional dependencies; no custom solver.
- Rejected: delegate cleanup to yay/paru while verifying pacman orphans; these algorithms need not agree.
- Rejected: implement a dependency graph/resolver in PiPac; unnecessary complexity.

## Approved behavior
- D-01: clean only pacman -Qdtq orphans absent from the union of regular and & Arch declarations, including standalone -o. With no lists, the protected set is empty. Do not remove and reinstall declared dependencies.
- D-02: sudo pacman -R, without -s or -n (preserve pacsave).
- D-03 as superseded by D-05: PiPac asks per iteration; after affirmative consent and target revalidation, run sudo pacman -R --noconfirm with exact sorted names. No double confirmation.
- D-04: explicit refusal skips the remaining cleanup operation, technical failure stops the invocation, without rollback.
- D-06: after refusal, other cleanup operations and installations, including Arch installation, continue.
- D-07: explicit refusal does not make the exit code nonzero when remaining operations succeed. Technical errors return 1, interrupt 130.
- D-08: verify exact Arch installed-name sets and installation reasons before/after each removal; no unexpected removal, addition or reason change. Requery orphans after each successful iteration.
- D-09: same removal-refusal semantics for Flatpak app removal, Flatpak unused-runtime cleanup, and UV removal. Existing scope/ref validation and native runtime progress checks remain. No change to confirmation semantics of installation, reason marking or list initialization.

## Implementation choices (proposed in plan, not additional user approvals)
Treat Flatpak app removal and unused-runtime cleanup as distinct operations: decline one, still offer the other. UV consent covers the whole displayed tool batch. Use a bool result for cleanup success vs explicit skip, exceptions for technical errors; EOF is not an explicit refusal. For Flatpak app removal, avoid a second native confirmation via --assumeyes after consent and revalidation, without --delete-data. Preserve existing Flatpak runtime consent scope and verification. Only use noninteractive removal flags after affirmative PiPac consent. No new configuration, dependencies, flags, or release. Python >=3.10, standard library, existing unittest and zipapp.
 
## Limits
Iterative -Qdtq does not discover isolated dependency cycles. Protection covers declared names, not undocumented manual consumers; native dependency validation remains enabled. Snapshot/requery mitigates but cannot eliminate concurrent package changes before the native transaction; no bypass of pacman's checks and no promise of rollback. Exact Arch verification concerns package identities and reasons, not versions or filesystem content. Native manager behavior needs real-host verification before merge.

Reference: https://wiki.archlinux.org/title/Pacman/Tips_and_tricks#Removing_unused_packages_(orphans)

## Approved Flatpak UX amendment (2026-12-09)

The user tested `Flatpak.Installation.new_system(None).list_unused_refs(None, None)` on their Arch host and received five unused runtime refs. This amendment supersedes the previous unconditional runtime prompt and the standard-library-only restriction **for optional Flatpak unused cleanup only**. Lazily load PyGObject/Flatpak 1.0; use new_system/new_user for the configured scope. Query before any selected mutation, then freshly after any app removal. Validate candidates against the complete installed runtime inventory. No prompt or native removal when empty; otherwise show exact refs and ask per batch, recheck all three snapshots before executing the existing scoped native `--unused --assumeyes` transaction. Verify no app changes, no runtime additions, and nonempty removal contained in consented candidates; reject contradictory native no-op. Requery with fresh consent for remaining/new unused refs. API/binding failure stops without a fallback. Refusal and technical error semantics remain unchanged. No own dependency solver or new options. Retaining --unused allows the native CLI to evaluate current usage; exact scope and postconditions still cannot guarantee atomicity against concurrent external changes.

API: https://docs.flatpak.org/en/latest/libflatpak-api-reference.html ; upstream CLI implementation: https://github.com/flatpak/flatpak/blob/main/app/flatpak-builtins-uninstall.c .

## Approved native Flatpak simplification (2026-12-09; supersedes the Flatpak UX amendment)

Real-host test: list_unused_refs reported five candidates, but Flatpak removed six refs, including org.freedesktop.Platform.codecs-extra. The earlier exact candidate check correctly stopped PiPac only after the native transaction had committed. The user approved delegating runtime cleanup and consent to one interactive scoped native command: `flatpak uninstall --system --unused` or `flatpak uninstall --user --unused`. No --assumeyes, --no-related, PyGObject, candidate prequery, extra prompt, retry loop or parsing of native output. Preserve runtime inventory preflight and compare app inventory and runtime subset before/after; reject additions or app changes. A successful command is sufficient evidence of native cleanup, not independent proof of exact removed runtime refs or absence of all unused refs. Any nonzero status, including native refusal, aborts PiPac; this is the explicitly approved exception to D-09. Other backends and explicit Flatpak app removal retain their consent semantics. Standard-library-only Python restored. Source: https://github.com/flatpak/flatpak/pull/1776 and https://github.com/flatpak/flatpak/blob/main/app/flatpak-builtins-uninstall.c .
