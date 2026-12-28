---
name: olm-operator-post-fix-rule
description: Use when creating or re-syncing olm_operators CRD access rules from the ccx OLMv0 role aggregation data file - rules that run on the fixed operator version and look for the errors the troubleshooting KCS describes when access to the operator's CRDs changed. Works as a first run and as a rerun (new operators, changed or updated troubleshooting KCS).
---

# OLM operator CRD access rules (OLMv0 role aggregation family)

Each rule runs when an operator's **fixed** version is installed and looks for the error or symptom that its
**troubleshooting KCS** ("X fails after upgrading to the fixed version") describes.

Also follow @.claude/skills/new-rule/SKILL.md and @.claude/rules/in-cluster-check.md.

### What "CRD access" means here

The CVE: OLMv0 aggregated each operator's CRD permissions into the built-in `admin`/`edit` roles, so any namespace
admin could create the operator's CRs and make the operator act with its own, wider privileges. Every fix restricts
what can be done **through the operator's CRs**, in one of three ways:

| What the fix restricts | Error or symptom to look for | Examples |
|---|---|---|
| **Who** may create or change the CR | admission denial (HTTP 403) naming the webhook or ValidatingAdmissionPolicy | COO, KMM, ACM, Tempo, ESO, MTV, Connectivity Link, Policy Controller |
| **Which namespaces'** CRs the operator still processes | CR status message/condition, Events, or CRs silently ignored | Kiali, Streams Console, Compliance, Exploit IQ, OpenTelemetry, Global Hub |
| **Which CR fields** the operator still honors | CR status or operator log error, leftover objects | AAP `backup_pvc_namespace`, AMQ scaledown/drain, Automation Orchestrator `spec.ingress.host` |

### When an operator gets a rule

All three must hold:

1. Its ccx entry has a **`troubleshooting_kcs`**. Only that field counts. The old `kcs` field is ignored (the ccx
   rule ignores it too); `sync_report.py` shows a package that has only `kcs` as `LEGACY_KCS` for a human to check.
2. The KCS describes a **CRD access** change (table above). Example out of scope: Agent Sandbox 7151687 (a
   component was removed, no CR error).
3. The KCS gives a **concrete error or object** a rule can find (Step 3). Never invent a pattern.

Decisions "out of scope" or "nothing to find" are **not recorded**; every rerun re-evaluates them from the KCS.

---

## Step 1: what changed (run first, every time)

Fetch the ccx data file and compare it, merged with `extra_operators.json` (operators ccx lacks), with the existing rules. No token needed, run
from the repo root:

```bash
mkdir -p /tmp/ccx-master ~/.cache/incluster-checks/kcs
curl -sS -o /tmp/ccx-master/master.json \
  "https://gitlab.cee.redhat.com/api/v4/projects/ccx%2Fccx-rules-ocp/repository/files/ccx_rules_ocp%2Fdata%2Fcve_2026_133354_olmv0_role_aggregation_privilege_escalation.json/raw?ref=master"
python3 -I .claude/skills/olm-operator-post-fix-rule/sync_report.py \
  /tmp/ccx-master/master.json ~/.cache/incluster-checks/kcs \
  src/in_cluster_checks/rules/olm_operators/crd_access /tmp/ccx-master/troubleshooting_kcs_ids.txt \
  .claude/skills/olm-operator-post-fix-rule/extra_operators.json
```

`extra_operators.json` (next to `sync_report.py`) has the same entry shape as ccx (keyed by display name, with
`operator_package_name`, `troubleshooting_kcs`, ...). Only `troubleshooting_kcs` URLs count; entries with a `TODO`
there are ignored until a real URL is filled in. ccx wins: a package that ccx now lists is reported as
`EXTRA_NOW_IN_CCX`, delete it from the extras file then.

It writes the troubleshooting KCS ids for Step 2 and prints one line per operator package. ccx keys entries by CSV
display name, so one package can have several entries (e.g. a renamed operator); the report groups them by
`operator_package_name` and matches rules by their `operator_package_name`.

Run Step 2 (fetch all articles), then run the report **again**: `KCS_UPDATED` is only reliable with freshly fetched
articles. Then act on each line:

| Status | Meaning | Do |
|---|---|---|
| `NEW` | troubleshooting KCS, no rule yet | Steps 3-6: read the KCS, create the rule, or decide it is out of scope |
| `KCS_CHANGED` | the rule's `kcs_sources` ids differ from ccx (article replaced) | read the new article; rework logic, tests, and `kcs_sources` (new id and date) |
| `KCS_UPDATED` | cached "KCS last modified" is newer than the rule's `kcs_sources` date | diff the article against the rule (`error_patterns`, checks, fixed versions); update if needed, then bump the `kcs_sources` date in `crd_access_operators.json` even when nothing changed |
| `NOT_FETCHED` | the article is not in the cache | Step 2 |
| `UP_TO_DATE` | rule matches ccx and the article | nothing |
| `EXTRA_NOW_IN_CCX` | an `extra_operators.json` package is now in ccx | delete it from the extras file |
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

**Check every article is complete.** With an entitled account the search API returns all sections (Issue,
Environment, Resolution, Root Cause, Diagnostic Steps). Without entitlement, every section except Issue comes back
as the literal text `subscriber_only`. The converter prints `full text` or `INCOMPLETE (<section> redacted)` per
article, ends with the ids that are not complete (exit code 1), and prints `ERROR` for a file with no article in it
(wrong id, unpublished article, or expired token). Re-fetch incomplete ones with an entitled token, or paste the
Diagnostic Steps from a logged-in browser into the cached `.md` file.

Some articles simply don't have every section: the converter adds `(article has no <section> section)`. That is not
a fetch problem. If the missing section is Diagnostic Steps (e.g. 7151620), take the checks from Issue and
Resolution instead.

To check the cache at any time:

```bash
grep -lE '^subscriber_only$|INCOMPLETE' ~/.cache/incluster-checks/kcs/*.md
```

Other endpoints don't work: `api.access.redhat.com/rs/solutions/<id>` returns HTTP 410 (decommissioned), and the
`access.redhat.com/solutions/<id>` page ignores the bearer token and shows "Subscriber Exclusive Content".

---

## Step 3: extract the symptoms (Diagnostic Steps first)

Read `~/.cache/incluster-checks/kcs/<troubleshooting-id>.md`. **Diagnostic Steps** is the main source: it gives the
commands support uses to confirm the problem, which is what the rule automates. Use **Issue** for the exact error
text and the list of symptoms. Write down:

1. **Where the symptom shows up**, cheapest and most reliable first:
   - CR `.status.conditions[]` (`type`, `reason`, `message`), e.g. Kiali "The operator is forbidden from
     processing a Kiali CR in namespace ...", AMQ `Deployed=False` with reason `ResourceError`.
   - Kubernetes Events (`oc get events -A -o json`), if the article quotes event messages.
   - Operator pod logs (`oc logs`), only when the article quotes a log line and nothing in status carries it.
     Always pass `--since=86400s` (last 24 hours) and `--limit-bytes=10485760` (10 MiB) to `oc logs`, never
     `--tail=-1`; logs are the most expensive and the least stable source.
   - Leftover or unexpected objects the article lists (e.g. stuck `drain-pod` pods).
2. **A short, stable fragment** of the message to match (a regular expression), not the whole sentence.
   Placeholders such as `[istio-system]` or `<broker>-ss-1` become `.*`.
3. **The CRDs involved**: which operator CRs the symptom lives on (full `plural.group` names).
4. **Fixed version(s)** after which the symptom can appear: from the KCS (Issue/Environment usually names them, per
   channel when relevant), cross-checked with `affected_versions` in the ccx entry. The KCS decides the values and ccx
   decides the format; see "Version values and format" below.
5. **What the fix changed** (what access through the CRs is now refused or ignored), in one sentence. It goes into
   the failure message.

### Cover every Diagnostic Step command, unless there is a reason not to

List each command of the KCS **Diagnostic Steps** and automate it. Skip a command only for one of these reasons, and
write the reason down (it goes into the rule docstring, see Step 4):

| Reason to skip | Examples |
|---|---|
| **Heavy**: full log or audit-log scans, or listing big resource sets cluster-wide with no way to narrow them | audit logs, `oc logs` of a busy component over its whole history |
| **Needs input we don't have, or changes the cluster**: a user to impersonate, a tenant account, server-side dry-run requests | `oc auth can-i --list --as=<user>`, dry-run admission tests |
| **A log whose message is already read directly**: the same text is in CR status, Events or an object the rule reads, so the log adds cost and rotation but no new finding | `oc logs deployment/<operator> \| grep "<message>"` when the CR status carries `<message>` |
| **Same data in another form** | `oc describe <cr>` when the rule reads `.status` from `-o json` |

An `oc logs` step **is** automated when the log is the only place the symptom shows up (always with `--since=86400s` and
`--limit-bytes=10485760`). Commands that only read configuration the KCS tells you to look at (an operator environment variable, the
console plugin objects) are cheap: automate them, and show the value in the finding when it explains it.

**Don't add checks the KCS doesn't suggest.** Every check in the rule must trace to a Diagnostic Step, or to the
Issue/Resolution text when Diagnostic Steps has no concrete message or object. Extra checks that seem useful (for
example comparing CR namespaces to an allow-list the KCS only asks you to read) are left out; mention them to the
user instead.

If an error is raised only at admission time (HTTP 403 when creating a CR), the rejected object is never stored, so
a rule can't find it. Check what the Diagnostic Steps check on existing objects instead: for example CRs outside the
namespace the fixed operator accepts, or stored objects that the new admission policy would deny on their next
update.

If neither Diagnostic Steps nor Issue gives a concrete message or object, there is no rule for this operator.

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

The CRD access rules, their base and their tests are **self-contained**. The old pre-fix exposure rules are only kept
in `backup/olm_pre_fix/` (outside `src/` and `tests/`); never import from them or copy code back. Allowed imports:
`core/` (`OrchestratorRule`, `RuleResult`, `PrerequisiteResult`, `UnExpectedSystemOutput`), `utils/`
(`version_utils`, `parsing_utils`, `enums`) and the `crd_access` base. Each rule defines its own operator identity,
CRDs and fixed versions.

Shared logic goes **once** into `src/in_cluster_checks/rules/olm_operators/crd_access/olm_crd_access_base.py`
(`OlmCrdAccessRule(OrchestratorRule)`), never per rule. It already provides:

- Operator metadata loaded from `crd_access_operators.json` (see "Operator metadata" below) into
  `operator_display_name`, `operator_cve`, `not_applicable_ranges`, `kcs_sources`;
  `get_not_applicable_ranges(subscription)` picks the channel's ranges; `get_links()` builds the KCS +
  RHSB-2026-022 links.
- `get_installs()`, `get_fixed_installs()`, `is_prerequisite_fulfilled()`.
- Cluster helpers: `get_owned_crds()`, `get_existing_crds()`, `list_custom_resources()`, `read_operator_deployment()`, `get_container_env()`,
  `describe_resource()`.
- Status search: `symptom_crds`, `error_patterns`, `symptom_header`, `matches_condition()`,
  `find_status_symptoms()`; the default `run_rule()` reports matching CR conditions.
- `build_result(exposure_sections, review_sections)`: FAILED for symptoms, WARNING for review-only items, PASSED
  otherwise; appends `fix_summary` and a `Resolution and details: <KCS link>` line.
- `summarize_message(message)`: text shown per finding; the default returns the operator's message unchanged.

**Keep the failure message short** (like the other domains: the failing items plus one line of context):

- Header (with the one fact the reader needs, e.g. the approved namespaces), one short line per finding, one
  sentence `fix_summary`, then the KCS link.
- **Never put the solution in the message** (no `resolution_hint`): remediation can change, so the KCS link (and
  the Confluence page) is the single place for it.
- Override `summarize_message()` when the operator's message is long and the header already carries its facts.

Rules whose symptom is not a status message (drain pods, leftover objects, admission-denied objects) override
`run_rule()` and still end with `build_result()`. Register every new rule in `OlmOperatorsValidationDomain`.

### Naming and files

- One file per operator: `src/in_cluster_checks/rules/olm_operators/crd_access/olm_crd_access_<operator>_validations.py`.
- Class `<Operator>CrdAccessCheck`, `unique_name = "<operator>_olm_cve_crd_access_check"`, `title` like "Check
  Kiali operator for CR reconciliation failures after the fix".
- Don't use "post-fix" or "regression" in class names, file names, `unique_name` or titles.
- The class sets only `operator_package_name` (a plain string literal; `sync_report.py` reads it from the source)
  plus its rule-specific attributes (CRDs, kinds, labels, `error_patterns`, `symptom_header`, `fix_summary`) and logic.

### Rule docstring: what is checked and what is not (required)

The class docstring has two parts:

1. What the rule checks and when it fails or warns (as in the existing rules).
2. A **`Diagnostic Steps of the KCS that are not automated:`** list with one entry per skipped step from Step 3: the
   command or check, then why it is not done (heavy, needs input or writes, same message read directly, same data in
   another form). Leave the list out only when every Diagnostic Step is automated.

```python
    Diagnostic Steps of the KCS that are not automated:
        - ``oc logs deployment/<operator> | grep "<message>"``: the operator log carries the same message as the CR
          status, which the rule reads directly; logs rotate and cost more to read.
        - ``oc describe <cr>``: prints the same ``.status.conditions`` that the rule reads from ``-o json``.
```

On a rerun (`KCS_CHANGED` / `KCS_UPDATED`), re-check this list against the new article: a step that was skipped may
now be the only source of the symptom, and a new step may need automating.

### Operator metadata: `crd_access_operators.json` (required)

The operator metadata lives in one file, `src/in_cluster_checks/rules/olm_operators/crd_access/crd_access_operators.json`,
keyed by `operator_package_name`. The base loads the entry when the rule class is defined (a missing entry fails at
import), and `tests/domains/test_olm_operators_domain.py` checks that the file and the registered rules match one to
one. Add an entry for every new rule; on `KCS_CHANGED`/`KCS_UPDATED` edit only this file for the dates:

```json
"<operator_package_name>": {
  "display_name": "<operator display name for messages>",
  "cve": "<operator CVE>",
  "not_applicable_ranges": {
    "default": [["<stream floor>", "<first fixed version>"]],
    "<channel substring>": [["<stream floor>", "<first fixed version>"]]
  },
  "kcs_sources": {"<troubleshooting-id>": "<KCS last modified timestamp from the cache file>"}
}
```

- `not_applicable_ranges.default` applies unless another key is a substring of the Subscription channel (e.g. AAP's
  `"cluster-scoped"` builds). Only add channel keys when the KCS lists different builds per channel.
- **Version values and format.** Take the fixed versions from the troubleshooting KCS. Write them in the format ccx
  uses in `affected_versions`, because that matches the CSV version spelling (the KCS may write `7.14.2.OPR.2`, ccx and
  the CSV use `7.14.2-opr-2`). If ccx's value differs from the KCS, keep the KCS value in the ccx format and tell the
  ccx rule owners.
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
- Use **short, paraphrased** messages in fixtures, never copied KCS paragraphs.
- Add the rule to `tests/domains/test_olm_operators_domain.py`.

Run `source .venv/bin/activate && pytest tests/rules/olm_operators tests/domains -v` and
`pre-commit run --all-files`. Finally re-run `sync_report.py`: the operator must now show `UP_TO_DATE`.

## Step 6: Confluence

One page per rule per @.claude/rules/confluence-guidelines.md. Description states that the rule runs only on the
fixed version and searches for the error caused by the CRD access change. Diagnostics shows the `oc get ... -o
jsonpath` command that displays the status message. Resources links the troubleshooting KCS and RHSB-2026-022.
Don't copy subscriber-only text into Confluence.
