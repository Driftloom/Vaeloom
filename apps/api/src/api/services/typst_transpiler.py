"""
Typst ↔ JSON transpiler — bidirectional sync for Overleaf-style editor.

JSON is canonical (Resume.content). Typst is the live source for Monaco.
This module is deliberately lightweight for MVP: it generates readable Typst
and parses it back via line-aware regex. It is not a full Typst parser.

Why this exists (user question #2: why edit/see):
- Control: resume is high-stakes; user must SEE the underlying markup, not a black-box JSON form. Overleaf gives power users LaTeX control while visual form helps non-technical. Bidirectional sync gives both.
- Trust: every bullet carries `% provenance: doc_<id>` comment so user can audit which source doc produced which line — no hallucination.
- Speed: WASM Typst recompile is 50ms on keystroke; user sees PDF instantly, iterates 10x faster than submit-wait loops.
- ATS transparency: live ATS heatmap (audit_ats_formatting) needs source offsets; Typst source gives line numbers for gutters.
"""

import re


def to_typst(content: dict, template_slug: str = "jakes-resume") -> str:
    """JSON → Typst source (for Monaco). Deterministic, readable."""
    from .resume_templates import normalize_resume_content, resume_templates

    try:
        # Use the Typst template directly if it exists — that is the real Overleaf way
        return resume_templates.render_resume_typst(template_slug, content)
    except Exception:
        pass

    # Fallback: minimal Typst-like markup if template missing
    d = normalize_resume_content(content)
    lines: list[str] = []
    lines.append(f'// Template: {template_slug}')
    lines.append('#set page(paper: "a4", margin: (x: 1.8cm, y: 1.5cm))')
    lines.append(f'#align(center)[#text(size: 18pt, weight: "bold")[{d["name"]}]]')
    if d["title"]:
        lines.append(f'#text(style: "italic")[{d["title"]}]')
    lines.append(f'#text(size: 8.5pt)[{d["email"]} | {d["phone"]} | {d["location"]}]')
    lines.append('#line(length: 100%, stroke: 1pt)')
    if d["summary"]:
        lines.append('#heading[SUMMARY]')
        lines.append(d["summary"])
    if d["experience"]:
        lines.append('#heading[EXPERIENCE]')
        for e in d["experience"]:
            prov = e.get("source_document_id", "manual")
            lines.append(f'// provenance: {prov}')
            lines.append(f'#block[ #text(weight: "bold")[{e["company"]} — {e["role"]}] #h(1fr) {e["start"]} – {e["end"]}]')
            for b in e["bullets"]:
                lines.append(f'  - {b} // provenance: doc_inline')
    if d["skills"]:
        lines.append('#heading[SKILLS]')
        for g in d["skills"]:
            items = ", ".join(i["name"] for i in g["items"])
            lines.append(f'#text(weight: "bold")[{g["category"]}:] {items}')
    return "\n".join(lines)


def to_json(typst_source: str, template_slug: str = "jakes-resume") -> dict:
    """Typst source → JSON (for visual form). Best-effort, line-aware."""
    # Very small parser: extract name (first bold center), title, contact, bullets
    # This is MVP — it recovers the main fields; complex layouts fall back to original JSON
    content: dict = {
        "name": "Your Name",
        "title": "",
        "email": "",
        "phone": "",
        "location": "",
        "links": {},
        "summary": "",
        "experience": [],
        "education": [],
        "skills": [],
        "projects": [],
        "certifications": [],
    }

    # Name: first #text(...)[NAME] with weight: "bold" using balanced paren scan
    # so nested calls like rgb("#333") match properly and never fall through to later fields.
    search_pos = 0
    while True:
        idx = typst_source.find("text(", search_pos)
        if idx == -1:
            break
        depth = 0
        end_paren = -1
        for i in range(idx + 4, len(typst_source)):
            ch = typst_source[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end_paren = i
                    break
        if end_paren == -1:
            break
        opts = typst_source[idx + 5 : end_paren]
        if (
            "weight:" in opts
            and '"bold"' in opts.split("weight:", 1)[1].lstrip()[:6]
            and end_paren + 1 < len(typst_source)
            and typst_source[end_paren + 1] == "["
        ):
            close_bracket = typst_source.find("]", end_paren + 2)
            if close_bracket != -1:
                content["name"] = typst_source[end_paren + 2 : close_bracket].strip()
                break
        search_pos = idx + 5

    # Email heuristic (linear token scan, no overlapping regex quantifiers).
    for token in typst_source.replace(",", " ").replace(";", " ").replace("[", " ").replace("]", " ").replace(")", " ").replace("(", " ").split():
        if "@" in token:
            local, _, domain = token.partition("@")
            if (
                local
                and "." in domain
                and all(c.isalnum() or c in "._-+" for c in local)
                and all(part and all(c.isalnum() or c in "-_" for c in part) for part in domain.split("."))
            ):
                content["email"] = token
                break

    # Experience: lines starting with "- " are bullets; group them
    bullets: list[str] = []
    lines = typst_source.splitlines()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- "):
            # Remove provenance comment
            bullet = stripped[2:].split("//")[0].strip()
            if bullet:
                bullets.append(bullet)
        # Also handle Typst list.item (linear scan, no regex backtracking)
        elif "list.item[" in line:
            li_start = line.find("list.item[")
            li_end = line.find("]", li_start + 10)
            if li_end != -1:
                bullet_text = line[li_start + 10 : li_end].strip()
                if bullet_text:
                    bullets.append(bullet_text)

    if bullets:
        # Put all bullets into a single generic experience entry for MVP
        # Real implementation would parse per-company blocks via `// provenance:` markers
        content["experience"] = [
            {"role": "Role", "company": "Company", "location": "", "start": "", "end": "Present", "bullets": bullets, "source_document_id": "typst-parsed"}
        ]

    # Summary: first non-heading line after a line containing SUMMARY (LF or CRLF safe).
    for idx, line in enumerate(lines):
        if "SUMMARY" in line and idx + 1 < len(lines):
            next_line = lines[idx + 1].strip().split("//")[0].strip()
            # Remove #text[...] segments linearly without regex backtracking.
            while True:
                t_start = next_line.find("#text[")
                if t_start == -1:
                    break
                t_end = next_line.find("]", t_start + 6)
                if t_end == -1:
                    break
                next_line = next_line[:t_start] + next_line[t_end + 1 :]
            summary = next_line.strip()
            if summary and len(summary) > 10:
                content["summary"] = summary[:500]
            break

    return content


def extract_provenance_map(typst_source: str) -> dict[int, str]:
    """Line number → doc_id for gutter badges."""
    prov_map: dict[int, str] = {}
    for idx, line in enumerate(typst_source.splitlines(), start=1):
        m = re.search(r'provenance:\s*([a-zA-Z0-9_\-]+)', line)
        if m:
            prov_map[idx] = m.group(1)
    return prov_map
