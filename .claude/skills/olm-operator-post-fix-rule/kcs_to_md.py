"""Convert fetched KCS articles (Hydra search JSON or public HTML page) to markdown files."""
import datetime
import html
import json
import re
import sys
from pathlib import Path

SECTIONS = [("issue", "Issue"), ("solution_environment", "Environment"), ("solution_resolution", "Resolution"),
            ("solution_rootcause", "Root Cause"), ("solution_diagnosticsteps", "Diagnostic Steps")]


def text(value):
    return "\n\n".join(value) if isinstance(value, list) else (value or "")


def from_json(path):
    docs = json.loads(path.read_text()).get("response", {}).get("docs", [])
    if not docs:
        raise ValueError("search returned no article (wrong id, unpublished, or expired token)")
    doc = docs[0]
    body = [f"## {title}\n\n{text(doc.get(key)) or '_not returned_'}" for key, title in SECTIONS]
    redacted = [title for key, title in SECTIONS if text(doc.get(key)).strip() == "subscriber_only"]
    absent = [title for key, title in SECTIONS if not text(doc.get(key)).strip()]
    source = "KCS search API, " + (f"INCOMPLETE ({', '.join(redacted)} redacted)" if redacted else "full text")
    if absent:
        source += f" (article has no {', '.join(absent)} section)"
    return doc["id"], doc.get("title", ""), doc.get("lastModifiedDate", "unknown"), source, body


def from_html(path):
    raw = path.read_text(encoding="utf-8", errors="ignore")
    id_match = re.search(r"(\d{7})", path.name)
    title_match = re.search(r"<title>(.*?)(?:\s*-\s*Red Hat Customer Portal)?</title>", raw, re.S)
    if not id_match or not title_match:
        raise ValueError("not a KCS page (no 7-digit id in the file name or no <title> in the HTML)")
    kcs_id = id_match.group(1)
    title = html.unescape(title_match.group(1)).strip()
    updated = re.search(r"Updated on\s*(?:<[^>]+>\s*)*([A-Z][a-z]+ \d{1,2}, \d{4})", raw)
    modified = datetime.datetime.strptime(updated.group(1), "%B %d, %Y").date().isoformat() if updated else "unknown"
    raw = re.sub(r"(?s)<(script|style|nav|header|footer).*?</\1>", "", raw)
    lines = [ln.strip() for ln in html.unescape(re.sub(r"<[^>]+>", "\n", raw)).split("\n") if ln.strip()]
    content = "\n".join(lines)
    env = content.find("\nEnvironment\n")
    issue = content.rfind("\nIssue\n", 0, env) if env >= 0 else -1
    start, end = (issue if issue >= 0 else env), content.find("This solution is part of")
    content = content[start:end if end > 0 else None].strip() if start >= 0 else content
    for _, heading in SECTIONS:
        content = re.sub(rf"^{heading}$", f"\n## {heading}\n", content, flags=re.M)
    gated = env < 0 or "subscriber" in content.lower() and "## Resolution" not in content
    source = "public KCS page, " + ("INCOMPLETE (subscriber-only or unrecognized page, no article sections)" if gated else "full text")
    return kcs_id, title, modified, source, [content]


out_dir = Path(sys.argv[1])
failed = []
for name in sys.argv[2:]:
    path = Path(name)
    try:
        kcs_id, title, modified, source, body = from_json(path) if path.suffix == ".json" else from_html(path)
    except (ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR {path.name}: {exc}")
        failed.append(path.name)
        continue
    header = (f"# KCS {kcs_id}: {title}\n\n- URL: https://access.redhat.com/kb/{kcs_id}\n"
              f"- KCS last modified: {modified}\n- Fetched: {datetime.date.today().isoformat()}\n- Source: {source}\n")
    (out_dir / f"{kcs_id}.md").write_text(header + "\n" + "\n\n".join(body) + "\n")
    if "INCOMPLETE" in source:
        failed.append(kcs_id)
    print(f"{kcs_id}  last-modified={modified}  {source}  {title[:60]}")
if failed:
    print(f"\n{len(failed)} not complete: {' '.join(failed)}")
    sys.exit(1)
