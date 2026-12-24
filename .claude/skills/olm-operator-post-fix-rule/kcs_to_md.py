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
    kcs_id = re.search(r"(\d{7})", path.name).group(1)
    title = html.unescape(re.search(r"<title>(.*?)(?:\s*-\s*Red Hat Customer Portal)?</title>", raw, re.S).group(1)).strip()
    updated = re.search(r"Updated on\s*(?:<[^>]+>\s*)*([A-Z][a-z]+ \d{1,2}, \d{4})", raw)
    modified = datetime.datetime.strptime(updated.group(1), "%B %d, %Y").date().isoformat() if updated else "unknown"
    raw = re.sub(r"(?s)<(script|style|nav|header|footer).*?</\1>", "", raw)
    lines = [ln.strip() for ln in html.unescape(re.sub(r"<[^>]+>", "\n", raw)).split("\n") if ln.strip()]
    content = "\n".join(lines)
    start, end = content.find("\nEnvironment\n"), content.find("This solution is part of")
    content = content[start:end if end > 0 else None].strip() if start >= 0 else content
    for _, heading in SECTIONS:
        content = re.sub(rf"^{heading}$", f"\n## {heading}\n", content, flags=re.M)
    return kcs_id, title, modified, "public KCS page (full text)", [content]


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
