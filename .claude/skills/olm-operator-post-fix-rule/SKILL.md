---
name: olm-operator-post-fix-rule
description: Use when creating or re-syncing olm_operators CRD access rules from the ccx OLMv0 role aggregation data file - rules that run on the fixed operator version and look for the errors the troubleshooting KCS describes when access to the operator's CRDs changed. Works as a first run and as a rerun (new operators, changed or updated troubleshooting KCS).
---

# OLM operator CRD access rules (OLMv0 role aggregation family)

Each rule runs when an operator's **fixed** version is installed and looks for the errors or symptoms that its
**troubleshooting KCS** ("X fails after upgrading to the fixed version") describes.

**One troubleshooting KCS per operator.** If a ccx entry lists more than one, **do not create a rule** for that
operator: skip it and report it in the final summary (Step 6) so the articles can be reviewed. If a rule already
exists for an operator whose ccx entry now lists more than one, don't change it; report it the same way.

### Where the data comes from

- **ccx** is the `ccx/ccx-rules-ocp` GitLab repo. Its data file
  `ccx_rules_ocp/data/cve_2026_133354_olmv0_role_aggregation_privilege_escalation.json` lists the affected operators
  (fetched in Step 1). A **ccx entry** is one operator's record in that JSON.
- **KCS** is a Red Hat Knowledge Base article that a ccx entry points to in `troubleshooting_kcs` (fetched in
  Step 2). The separate `kcs` field is not used to create rules.

Also follow @.claude/skills/new-rule/SKILL.md and @.claude/rules/in-cluster-check.md.

### ccx is the source of truth

Every value that exists in the ccx entry (operator display name, package name, CVE, fixed/affected versions per
stream, `troubleshooting_kcs` id) is taken from ccx and treated as correct, even when the KCS says otherwise. The
KCS supplies only what ccx does not carry: the symptom, error text, CRDs and diagnostic commands.

When something in ccx looks wrong against the KCS (different fixed version, different channel or stream, a missing
stream, a KCS id that doesn't match the operator, ...), **do not change the rule to follow the KCS**. Use ccx, and
collect the mismatch for the **final summary** (Step 6) so the ccx team can be pinged.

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
   and each of them is **safe** to run (read-only, no heavy load on the cluster; see "Run the Diagnostic Steps
   commands as written" in Step 3). Equivalent logic, a different command or a narrowed version of the command does
   not count. If any confirming step can't be run as written, do not create the rule; report the operator and why in
   the final summary (Step 6).

Do not decide from the KCS title or the table above that an operator "is not a CRD access change". The table lists
the usual shapes, not a limit: take whatever symptom the Issue and Diagnostic Steps describe, and write a rule only
for what the article shows to be a failure on its own (an expected state is not one).

A "nothing to find" decision is **not recorded**; every rerun re-evaluates it from the KCS.

---

## Step 1: what changed (run first, every time)

Fetch the ccx data file and compare it with the existing rules. No token needed, run
from the repo root:

```bash
mkdir -p /tmp/ccx-master ~/.cache/incluster-checks/kcs
curl -sS -o /tmp/ccx-master/master.json \
  "https://gitlab.cee.redhat.com/api/v4/projects/ccx%2Fccx-rules-ocp/repository/files/ccx_rules_ocp%2Fdata%2Fcve_2026_133354_olmv0_role_aggregation_privilege_escalation.json/raw?ref=master"
python3 -I .claude/skills/olm-operator-post-fix-rule/sync_report.py \
  /tmp/ccx-master/master.json ~/.cache/incluster-checks/kcs \
  src/in_cluster_checks/rules/olm_operators/crd_access /tmp/ccx-master/troubleshooting_kcs_ids.txt
```

It writes the troubleshooting KCS ids for Step 2 and prints one line per operator package. ccx keys entries by CSV
display name, so one package can have several entries (e.g. a renamed operator); the report groups them by
`operator_package_name` and matches rules by their `operator_package_name`.

Run Step 2 (fetch all articles), then run the report **again**: `KCS_UPDATED` is only reliable with freshly fetched
articles. Then act on each line:

| Status | Meaning | Do |
|---|---|---|
| `NEW` | troubleshooting KCS, no rule yet | Steps 3-6: read the KCS, create the rule, or decide there is nothing to find |
| `KCS_CHANGED` | the rule's `kcs_sources` id differs from ccx (article replaced) | read the new article; rework logic, tests, and `kcs_sources` (new id and date) |
| `KCS_UPDATED` | cached "KCS last modified" is newer than the rule's `kcs_sources` date | diff the article against the rule: check every relevant section (symptoms, diagnostic steps, resolution, fixed versions), e.g. `error_patterns`, checks, fixed versions; update if needed, then bump the `kcs_sources` date in `crd_access_operators.json` even when nothing changed |
| `NOT_FETCHED` | the article is not in the cache | Step 2 |
| `UP_TO_DATE` | rule matches ccx and the article | nothing |
| `MULTI_KCS` | a ccx entry lists more than one troubleshooting KCS | skip: create or change no rule, report it in the final summary (Step 6) |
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

Troubleshooting articles are subscriber-only, so they need your offline token. The token is used **once, by a
person**. The rules never use it at runtime. Never give the token to Claude Code or write it to a file.

1. Generate an offline token at https://access.redhat.com/management/api ("Generate token").
2. Run this in **your own terminal**. The token is read hidden, never stored in a file or shell history, and
   unset afterwards:

   ```bash
   KCS_IDS=$(cat /tmp/ccx-master/troubleshooting_kcs_ids.txt)
   echo "Troubleshooting KCS ids: $KCS_IDS"

   read -rs -p "Red Hat offline token: " RH_OFFLINE && echo
   ACCESS_TOKEN=$(curl -s https://sso.redhat.com/auth/realms/redhat-external/protocol/openid-connect/token \
     -d grant_type=refresh_token -d client_id=rhsm-api -d refresh_token="$RH_OFFLINE" \
     | python3 -c 'import json,sys; print(json.load(sys.stdin).get("access_token",""))')
   unset RH_OFFLINE
   mkdir -p /tmp/kcs-troubleshooting
   for id in $KCS_IDS; do
     curl -s -o /tmp/kcs-troubleshooting/kcs_$id.json -w "$id HTTP %{http_code}\n" \
       -H "Authorization: Bearer $ACCESS_TOKEN" -H "Content-Type: application/json" \
       -X POST -d "{\"q\": \"id:$id\"}" "https://access.redhat.com/hydra/rest/search/v2/kcs"
   done
   unset ACCESS_TOKEN
   ```

   To fetch only some articles, set `KCS_IDS` by hand instead (e.g. `KCS_IDS="7151601"`).
3. Every id must print `HTTP 200` (access tokens expire after about 15 minutes; offline tokens after 30 days
   unused).
4. Convert to markdown in the cache. No token needed, so Claude Code can run it; in your own terminal `cd` to the
   repo root first:

   ```bash
   python3 -I .claude/skills/olm-operator-post-fix-rule/kcs_to_md.py ~/.cache/incluster-checks/kcs /tmp/kcs-troubleshooting/*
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

1. **The Diagnostic Steps commands**, in order, exactly as written (command, arguments, output format, any `| grep`
   stage), and for each one what output means "affected". The symptom is looked for where these commands show it:
   don't move it to another source (for example reading a CR status instead of the `oc logs` the KCS runs).
2. **A short, stable fragment** of the message to match (a regular expression), not the whole sentence.
   Placeholders such as `[istio-system]` or `<broker>-ss-1` become `.*`.
3. **The CRDs involved**: which operator CRs the symptom lives on (full `plural.group` names).
4. **Fixed version(s)** after which the symptom can appear: **taken only from the ccx entry's `affected_versions`**
   (every ccx entry has it; one `"<floor>: <upper>"` range per stream, and the upper bound is the first fixed
   version). ccx is the source of truth. Still compare them with the versions the KCS names (Issue/Environment,
   per channel when relevant); on any mismatch use the ccx value in the rule and record the mismatch for the
   final summary (Step 6). See "Version values and format" below.
5. **What the fix changed** (what access through the CRs is now refused or ignored), in one sentence. It goes into
   the failure message.

### Run the Diagnostic Steps commands as written

The rule runs **each command of the KCS Diagnostic Steps exactly as written**: the same command, arguments, output
format and `| grep` pattern, and decides "affected" from that output the way the KCS does. Don't replace a command
with equivalent logic, a different command or a different data source, and don't add or remove flags (no added
`--since`, `--limit-bytes`, label or field selectors, no `-o json` in place of `oc describe`). The only thing filled
in is a placeholder (`<namespace>`, `<pod>`, `<cr-name>`), with values read from the cluster.

**The rule must never harm the cluster.** Do not create the rule if any command that confirms the problem is:

| Not run as written because it is | Examples |
|---|---|
| **Unsafe (writes or side effects)** | create, patch, delete, scale, restart, `oc exec`/`oc rsh` into workloads, `--dry-run=server` (it still runs admission webhooks) |
| **Heavy** | `oc logs` with no `--since`/`--limit-bytes` bound, `--tail=-1`, audit-log scans, cluster-wide lists of big resource sets (`oc get <kind> -A` on pods, secrets, events, ...) with no narrowing |
| **Needs input the rule doesn't have** | a user or service account to impersonate (`oc auth can-i --as=<user>`), a tenant account, a file the KCS asks you to prepare |

In each case **don't create the rule and don't ship a weaker rule** that drops or replaces the step. Report it in the
final summary (Step 6): the operator, the KCS id, the command (short, no copied paragraphs) and why it can't be run
as written (which row above, and what makes it unsafe or heavy).

Commands that only read configuration the KCS tells you to look at (an operator environment variable, the console
plugin objects) are cheap: run them as written, and show the value in the finding when it explains it.

Steps that don't decide whether the problem is present (for example "check which version is installed", which the
prerequisite already does) need no separate check.

**Don't add checks the KCS doesn't suggest.** Every check in the rule must trace to a Diagnostic Step, or to the
Issue/Resolution text when Diagnostic Steps has no concrete message or object. Extra checks that seem useful (for
example comparing CR namespaces to an allow-list the KCS only asks you to read) are left out; mention them to the
user instead.

**Don't run a check on more objects than the KCS does.** If the article says a mechanism or leftover object exists
only for CRs with a certain configuration ("only when X is enabled"), read that configuration from each CR's spec
(a missing field means the operator's default) and skip the CRs that don't match. Otherwise the rule reports
objects the KCS says are unaffected.

If an error is raised only at admission time (HTTP 403 when creating a CR), the rejected object is never stored, so
a rule can't find it. If any Diagnostic Step confirms it by creating a CR or a server-side dry run, there is no rule
(unsafe, see the table above), even when the other Diagnostic Steps are read-only commands on existing objects: don't
ship a rule that runs only the read-only steps.

If no article gives a concrete message or object, there is no rule for this operator.

---

## Step 4: write the rule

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
version detection, CRD and CR listing, status-condition search, `build_result()`). Don't list them here: the file is
the source of truth. Before adding a helper to a rule, check the base; if two rules need the same logic, move it to
the base.

What a rule sets or overrides:

- Class attributes: `supported_profiles = {"verify-olm-upgrade-status"}` (required on every rule of this family),
  `operator_package_name`, `error_patterns`, `symptom_header`, `fix_summary` (plus its own CRDs, kinds, labels).
- `summarize_message(message)` to shorten the text shown per finding (the default returns the operator's message
  unchanged).
- `find_status_symptoms(resources)` when a status symptom needs extra filtering: it receives the full CR objects,
  so it can read the CR's spec (e.g. a KCS "only when X" configuration gate) before matching conditions.
- `run_rule()` when the symptom is not a CR status message (another status field, leftover objects) or the rule needs
  its own configuration gates; it must end with `build_result()` (FAILED for symptoms, WARNING for review-only
  items, PASSED otherwise).

**Keep the failure message short** (like the other domains: the failing items plus one line of context):

- Header (with the one fact the reader needs, e.g. the approved namespaces), one short line per finding, one
  sentence `fix_summary`, then the KCS link.
- **Never put the solution in the message** (no `resolution_hint`): remediation can change, so the KCS link is the
  single place for it.
- Override `summarize_message()` when the operator's message is long and the header already carries its facts.

Rules whose symptom is not a status message (drain pods, leftover objects, admission-denied objects) override
`run_rule()` and still end with `build_result()`. Register every new rule in `OlmOperatorsValidationDomain`.

### Naming and files

- One file per operator: `src/in_cluster_checks/rules/olm_operators/crd_access/olm_crd_access_<operator>_validations.py`.
- Class `<Operator>CrdAccessCheck`, `unique_name = "<operator>_olm_cve_crd_access_check"`, `title` like "Check
  Kiali operator for CR reconciliation failures after the fix".
- The class sets only `supported_profiles = {"verify-olm-upgrade-status"}` and `operator_package_name` (a plain
  string literal; `sync_report.py` reads it from the source) plus its rule-specific attributes (CRDs, kinds, labels,
  `error_patterns`, `symptom_header`, `fix_summary`) and logic.

### Rule docstring: the Diagnostic Steps it runs (required)

The class docstring has two parts:

1. What the rule checks and when it fails or warns (as in the existing rules).
2. A **`Diagnostic Steps of the KCS run by this rule:`** list with each command exactly as the rule runs it
   (placeholders kept as in the KCS) and what output makes the rule fail or warn.

```python
    Diagnostic Steps of the KCS run by this rule:
        - ``oc describe <kind> <cr-name> -n <namespace> | grep "<message>"``: any matching line fails the rule.
        - ``oc get <kind> -A -o json``: a CR whose ``.status.conditions`` message matches ``<pattern>`` fails the rule.
```

On a rerun (`KCS_CHANGED` / `KCS_UPDATED`), compare this list with the new article's Diagnostic Steps command by
command and update the rule to run the new commands as written. If a new or changed confirming command can't be run
as written (Step 3), the rule no longer qualifies: don't keep a partial rule; report it in Step 6 and ask the user
whether to remove it.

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
- **Version values and format.** Copy the ccx entry's `affected_versions` unchanged and keep the spelling ccx uses, because that matches the CSV version spelling. ccx is correct
  in every field. If the KCS names different versions, including a different spelling that would not match the
  CSV version string, still use ccx's and add the mismatch to the final summary (Step 6).
- `kcs_sources`: the KCS "last modified" timestamp the logic is based on. Bump it after re-checking an updated article
  (even if the logic didn't change); `sync_report.py` compares it with the cached KCS date.

---

## Step 5: tests

`tests/rules/olm_operators/crd_access/test_olm_crd_access_<operator>_validations.py`, using the builders in
`tests/rules/olm_operators/crd_access/crd_access_test_helpers.py` (Subscription/CSV outputs, CRs, `with_conditions`).

- `scenario_prerequisite_not_fulfilled`: not installed; still-affected version.
- `scenario_prerequisite_fulfilled`: fixed version installed (per channel when relevant).
- `scenario_passed`: fixed version, CRs with healthy conditions (or none).
- `scenario_failed`: a CR whose condition message matches the pattern; assert the failure message names the CR
  and the fix summary.
- For every "only when X" condition from the KCS, add a `scenario_passed` with a CR that has the symptom but doesn't
  meet the condition, to prove the rule doesn't run wider than the KCS. When the field has a default, add a scenario
  that omits it: `scenario_passed` if the default does not satisfy the condition, otherwise `scenario_failed` (the
  default qualifies, so the finding is expected). Also keep one scenario with the field set explicitly to the
  qualifying value.
- Use **short, paraphrased** messages in fixtures, never copied KCS paragraphs.
- Add the rule to `tests/domains/test_olm_operators_domain.py`.

Run `source .venv/bin/activate && pytest tests/rules/olm_operators tests/domains -v` and
`pre-commit run --all-files`. Finally re-run `sync_report.py`: the operator must now show `UP_TO_DATE`.

## Step 6: questions for the ccx team (once, after all rules are done)

After **all** operators of the run are finished, write one list of questions for the ccx team: only the questions,
no recap of the work. It must be detailed enough to paste into a message without further research. If there are no
mismatches, say "No ccx/KCS mismatches found." explicitly.

One question per mismatch, each with:

- **Operator**: display name and `operator_package_name`
- **ccx value**: the field and the exact value in ccx
- **KCS value**: article id, section, and the exact short value or fragment it gives (never whole paragraphs of
  subscriber-only text)
- **Question**: what exactly disagrees and which side is right

Also ask about streams the KCS clearly requires that have no `affected_versions` range in ccx, and ccx entries whose
`troubleshooting_kcs` article doesn't describe that operator. Version spelling differences are asked too: if a
version written differently would not match the CSV version string, the rule would never find the operator.

Also list every operator whose ccx entry has **more than one** `troubleshooting_kcs` and was therefore skipped: operator
and the ids, so the articles can be reviewed.

Separately from the ccx questions, list every operator for which no rule was created (or an existing rule no longer
qualifies) because a Diagnostic Steps command can't be run as written (Step 3): operator, KCS id, the command (short,
no copied paragraphs), the reason (unsafe, heavy or needs input) and what exactly makes it so (for example "`oc logs`
with no `--since` bound on the operator pod", "creates a test CR").
