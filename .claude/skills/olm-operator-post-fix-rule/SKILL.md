---
name: olm-operator-post-fix-rule
description: Use when creating or re-syncing an olm_operators CRD access rule for an operator from the ccx OLMv0 role aggregation data file - rules that run on the fixed operator version and look for the errors the troubleshooting KCS describes when access to the operator's CRDs changed. Takes the operator package name; works as a first run and as a rerun (changed or updated troubleshooting KCS). Handles the whole flow - branch setup, plan approval, implementation, commit, push and PR.
---

# OLM operator CRD access rules (OLMv0 role aggregation family)

**Args**: one or more `operator_package_name` values (e.g. `multicluster-global-hub-operator-rh`), the main input.
Optionally a Jira key (e.g. `PDRIVE-1446`) when the user refers to a ticket; most runs have none. If no operator is
given, run the Step 1 report, show the operators that need work, and ask the user which to do.

Each rule runs when an operator's **fixed** version is installed and looks for the errors or symptoms that its
**troubleshooting KCS** ("X fails after upgrading to the fixed version") describes.

**One troubleshooting KCS per operator.** If a ccx entry lists more than one, **do not create a rule** for that
operator: skip it and report it in the final summary (Step 8) so the articles can be reviewed. If a rule already
exists for an operator whose ccx entry now lists more than one, don't change it; report it the same way.

### Flow and user checkpoints

| Step | What happens | Stop and ask the user |
|---|---|---|
| 0 | Git setup: update `main` from upstream, create the branch | if the tree is dirty, a merge/rebase is in progress, or the branch exists |
| 1-2 | ccx report, fetch the KCS article | the user fetches the article with their own token |
| 3 | Read the KCS, map every Diagnostic Step | - |
| 4 | **Implementation plan** | **always: wait for approval before writing code** |
| 5-7 | Rule, tests, verification | - |
| 8 | Final summary: ccx data mismatches, KCS problems, operators without a rule | - |
| 9 | Commit, rebase, push, PR (and a Jira comment only if a ticket was given) | **ask before each action** |

Never commit, push, create a PR or comment on Jira without an explicit yes for that action.

### Where the data comes from

- **ccx** is the `ccx/ccx-rules-ocp` GitLab repo, owned by the CCX (Insights rules) team. Its data file
  `ccx_rules_ocp/data/cve_2026_133354_olmv0_role_aggregation_privilege_escalation.json` lists the affected operators
  (fetched in Step 1). A **ccx entry** is one operator's record in that JSON.
- **KCS** is a Red Hat Knowledge Base article that a ccx entry points to in `troubleshooting_kcs` (fetched in
  Step 2). The separate `kcs` field is not used to create rules.

Also follow @.claude/skills/new-rule/SKILL.md and @.claude/rules/in-cluster-check.md, with these overrides for this
rule family:

- **Domain and profile are fixed** (see Step 5): don't ask the user which profile or domain to use.
- Rules call the cluster through `self.oc_api` (`OrchestratorRule`), not `run_cmd()`, so `SafeCmdString` does not
  apply to them.
- **Links**: never add the KCS to the rule's `links` (the KCS URL appears only in the failure message). The rule's
  link will be its Confluence page, but **don't create the Confluence page at this stage**: pages are created once
  the rules are confirmed and about to be released. Until then `links` stays empty.

### ccx is the source of truth

Every value that exists in the ccx entry (operator display name, package name, CVE, fixed/affected versions per
stream, `troubleshooting_kcs` id) is taken from ccx and treated as correct, even when the KCS says otherwise. The
KCS supplies only what ccx does not carry: the symptom, error text, CRDs and diagnostic commands.

When something in ccx looks wrong against the KCS (different fixed version, different channel or stream, a missing
stream, a KCS id that doesn't match the operator, ...), **do not change the rule to follow the KCS**. Use ccx, and
collect the mismatch for the final summary (Step 8), where it becomes a question for the ccx data owners.

### What "CRD access" means here

The CVE: OLMv0 aggregated each operator's CRD permissions into the built-in `admin`/`edit` roles, so any namespace
admin could create the operator's CRs and make the operator act with its own, wider privileges. Every fix restricts
what can be done **through the operator's CRs**, usually in one of three ways (a KCS may describe another shape):

| What the fix restricts | Error or symptom to look for | Examples |
|---|---|---|
| **Who** may create or change the CR | admission denial (HTTP 403) naming the webhook or ValidatingAdmissionPolicy | COO, KMM, ACM, Tempo, ESO, MTV, Connectivity Link, Policy Controller |
| **Which namespaces'** CRs the operator still processes | CR status message/condition, Events, or CRs silently ignored | Kiali, Streams Console, Compliance, Exploit IQ, OpenTelemetry, Global Hub |
| **Which CR fields** the operator still honors | CR status or operator log error, leftover objects | AAP `backup_pvc_namespace`, AMQ scaledown/drain, Automation Orchestrator `spec.ingress.host` |

### When to create a rule for an operator

Create a rule for an operator **only if all three conditions hold**. If any fails, do not create a rule.

1. Its ccx entry has a **`troubleshooting_kcs`**. Only that field counts. The old `kcs` field is ignored (the ccx
   rule ignores it too); `sync_report.py` shows a package that has only `kcs` as `LEGACY_KCS` for a human to check.
2. The KCS gives a **concrete error or object** a rule can find (Step 3). Never invent a pattern.
3. The rule can run **the exact commands** of the KCS **Diagnostic Steps** for every step that confirms the problem,
   and each of them is **safe** to run (see "The rule must never harm the cluster" in Step 3). The only change
   allowed is narrowing a command whose output would be large (Step 3, "Large output"). Equivalent logic, a
   different command or a different data source does not count. If any confirming step can't be run this way, do
   not create the rule; report the operator and why in the final summary (Step 8).

Do not decide from the KCS title or the table above that an operator "is not a CRD access change". The table lists
the usual shapes, not a limit: take whatever symptom the Issue and Diagnostic Steps describe, and write a rule only
for what the article shows to be a failure on its own (an expected state is not one).

A "nothing to find" decision is **not recorded**; every rerun re-evaluates it from the KCS.

### Working directory for shared files

Files exchanged between Claude Code and the user's terminal live under `~/.cache/incluster-checks/`, never `/tmp`:
Claude Code may run in a sandbox (for example the VS Code flatpak) whose `/tmp` is not the host's `/tmp`, while the
home folder is shared.

| Path | Content |
|---|---|
| `~/.cache/incluster-checks/ccx/master.json` | the ccx data file |
| `~/.cache/incluster-checks/ccx/troubleshooting_kcs_ids.txt` | troubleshooting KCS ids written by `sync_report.py` |
| `~/.cache/incluster-checks/kcs-raw/` | raw KCS API responses fetched by the user |
| `~/.cache/incluster-checks/kcs/` | the articles converted to markdown |

---

## Step 0: git setup (before anything else)

Follow @.claude/rules/git-workflow.md.

1. Run `git status`. If a merge, rebase or cherry-pick is in progress, or there are uncommitted changes to tracked
   files, **stop and ask the user** what to do (abort, commit, stash, or handle it themselves). Never discard work
   on your own. Untracked files that don't conflict can stay.
2. Update `main`:
   ```bash
   git checkout main
   git fetch upstream
   git rebase upstream/main
   ```
   If `upstream` is missing, suggest `git remote add upstream https://github.com/RedHatInsights/incluster-checks.git`.
3. Create the branch, named from the operator with the shared prefix `olm_crd_access_`:
   - one operator: `olm_crd_access_<operator_package_name>` (e.g.
     `olm_crd_access_multicluster-global-hub-operator-rh`)
   - several operators: `olm_crd_access_sync_<YYYY-MM-DD>`
   - if the user gave a Jira key, put it first: `<KEY>_olm_crd_access_<operator_package_name>`
   - if the branch already exists, ask whether to switch to it or use another name
   ```bash
   git checkout -b <branch-name>
   git branch --show-current
   ```

Continue only once the branch is checked out.

---

## Step 1: what changed (run every time)

Fetch the ccx data file and compare it with the existing rules. No token needed, run from the repo root:

```bash
CACHE=~/.cache/incluster-checks
mkdir -p "$CACHE/ccx" "$CACHE/kcs" "$CACHE/kcs-raw"
CCX_URL="https://gitlab.cee.redhat.com/api/v4/projects/ccx%2Fccx-rules-ocp/repository/files/ccx_rules_ocp%2Fdata%2Fcve_2026_133354_olmv0_role_aggregation_privilege_escalation.json/raw?ref=master"
curl -sS -o "$CACHE/ccx/master.json" -w "HTTP %{http_code}\n" "$CCX_URL"
python3 -I .claude/skills/olm-operator-post-fix-rule/sync_report.py \
  "$CACHE/ccx/master.json" "$CACHE/kcs" \
  src/in_cluster_checks/rules/olm_operators/crd_access "$CACHE/ccx/troubleshooting_kcs_ids.txt"
```

If `curl` fails with `self-signed certificate in certificate chain`, the sandbox doesn't see the host's trust store
(which has the Red Hat internal root CA). Retry with
`--cacert /run/host/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem` if that file exists; never use `-k`.

The report writes the troubleshooting KCS ids for Step 2 and prints one line per operator package. ccx keys entries
by CSV display name, so one package can have several entries (e.g. a renamed operator); the report groups them by
`operator_package_name` and matches rules by their `operator_package_name`. If a requested operator is not in the
report at all, tell the user it is not in ccx and stop for that operator.

Run Step 2 (fetch the article), then run the report **again**: `KCS_UPDATED` is only reliable with freshly fetched
articles. Then act on the line of each requested operator:

| Status | Meaning | Do |
|---|---|---|
| `NEW` | troubleshooting KCS, no rule yet | Steps 3-7: read the KCS, plan, create the rule, or decide there is nothing to find |
| `KCS_CHANGED` | the rule's `kcs_sources` id differs from ccx (article replaced) | read the new article; rework logic, tests, and `kcs_sources` (new id and date) |
| `KCS_UPDATED` | cached "KCS last modified" is newer than the rule's `kcs_sources` date | diff the article against the rule: check every relevant section (symptoms, diagnostic steps, resolution, fixed versions), e.g. `error_patterns`, checks, fixed versions; update if needed, then bump the `kcs_sources` date in `crd_access_operators.json` even when nothing changed |
| `NOT_FETCHED` | the article is not in the cache | Step 2 |
| `UP_TO_DATE` | rule matches ccx and the article | nothing; tell the user |
| `MULTI_KCS` | a ccx entry lists more than one troubleshooting KCS | skip: create or change no rule, report it in the final summary (Step 8) |
| `NOT_IN_CCX` | a rule's package or its troubleshooting KCS is gone from ccx | investigate, see below; don't delete the rule automatically |
| `LEGACY_KCS` | only the old `kcs` field | check the ccx entry; no rule from it |

### `NOT_IN_CCX`: why an operator or KCS can disappear

The data file has had one commit so far (7dd91fdc, MR !2610, 2026-12-23); nothing has been removed yet. Before
changing a rule, find the reason in the file history:

```bash
curl -sS "https://gitlab.cee.redhat.com/api/v4/projects/ccx%2Fccx-rules-ocp/repository/commits?path=ccx_rules_ocp/data/cve_2026_133354_olmv0_role_aggregation_privilege_escalation.json&per_page=20"
```

Likely reasons, and what to do:
- **Display name changed** (ccx matches by display name): the package is usually still there under a new key, so
  the report won't show `NOT_IN_CCX`. If the package name changed too, update `operator_package_name`.
- **Troubleshooting KCS removed or merged** into another article: check the old article still exists; if it was
  retired, follow its replacement (`KCS_CHANGED` path).
- **Entry removed because the operator was wrongly listed** or is no longer affected: ask the ccx rule owners
  (author of the commit) before removing the rule.

---

## Step 2: save the troubleshooting KCS articles

Never write detection logic from memory or from a title. Save the articles, read them, then write the logic.

**Where:** `~/.cache/incluster-checks/kcs/<kcs-id>.md` (outside the repo on purpose: subscriber-only Red Hat content
must **never** be committed to this open-source repository, and this includes pasting whole paragraphs into
tests or docstrings; use only short error-message fragments).

Troubleshooting articles are subscriber-only, so they need the user's offline token. The token is used **once, by
a person**. The rules never use it at runtime. Never ask for the token, never read it from the environment, and
never write it to a file.

Give the user the command below with `KCS_IDS` already filled in (the ids of the requested operators, from the
report), then wait until they confirm every id printed `HTTP 200`.

1. Generate an offline token at https://access.redhat.com/management/api ("Generate token").
2. Run this in **your own terminal**. The token is read hidden, never stored in a file or shell history, and
   unset afterwards:

   ```bash
   KCS_IDS="<ids>"   # all ids: KCS_IDS=$(cat ~/.cache/incluster-checks/ccx/troubleshooting_kcs_ids.txt)
   read -rs -p "Red Hat offline token: " RH_OFFLINE && echo
   ACCESS_TOKEN=$(curl -s https://sso.redhat.com/auth/realms/redhat-external/protocol/openid-connect/token \
     -d grant_type=refresh_token -d client_id=rhsm-api -d refresh_token="$RH_OFFLINE" \
     | python3 -c 'import json,sys; print(json.load(sys.stdin).get("access_token",""))')
   unset RH_OFFLINE
   mkdir -p ~/.cache/incluster-checks/kcs-raw
   for id in $KCS_IDS; do
     curl -s -o ~/.cache/incluster-checks/kcs-raw/kcs_$id.json -w "$id HTTP %{http_code}\n" \
       -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/json" \
       -X POST -d "{\"q\": \"id:$id\"}" "https://access.redhat.com/hydra/rest/search/v2/kcs"
   done
   unset ACCESS_TOKEN
   ```
3. Every id must print `HTTP 200` (access tokens expire after about 15 minutes; offline tokens after 30 days
   unused).
4. Convert to markdown in the cache. No token needed, so Claude Code runs this itself:

   ```bash
   python3 -I .claude/skills/olm-operator-post-fix-rule/kcs_to_md.py ~/.cache/incluster-checks/kcs \
     ~/.cache/incluster-checks/kcs-raw/kcs_<id>.json ...
   ```

**HTTP 200 does not mean the article is complete.** Without entitlement the API still returns 200, but every
section except Issue is the text `subscriber_only`. The converter reports `full text` or `INCOMPLETE (<section>
redacted)` per article (exit code 1 if any are incomplete) and `ERROR` for a file with no article (wrong id or
expired token). Re-fetch incomplete ones with an entitled token, or paste the Diagnostic Steps from a logged-in
browser into the cached `.md`.

`(article has no <section> section)` is not a fetch problem; the article just lacks it. If it is Diagnostic Steps
(e.g. 7151620), take the checks from Issue and Resolution.

To check the cache at any time:

```bash
grep -lE '^subscriber_only$|INCOMPLETE' ~/.cache/incluster-checks/kcs/*.md
```

Other endpoints don't work: `api.access.redhat.com/rs/solutions/<id>` returns HTTP 410 (decommissioned), and the
`access.redhat.com/solutions/<id>` page ignores the bearer token and shows "Subscriber Exclusive Content".

---

## Step 3: extract the symptoms (Diagnostic Steps first)

Read `~/.cache/incluster-checks/kcs/<troubleshooting-id>.md`. **Diagnostic Steps** is the main source: it gives the
commands support uses to confirm the problem, and the rule runs **those commands**. Use **Issue** for the exact error
text and the list of symptoms. Write down:

1. **Every Diagnostic Steps command**, in order, exactly as written (command, arguments, output format, any `| grep`
   stage), and for each one what output means "affected" (or, for a step that confirms an expected state, what that
   state is). The symptom is looked for where these commands show it: don't move it to another source (for example
   reading a CR status instead of the `oc logs` the KCS runs).
2. **A short, stable fragment** of the message to match (a regular expression), not the whole sentence.
   Placeholders such as `[istio-system]` or `<broker>-ss-1` become `.*`.
3. **The CRDs involved**: which operator CRs the symptom lives on (full `plural.group` names).
4. **Fixed version(s)** after which the symptom can appear: **taken only from the ccx entry's `affected_versions`**
   (every ccx entry has it; one `"<floor>: <upper>"` range per stream, and the upper bound is the first fixed
   version). ccx is the source of truth. Still compare them with the versions the KCS names (Issue/Environment,
   per channel when relevant); on any mismatch use the ccx value in the rule and record the mismatch for the
   final summary (Step 8). See "Version values and format" in Step 5.
5. **What the fix changed** (what access through the CRs is now refused or ignored), in one sentence. It goes into
   the failure message.

### Run the Diagnostic Steps commands as written

The rule runs **each command of the KCS Diagnostic Steps exactly as written**: the same command, arguments, output
format and `| grep` pattern, and decides "affected" from that output the way the KCS does. Don't replace a command
with equivalent logic, a different command or a different data source, and don't add or remove flags (no
`-o json` in place of `oc describe`), except to narrow a large output (below). The only thing filled in is a
placeholder (`<namespace>`, `<pod>`, `<cr-name>`, `$OPERATOR_NS`), with values read from the cluster.

**`| grep` stages.** Run them with the `grep` argument of `oc_api.run_oc_command()`, which pipes `oc` into `grep`
without a shell, so only the matching lines reach the rule (`oc` still reads the full source; the grep filters
client-side):

```python
rc, out, err = self.oc_api.run_oc_command(
    "logs", ["-n", namespace, "deployment/<operator>", "--since=10m"], grep="-i ignoring <kind> outside"
)
```

- The value is the KCS grep: optional flags first, then the pattern. Only `-i`, `-v`, `-w` and `-x` are accepted.
- The pattern is an extended regex (`grep -E`). Most KCS greps are basic regex, so translate what differs (`\|`
  becomes `|`, `\(`/`\)` become `(`/`)`, a literal `|` `(` `+` `?` `{` becomes escaped). `\b` and anchors work as is.
- No match is an empty stdout with `rc` 0, not an error; `rc` and `stderr` are `oc`'s.
- In tests the mock key gets the grep value as a third element: `("logs", (...args), "-i ignoring <kind> outside")`.
- A table output's header row is not a resource row. With `grep -v` the header usually survives the filter, but the
  pattern can also drop it: when the KCS says "any row returned", skip the first line only if it is the header (its
  columns are the column names, e.g. `NAMESPACE  NAME ...`); otherwise it is a resource row and counts.
- **A `| grep` stage makes a command not heavy only when it selects the specific lines the KCS reads**: its pattern
  is the message, resource name or policy name the KCS looks for, so only those lines reach the rule. A grep that
  keeps most of the output (a `-v` that drops only noise, a generic word such as `error` or `warning`, a field every
  line carries) doesn't count: judge the command as if it had no grep. When it does count, this covers `oc logs` and
  also `oc adm node-logs`, including API server audit logs, e.g.
  `oc adm node-logs --role=master --path=kube-apiserver/audit.log | grep '<resource-or-policy-name>'` where the
  fragment is the resource or policy name the KCS's filter selects on, not a key every audit event has (`"verb"`,
  `responseStatus`, `"kind":"Event"`). Run it with `grep=` and raise `timeout` for a large source (e.g. 300 s for
  audit logs); don't classify it as heavy.
  **The grep does not reduce the cluster-side read.** It filters client-side: for `oc logs` and `oc adm node-logs`
  the API server (and, for node logs, each node) still reads and sends the full log, and the grep only drops lines
  after they arrive. The cost that remains is a read-only transfer bounded by `timeout`, so these commands are
  allowed. State that cost in the plan (Step 4) and the rule docstring: the source read in full (e.g. the full audit
  log from every master) and the timeout that bounds it.
- **`jq`, `sort` and `uniq -c` stages after the grep** run in Python on the grep output, with the same filter,
  fields and counting (e.g. `jq 'select(.responseStatus.code==403)'` becomes parsing each line as JSON and keeping
  code 403; `sort | uniq -c` becomes a count per distinct line). When a line can carry a prefix before the JSON
  (`oc adm node-logs` on several nodes), parse it from the first `{`. Write the full KCS pipeline in the docstring
  and say which stages run in Python.
- **Commands that use `awk` are not accepted.** A confirming step with an `awk` stage can't be run: no rule for the
  operator; report it in Step 8.

**Large output.** When a command as written would return a large output, narrow it so it returns only what the
KCS looks for, while still finding everything the original finds:

| The command as written | Narrow it by |
|---|---|
| prints a large output that the KCS then reads for one message | adding the grep for that message (`\| grep -i "<fragment>"`) |
| lists a large resource set cluster-wide (`oc get pods -A`, events, secrets) when the KCS only cares about some | the namespace, label or field selector that matches what the KCS looks for |
| `oc adm node-logs` (audit or other node logs) read whole and then filtered by `jq` | the grep for a fragment that every line the `jq` filter keeps must contain (e.g. the policy or resource name it selects on); the `jq` stage then runs in Python |
| `oc logs` with no `--since`/`--tail` bound | the grep for the message the KCS looks for (only matching lines reach the rule; `oc` still reads the full log). Add `--since` only when the KCS gives a time window: a bound of your own can miss older confirming messages |

Every narrowing goes into the plan (Step 4) and the rule docstring, with the reason. If a command can't be narrowed
without losing what it confirms, it can't be run: see below.

### The rule must never harm the cluster

Do not create the rule if any command that confirms the problem is:

| Not run because it is | Examples |
|---|---|
| **Unsafe (writes or side effects)** | create, patch, delete, scale, restart, `oc exec`/`oc rsh` into workloads, `--dry-run=server` (it still runs admission webhooks) |
| **Heavy, and can't be narrowed** | a full log or resource dump that the KCS reads as a whole, with no fragment to grep for. A command is not heavy (audit-log scans included) when its `\| grep`, as written or added from the "Large output" table, selects only the specific lines the KCS reads (the message, resource or policy name it looks for); a grep that keeps most of the output doesn't make it lightweight. The grep filters client-side and doesn't reduce the full cluster-side read for `oc adm node-logs` or `oc logs`; such a command stays allowed because the remaining cost is a read-only transfer bounded by `timeout`, and that cost must be stated in the plan and docstring |
| **Needs input the rule doesn't have** | a user or service account to impersonate (`oc auth can-i --as=<user>`), a tenant account, a file the KCS asks you to prepare |

In each case **don't create the rule and don't ship a weaker rule** that drops or replaces the step. Report it in the
final summary (Step 8): the operator, the KCS id, the command (short, no copied paragraphs) and why it can't be run
(which row above, and what makes it unsafe or heavy).

Commands that only read configuration the KCS tells you to look at (an operator environment variable, the console
plugin objects) are cheap: run them as written, and show the value in the finding when it explains it.

### Steps that don't confirm the problem

These are the only steps the rule may leave out, each listed in the plan and the docstring with its reason:

- **A step that only finds a placeholder value** (e.g. "find the operator namespace"): read the value from the
  cluster another way (Subscription, CSV). If the command doesn't work as written, report it in Step 8.
- **A step the prerequisite already does** (e.g. "check which version is installed").

A step that **confirms an expected state** (e.g. "the output must include the webhook name") is not left out: run it
as written and **warn** when the state is not what the KCS expects.

### Other limits

**Don't add checks the KCS doesn't suggest.** Every check in the rule must trace to a Diagnostic Step, or to the
Issue/Resolution text when Diagnostic Steps has no concrete message or object. Extra checks that seem useful are
left out; mention them to the user instead.

**Don't run a check on more objects than the KCS does.** If the article says a mechanism or leftover object exists
only for CRs with a certain configuration ("only when X is enabled"), read that configuration from each CR's spec
(a missing field means the operator's default) and skip the CRs that don't match. Otherwise the rule reports
objects the KCS says are unaffected.

**Missing CRDs.** When the KCS runs `oc get <kind> -A` for a CRD that may not be installed on every cluster, treat
"the server doesn't have a resource type" as "no resources"; any other error raises `UnExpectedSystemOutput`.

If an error is raised only at admission time (HTTP 403 when creating a CR), the rejected object is never stored, so
a rule can't find it. If any Diagnostic Step confirms it by creating a CR or a server-side dry run, there is no rule
(unsafe, see above), even when the other Diagnostic Steps are read-only commands on existing objects: don't
ship a rule that runs only the read-only steps.

If no article gives a concrete message or object, there is no rule for this operator.

---

## Step 4: implementation plan (wait for approval)

Before writing any code, show the user one plan per operator and **wait for approval**. Include:

- Operator display name, `operator_package_name`, report status, KCS id and its last-modified date.
- Fixed versions from ccx, and any mismatch with the KCS.
- A table of **every** Diagnostic Steps command: `run as written` / `narrowed` (how and why) / `left out` (placeholder
  or prerequisite step), and the output that makes the rule fail or warn.
- The result model: what is FAILED, what is WARNING.
- Files to create or change (see Step 5), the domain (`OlmOperatorsValidationDomain`) and the profile
  (`verify-olm-upgrade-status`).
- If the operator gets no rule: why (which condition or which unsafe command).

Apply the user's changes to the plan, then continue. Don't start Step 5 without an explicit go-ahead.

---

## Step 5: write the rule

### Prerequisite: the **fixed** version is installed

`is_prerequisite_fulfilled()` returns `PrerequisiteResult.not_met()` only for "does not apply" conditions:

| NOT_APPLICABLE when | Why |
|---|---|
| operator not installed via OLM (no Subscription with an installed CSV) | nothing to check |
| installed version is **still affected** (lower than the fix of its stream/channel) | the symptom is caused by the fix, so it cannot occur yet |
| the KCS lists an install mode that is not affected (e.g. single-namespace) | the symptom cannot occur |

The error search itself belongs in `run_rule()`, not in the prerequisite.

### Self-contained code (required)

The CRD access rules, their base and their tests are **self-contained**. Allowed imports:
`core/` (`OrchestratorRule`, `RuleResult`, `PrerequisiteResult`, `UnExpectedSystemOutput`), `utils/`
(`version_utils`, `parsing_utils`, `enums`) and the `crd_access` base. Each rule defines its own operator identity,
CRDs and fixed versions.

Shared logic goes **once** into `src/in_cluster_checks/rules/olm_operators/crd_access/olm_crd_access_base.py`
(`OlmCrdAccessRule(OrchestratorRule)`), never per rule.

**Read `olm_crd_access_base.py` before writing a rule** and reuse its helpers (operator metadata, install and fixed
version detection, CRD and CR listing, status-condition search, `build_result()`). The file is the source of truth.
Before adding a helper to a rule, check the base class and
all existing rules in the same domain for reusable logic.
If two or more rules need the same logic, move it to the
base class and update them to use it.
Do not modify rules marked as `MULTI_KCS`.

Some existing rules predate the "run the Diagnostic Steps as written" policy (they read `-o json` instead of the KCS
command, or list steps as "not automated"). Reuse their structure, not those shortcuts.

What a rule sets or overrides:

- Class attributes: `supported_profiles = {"verify-olm-upgrade-status"}`, `operator_package_name`,
  `error_patterns`, `symptom_header`, `fix_summary` (plus its own CRDs, kinds, labels).
- `summarize_message(message)` to shorten the text shown per finding (the default returns the operator's message
  unchanged).
- `find_status_symptoms(resources)` when a status symptom needs extra filtering: it receives the full CR objects,
  so it can read the CR's spec (e.g. a KCS "only when X" configuration gate) before matching conditions.
- `run_rule()` when the symptom is not a CR status message or the rule runs its own commands; it must end with
  `build_result()` (FAILED for symptoms, WARNING for review-only items and unexpected states, PASSED otherwise).

**Keep the failure message short** (like the other domains: the failing items plus one line of context):

- Header (with the one fact the reader needs, e.g. the approved namespaces), one short line per finding, one
  sentence `fix_summary`, then the KCS link.
- **Never put the solution in the message** (no `resolution_hint`): remediation can change, so the KCS link is the
  single place for it.
- Override `summarize_message()` when the operator's message is long and the header already carries its facts.

### Domain, profile and registration (required)

Every rule of this family:

- sets `supported_profiles = {"verify-olm-upgrade-status"}` (defined in `src/profiles/profiles.yaml`; don't ask the
  user, and never use `general` or another profile);
- is registered in `OlmOperatorsValidationDomain.get_rule_classes()` in
  `src/in_cluster_checks/domains/olm_operators_domain.py` (never in another domain), keeping the list alphabetical;
- is added to `ALL_RULES` in `tests/domains/test_olm_operators_domain.py` (that test checks the profile, the
  registration and the `crd_access_operators.json` entries).

### Naming and files

- One file per operator: `src/in_cluster_checks/rules/olm_operators/crd_access/olm_crd_access_<operator>_validations.py`.
- Class `<Operator>CrdAccessCheck`, `unique_name = "<operator>_olm_cve_crd_access_check"`, `title` like "Check
  Kiali operator for CR reconciliation failures after the fix".
- `operator_package_name` is a plain string literal (`sync_report.py` reads it from the source).

### Rule docstring: the Diagnostic Steps it runs (required)

The class docstring has these parts:

1. What the rule checks and when it fails or warns (as in the existing rules).
2. **`Diagnostic Steps of the KCS run by this rule:`** each command exactly as the rule runs it (placeholders kept as
   in the KCS; a narrowing marked with its reason) and what output makes the rule fail or warn.
3. **`Diagnostic Steps of the KCS left out:`** (only if any) each placeholder or prerequisite step and its reason.

```python
    Diagnostic Steps of the KCS run by this rule:
        - ``oc describe <kind> <cr-name> -n <namespace> | grep "<message>"``: any matching line fails the rule.
        - ``oc get mutatingwebhookconfiguration <name> -o jsonpath='{.webhooks[*].name}'``: warns when the output
          lacks ``<webhook>``.

    Diagnostic Steps of the KCS left out:
        - ``OPERATOR_NS=$(oc get deployment <operator> -A ...)``: only finds the namespace, read from the Subscription.
```

On a rerun (`KCS_CHANGED` / `KCS_UPDATED`), compare these lists with the new article's Diagnostic Steps command by
command and update the rule to run the new commands as written. If a new or changed confirming command can't be run
(Step 3), the rule no longer qualifies: don't keep a partial rule; report it in Step 8 and ask the user whether
to remove it.

### Operator metadata: `crd_access_operators.json` (required)

The operator metadata lives in one file, `src/in_cluster_checks/rules/olm_operators/crd_access/crd_access_operators.json`,
keyed by `operator_package_name`. The base loads the entry when the rule class is defined (a missing entry fails at
import), and `tests/domains/test_olm_operators_domain.py` checks that the file and the registered rules match one to
one. Add an entry for every new rule; on `KCS_CHANGED`/`KCS_UPDATED` edit only this file for the dates:

```json
"<operator_package_name>": {
  "display_name": "<operator display name for messages>",
  "cve": "<operator CVE>",
  "affected_versions": ["<stream floor>: <first fixed version>"],
  "kcs_sources": {"<troubleshooting-id>": "<KCS last modified timestamp from the cache file>"}
}
```

- `affected_versions` is copied from ccx as is (same field name and `"<floor>: <first fixed>"` strings, one per
  stream). There is no per-channel handling: ccx carries one fixed build per stream (the OLM team removed the
  overlapping channel ranges, e.g. AAP cluster-scoped vs namespace-scoped), so don't add channel keys.
- **Version values and format.** Copy the ccx entry's `affected_versions` unchanged and keep the spelling ccx uses,
  because that matches the CSV version spelling. If the KCS names different versions, including a different
  spelling that would not match the CSV version string, still use ccx's and add the mismatch to Step 8.
- `kcs_sources`: the KCS "last modified" timestamp the logic is based on. Bump it after re-checking an updated article
  (even if the logic didn't change); `sync_report.py` compares it with the cached KCS date.

---

## Step 6: tests

`tests/rules/olm_operators/crd_access/test_olm_crd_access_<operator>_validations.py`, using the builders in
`tests/rules/olm_operators/crd_access/crd_access_test_helpers.py` (Subscription/CSV outputs, CRs, `with_conditions`).
The mocked commands must be exactly the commands the rule runs.

- `scenario_prerequisite_not_fulfilled`: not installed; still-affected version.
- `scenario_prerequisite_fulfilled`: fixed version installed (per stream shape when relevant).
- `scenario_passed`: fixed version, healthy output of every command (and a missing optional CRD, if handled).
- `scenario_failed`: one scenario per confirming command; assert the failure message names the object and the fix
  summary.
- `scenario_warning`: each expected-state step whose state is wrong, and unreadable inputs reported as warnings.
- `scenario_unexpected_system_output`: a command failing for an unexpected reason.
- For every "only when X" condition from the KCS, add a `scenario_passed` with a CR that has the symptom but doesn't
  meet the condition, to prove the rule doesn't run wider than the KCS. When the field has a default, add a scenario
  that omits it: `scenario_passed` if the default does not satisfy the condition, otherwise `scenario_failed`. Also
  keep one scenario with the field set explicitly to the qualifying value.
- For every `| grep` applied in Python, include output the grep must drop (header row, healthy lines, rows the `-v`
  pattern excludes).
- Use **short, paraphrased** messages in fixtures, never copied KCS paragraphs.

## Step 7: verify

```bash
source .venv/bin/activate
pytest tests/rules/olm_operators tests/domains -v
pytest --cov=src/in_cluster_checks --cov-report=term-missing
pre-commit run --all-files
```

Every check must pass. Then re-run `sync_report.py` (Step 1): every operator whose rule was created or updated in
this run must show `UP_TO_DATE`. Operators that got no rule (still `NEW`) or were skipped (`MULTI_KCS`) keep their
status; they are reported in Step 8, not treated as a failure here.

## Step 8: final summary (once, after all operators of the run are done)

Three parts. Write each one even when it is empty ("none").

**1. ccx data mismatches (questions for the ccx data owners).** The rule always uses the ccx values, so a ccx value
that disagrees with the KCS can make the rule check the wrong versions or miss the operator. Each mismatch becomes a
question the user can paste, without further research, into a message to the owners of the ccx data file (the
author of its last commit, see `NOT_IN_CCX`). If there are none, say "No ccx/KCS mismatches found." One question
per mismatch:

- **Operator**: display name and `operator_package_name`
- **ccx value**: the field and the exact value in ccx
- **KCS value**: article id, section, and the exact short value or fragment it gives (never whole paragraphs of
  subscriber-only text)
- **Question**: what exactly disagrees and which side is right

Also ask about streams the KCS clearly requires that have no `affected_versions` range in ccx, ccx entries whose
`troubleshooting_kcs` article doesn't describe that operator, and version spelling differences that would not match
the CSV version string. List every operator skipped as `MULTI_KCS` with its ids, so the articles can be reviewed.

**2. KCS problems**: Diagnostic Steps commands that don't work as written, or whose filter is wrong (e.g. a grep that
also hides rows it shouldn't). The rule follows the KCS; these are for the article authors.

**3. Operators without a rule**: every operator for which no rule was created (or an existing rule no longer
qualifies), with the KCS id, the command (short, no copied paragraphs), the reason (unsafe, heavy or needs input)
and what exactly makes it so (for example "full log dump with no fragment to grep for", "creates a test CR").

## Step 9: commit, push, PR (ask before each)

1. **Commit?** Show the changed files and a one-line summary of each rule, and ask. On yes, commit with conventional
   commits and the attribution rules of @.claude/rules/git-workflow.md (`Assisted-by`, never `Co-Authored-By`):
   - `feat: add <operator> OLM CRD access rule` (or `feat: sync OLM CRD access rules` for several operators)
   - with a Jira key from the user: `feat(<KEY>): ...`
2. **Rebase** on the latest upstream (`git fetch upstream && git rebase upstream/main`); guide the user through
   conflicts and re-run Step 7 if anything changed.
3. **Push?** Ask. On yes: `git push -u origin <branch-name>`.
4. **Create a PR?** Ask. On yes, follow @.claude/rules/github-mcp.md: check for a PR template, show the title, body,
   head and base, and create it only after the user approves that text.
   - owner `RedHatInsights`, repo `incluster-checks`, base `main`, head `<fork-owner>:<branch-name>` (fork owner
     from `git remote get-url origin`)
   - title: the commit title
   - body: operators covered with their KCS ids, the narrowed and left-out Diagnostic Steps per rule, testing done,
     the Step 8 summary, a note that the Confluence pages are still to be created before release, and the Jira
     link only if the user gave a ticket
5. **Jira comment**: only if the user gave a ticket. Offer a comment (rules added, files, PR link as
   `[PR #N](url)`) and post it only after the user approves the text
   (`mcp__plugin_atlassian_atlassian__addOrEditJiraIssueComment`, markdown).

## Checklist

- [ ] Step 0: clean tree, `main` rebased on `upstream/main`, branch `olm_crd_access_...` created and checked out
- [ ] Article fetched by the user, converted, `full text`
- [ ] Every Diagnostic Steps command mapped: run as written, narrowed (with reason) or left out (with reason)
- [ ] No unsafe command; no confirming step dropped or replaced
- [ ] Plan shown and approved before any code
- [ ] `supported_profiles = {"verify-olm-upgrade-status"}`
- [ ] Registered in `OlmOperatorsValidationDomain` and in `ALL_RULES` of the domain test
- [ ] Entry in `crd_access_operators.json` with ccx values and the KCS date
- [ ] Docstring lists the commands run and left out
- [ ] No KCS in `links`; no Confluence page created (that happens before release)
- [ ] Tests: prerequisites, passed, failed per confirming command, warnings, unexpected output
- [ ] pytest, coverage and pre-commit pass; `sync_report.py` shows `UP_TO_DATE` for every rule created or updated
- [ ] Step 8 summary written
- [ ] Commit, push and PR each done only after the user said yes; Jira comment only with a ticket and approval
