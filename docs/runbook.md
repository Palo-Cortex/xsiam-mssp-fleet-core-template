# Fleet operator runbook

Every task is a reviewed diff — no console-only actions. Composition (which
packs) lives in `defaults.yml`/`groups`/`tenants`; versions live per ring in
`fleet/pins/<ring>.yml`.

## Add a new managed tenant
> **Easiest:** `python scripts/setup_wizard.py add-tenant` — verifies the API key
> against the tenant, stores the secret in the right Environment, writes the
> profile and opens the PR. The steps below are the manual equivalent.
> **TUI shortcut:** `python scripts/tenant_tui.py` does steps 1–2 visually —
> create/edit the profile with live `resolve.py` validation, a YAML preview,
> and an "add missing pins" helper for `fleet/pins/<ring>.yml` (with ring-gate
> warnings). Steps 3–4 (secrets, merge) are unchanged.
1. Create `fleet/tenants/<tenant>.yml` (copy the closest profile). Set `ring`,
   `credentials_ref`, and either `groups:` (managed as a group) or `extras:`
   (self-managed). Ring membership is just this `ring:` field — there is no
   rings.yml.
2. Ensure every pack the tenant composes is pinned in `fleet/pins/<ring>.yml`
   (add pins if you introduced new packs) — `resolve.py` errors on any unpinned pack.
3. Store its creds as one packed secret `<CREDENTIALS_REF>_CREDS` (JSON:
   `{"base_url":"…","api_key":"…","auth_id":"…"}`) in the ring's Environment.
   (The legacy flat trio `<REF>_BASE_URL/_API_KEY/_AUTH_ID` still works.)
   `scripts/load_creds.py <tenant>` is what CI uses to resolve them.
   Note: the `base_url` host must contain the tenant's name (or its `host_token:`
   override) — the converge hard-fails on a host mismatch to prevent deploying to
   the wrong tenant.
4. `resolve.py <tenant>` to sanity-check, then merge — `converge` deploys the ring.

## Add a group bundle / a vendor pack to a group
1. Create `fleet/groups/<group>.yml` (or edit one) listing pack **IDs** under `extras:`.
2. Add a pin for each new pack ID in every ring pin file that a subscriber lives in.
3. Subscribe tenants via `- <group>` under their `groups:`. One edit, fleet-wide.

## Promote a version (dev → qa → prod)
1. Author/bump the version in `fleet/pins/dev.yml`; merge → `converge` deploys dev.
2. Run **promote** (`promote.py --pack <id> --to qa`, or the workflow) → a PR
   copying the pin into `qa.yml`.
3. The PR must pass **ring-gate**: version present in the source ring on main
   (no-skip), soaked ≥ `min_soak_days` since it *merged* there, and within a
   change window for prod. The promote workflow also records the artifact in
   `fleet/artifacts.lock.yml` (`lock.py --write`); rings with `require_lock`
   refuse unlocked pins.
4. Merge → `converge` deploys qa. Repeat `--to prod` (prod tenants run under the
   `fleet-prod` Environment approval; `canary: true` tenants go first). The
   artifact is identical across rings; only the pin advances.

## Roll back a bad version (break-glass)
1. Revert the pin PR (or set the ring's pin back to the version it ran before).
2. Add the **`rollback`** label. ring-gate accepts a return to a version that
   ring already ran — no-skip, soak and the change window are waived. A version
   the ring never ran is still fully gated, label or not.
3. Merge (CODEOWNERS / reviewers still apply). converge deploys a rollback-only
   push even outside the change window; prod still waits for `fleet-prod`
   approval.
4. Afterwards, fix forward through dev → qa → prod as normal.

## Deploy outside a change window (emergency, non-rollback)
Run the **converge** workflow by hand for the ring with **break_glass** ticked.
It is logged as a warning on the run; use it only when a rollback isn't
enough. A merge that converge withheld for the window (the `blocked` job
failed) is deployed the same way — or by re-running converge for that ring
inside the next window.

## Package tenant-authored content (author in dev, validate in qa)
When custom content is built in the dev tenant's console (tenant-first), the
dev tenant keeps the raw content and never composes the packaged pack — qa is
the first ring that actually deploys it. Full worked example with per-step
file changes: [custom-pack-lifecycle.md](custom-pack-lifecycle.md).

1. Author in the dev tenant, then pull the content down into pack source
   (`demisto-sdk download -o Packs/<PackId> ...`), set `pack_metadata.json`
   (id, `currentVersion`), and regenerate the catalog
   (`python scripts/mssp_catalog.py --write`). PR → merge publishes the
   release zip (`release.yml`).
2. In a follow-up PR, pin the version in `fleet/pins/dev.yml` **without
   composing it on any dev tenant**. This deploys nothing — it is deliberate:
   the pin must enter at dev because ring-gate's no-skip rule only lets
   versions reach `qa.yml` by promotion from `dev.yml`. MSSP-authored packs
   are soak-exempt out of the head ring (soak on an artifact dev never runs is
   a dead timer), so promotion to qa is immediate regardless of qa's
   `min_soak_days` — dev soak gates third-party packs only. The qa → prod
   promotion then soaks normally (qa actually runs the pack), alongside
   review/sign-off (CODEOWNERS, the `fleet-prod` Environment) and the change
   window.
3. Promote (`promote.py --pack <PackId> --to qa`) and, in the same PR, compose
   the pack on a qa tenant (its `extras:` or a group it subscribes to).
   Merge → `converge` deploys qa — the first tenant to receive the pack.
4. The dev tenant intentionally diverges: it holds the content unpacked
   (console-authored), qa/prod hold it as the pinned pack. Drift never
   reconciles this — unpacked custom content is not a pack, so the drift job
   does not see it. Do not later compose the pack on the dev tenant: uploading
   it over the console originals risks ID collisions.

## Hold one tenant back
Set the version under that tenant's `pin_overrides:` (e.g. prodcustomer01 holds
`soc-optimization-unified: 3.9.4`). It wins over the ring pin for that tenant and
is not reported as drift.

## Flip an action live for a tenant
Framework config Lists are fleet-owned and tuned only through a **Config Overlay**
 — never a console edit, which convergence overwrites. Full end-to-end (merge
semantics, converge fan-out, drift):
[config-overlay-lifecycle.md](config-overlay-lifecycle.md).

1. Edit `fleet/config_overlays/<tenant>.yml` (create it if absent) and set the
   action's key under its List, e.g. `shadow_mode: false` for `isolate_host`
   under `SOCFrameworkActions_V3`. Patch only what you are changing — the pinned
   artifact supplies the rest. Fleet-wide tuning goes in
   `fleet/config_overlays/defaults.yml`; the tenant layer wins on conflicts.
   Only List ids registered in `defaults.yml` → `config_overlay_lists` are legal.
2. `resolve.py <tenant>` shows the composed Config Overlay; `deploy_tenant.py
   <tenant>` shows which List ids the converge will patch.
3. PR → merge. `converge` merges the patch into the staged copy of whichever
   pinned pack carries that List and uploads it, so the deployed List is
   `pinned ⊕ Config Overlay`. No pin changes. If no deployed pack carries the
   List, the run is an Incomplete Converge — fix the id and re-run.
4. Rollback is `git revert` of the overlay commit: the next converge redeploys
   the pinned value.

## Respond to drift
1. The **drift** workflow (`workflow_dispatch`; enable its commented-out
   schedule when live) opens an issue listing `tenant / pack / installed ≠ resolved`.
   Before enabling the schedule, give every tenant in an approval-guarded ring
   (prod) a read-only key (`setup_wizard.py drift-key`); `doctor` lists the
   tenants whose drift still waits for an approval.
2. Re-converge the tenant (re-run `converge` for its ring), or if the difference
   is intentional, set a `pin_overrides` entry so it is no longer drift.
3. Packs shown as **UNMANAGED** are installed but not resolved (a Marketplace pack
   or an orphan) — convergence deletes orphans within the bounded set; drift never deletes.
4. **LIST** rows are config-List content drift: a tenant's live List differs from
   `pinned ⊕ Config Overlay`, i.e. someone hand-edited it in the
   console. Re-converge to reset it; if the value should stick, land it as a
   Config Overlay change instead. Run it by adding the two List fixtures:
   `--lists-state fixtures/lists_state.sample.yml --pinned-lists fixtures/pinned_lists.sample.yml`.

## Remove a pack from a tenant/ring
Composition decides membership; pins only supply versions. So removal is a
**composition** edit:

> **TUI shortcut:** `python scripts/tenant_tui.py` does both steps — edit the
> tenant's composition, then "Remove unused pins…" cleans up
> `fleet/pins/<ring>.yml`. It only lists pins no tenant in the ring still
> composes (given your current edit) and warns to save the tenant first.

1. Delete the pack ID from wherever it is composed — `defaults.yml` `base:`
   (fleet-wide), a group's `extras:`, or the tenant's `extras:`. That alone is
   what removes it: on the next `converge`, the pack drops out of the resolved
   set, becomes an orphan, and is deleted via the XSIAM pack-delete API — but
   only if this fleet manages it (MSSP-authored, or pinned in `fleet/pins/`
   since the fleet was set up) and it isn't protected (customer prefix, the tenant's
   `custom:`, `defaults.yml › never_delete`). Anything else is never deleted.
2. Then clean up its now-unused entries in `fleet/pins/<ring>.yml`. This is
   hygiene only — a pin nothing composes is never read and deploys nothing.

Do **not** delete the pin first: a pack that is still composed anywhere in the
ring but has no pin is a hard `resolve.py` error, so ring-gate and converge
fail before anything is removed.

## Onboard a customer-owned (custom) pack
Full end-to-end (both repos' responsibilities, qa → prod on the customer
side, ownership transfer): [customer-pack-lifecycle.md](customer-pack-lifecycle.md).

1. The customer authors it in their overlay repo with the registered prefix
   (e.g. `acme-`) and deploys it with their own credentials.
2. Reference it here only if useful, under the tenant's `custom:` with
   `owner: customer`. The fleet never installs, versions, overwrites, or
   drift-checks it. `namespace_lint.py` enforces that referenced customer ids
   carry a registered prefix.
