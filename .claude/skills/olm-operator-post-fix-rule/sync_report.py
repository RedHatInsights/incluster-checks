"""Compare the ccx data file with the existing CRD access rules and say what to do for each operator.

Usage (from the repo root): python3 -I .claude/skills/olm-operator-post-fix-rule/sync_report.py \
    <master.json> <kcs-cache-dir> <rules-dir> <ids-out-file> [<extra_operators.json>]

- Writes the troubleshooting KCS ids to <ids-out-file> (input for the KCS fetch).
- Prints one line per operator package: NEW, KCS_CHANGED, KCS_UPDATED, NOT_FETCHED, UP_TO_DATE or NOT_IN_CCX.

Only ``troubleshooting_kcs`` counts. The legacy ``kcs`` field is ignored, as the ccx rule itself ignores it; an
entry whose package has a ``kcs`` value but no ``troubleshooting_kcs`` in any entry is reported as LEGACY_KCS.
ccx keys entries by CSV display name, so one package can have several entries (e.g. renamed operators); they are
grouped by ``operator_package_name``.

The optional extras file (``extra_operators.json``, same entry shape as ccx) lists operators that ccx does not have.
Its entries are merged in; ccx wins. An extras package that ccx now lists is reported as EXTRA_NOW_IN_CCX (delete it
from the extras file) and the ccx entry is used.

A rule's ``kcs_sources`` is read from ``<rules-dir>/crd_access_operators.json``.
"""

import ast
import json
import re
import sys
from pathlib import Path

KCS_URL = re.compile(r"^https://access\.redhat\.com/kb/(\d+)/?$")
LAST_MODIFIED = re.compile(r"^- KCS last modified: (\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}:\d{2}Z)?\s*$", re.M)
OPERATORS_DATA_FILE = "crd_access_operators.json"


def kcs_ids(value):
    values = value if isinstance(value, list) else [value]
    return {m.group(1) for v in values if isinstance(v, str) and (m := KCS_URL.match(v.strip()))}


def ccx_packages(master):
    """Return {package: {"troubleshooting": set(ids), "legacy": set(ids), "names": [display names]}}."""
    packages = {}
    for name, entry in master.items():
        package = packages.setdefault(
            entry.get("operator_package_name", name), {"troubleshooting": set(), "legacy": set(), "names": []}
        )
        package["names"].append(name)
        package["troubleshooting"] |= kcs_ids(entry.get("troubleshooting_kcs"))
        package["legacy"] |= kcs_ids(entry.get("kcs"))
    return packages


def merge_extras(master, extras):
    """Return (merged entries, extras packages that ccx already lists). ccx wins; extras only fill in the gaps."""
    ccx_names = {entry.get("operator_package_name", name) for name, entry in master.items()}
    merged = dict(master)
    now_in_ccx = []
    for name, entry in extras.items():
        package = entry.get("operator_package_name", name)
        if package in ccx_names:
            now_in_ccx.append(package)
        else:
            merged[name if name not in merged else f"{name} ({package})"] = entry
    return merged, sorted(now_in_ccx)


def rule_classes(rules_dir):
    """Return {package: class name} from the ``operator_package_name`` literal in each rule class."""
    classes = {}
    for path in sorted(Path(rules_dir).glob("olm_crd_access_*_validations.py")):
        for node in ast.parse(path.read_text()).body:
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and stmt.targets[0].id == "operator_package_name"
                ):
                    classes[ast.literal_eval(stmt.value)] = node.name
    return classes


def existing_rules(rules_dir):
    """Return {package: (class name, kcs_sources)} from the operators data file and the rule files."""
    data = json.loads((Path(rules_dir) / OPERATORS_DATA_FILE).read_text())
    classes = rule_classes(rules_dir)
    return {
        package: (classes.get(package, f"<no rule class for {package}>"), entry["kcs_sources"])
        for package, entry in data.items()
    }


def cached_dates(cache_dir, ids):
    """Return {kcs id: last-modified day (YYYY-MM-DD)} for the ids found in the markdown cache.

    The JSON source writes a full timestamp and the HTML source only a date, so only the day is compared.
    """
    dates = {}
    for kcs_id in ids:
        path = Path(cache_dir) / f"{kcs_id}.md"
        if path.is_file() and (match := LAST_MODIFIED.search(path.read_text())):
            dates[kcs_id] = match.group(1)
    return dates


def classify(package, info, rule, dates):
    ids = info["troubleshooting"]
    if rule is None:
        missing = sorted(ids - dates.keys())
        if missing:
            return "NOT_FETCHED", f"fetch {' '.join(missing)}, then read it and create the rule (or decide out of scope)"
        return "NEW", f"KCS {' '.join(sorted(ids))}: read it and create the rule, or decide it is out of scope"

    class_name, kcs_sources = rule
    if set(kcs_sources) != ids:
        return (
            "KCS_CHANGED",
            f"{class_name} uses {' '.join(sorted(kcs_sources))}, ccx has {' '.join(sorted(ids))}: "
            "read the new article and rework the rule",
        )
    missing = sorted(ids - dates.keys())
    if missing:
        return "NOT_FETCHED", f"{class_name}: fetch {' '.join(missing)} to check for updates"
    newer = [f"{i} {dates[i]} > {kcs_sources[i]}" for i in sorted(ids) if dates[i] > kcs_sources[i][:10]]
    if newer:
        return "KCS_UPDATED", f"{class_name}: {', '.join(newer)}; diff the article against the rule logic"
    return "UP_TO_DATE", class_name


def main(master_path, cache_dir, rules_dir, ids_out, extras_path=None):
    master = json.loads(Path(master_path).read_text())
    now_in_ccx = []
    if extras_path:
        master, now_in_ccx = merge_extras(master, json.loads(Path(extras_path).read_text()))
    packages = ccx_packages(master)
    rules = existing_rules(rules_dir)
    all_ids = sorted({i for info in packages.values() for i in info["troubleshooting"]})
    Path(ids_out).write_text(" ".join(all_ids) + "\n")
    dates = cached_dates(cache_dir, all_ids)

    lines = []
    for package, info in sorted(packages.items()):
        if info["troubleshooting"]:
            lines.append((*classify(package, info, rules.get(package), dates), package))
        elif info["legacy"]:
            lines.append(
                (
                    "LEGACY_KCS",
                    f"only the old kcs field ({' '.join(sorted(info['legacy']))}); ccx ignores it, check the entry",
                    package,
                )
            )
    for package, (class_name, _) in sorted(rules.items()):
        if not packages.get(package, {}).get("troubleshooting"):
            lines.append(
                (
                    "NOT_IN_CCX",
                    f"{class_name}: package or its troubleshooting KCS is gone from ccx and the extras file; investigate",
                    package,
                )
            )
    for package in now_in_ccx:
        lines.append(("EXTRA_NOW_IN_CCX", "ccx lists it now (ccx entry used); delete it from the extras file", package))

    for status, detail, package in sorted(lines):
        print(f"{status:<12} {package:<40} {detail}")
    print(f"\n{len(all_ids)} troubleshooting KCS ids -> {ids_out}")


if __name__ == "__main__":
    if len(sys.argv) not in (5, 6):
        sys.exit(__doc__)
    main(*sys.argv[1:])
