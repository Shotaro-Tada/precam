from __future__ import annotations

import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests


# =========
# Settings
# =========
ORCID_ID = "0000-0001-5147-4589"
OUT_HTML = Path(__file__).resolve().parents[1] / "site" / "publications.generated.html"
USER_AGENT = "precam-publications/1.1"

# Accepted papers without a DOI yet. An entry is skipped automatically once a
# work with the same title arrives from ORCID; delete it here at that point.
IN_PRESS: List[Dict[str, Any]] = [
    {
        "title": "Waste-derived multiphase iron oxynitride electrocatalysts from steel "
                 "industry hematite for ammonia-assisted hydrogen production",
        "authors": ["Chithra Ashok", "Anit Joseph", "Shotaro Tada", "Sankaran S",
                    "Debashish Bhattacharjee", "Tiju Thomas"],
        "journal": "ACS Applied Energy Materials",
        "year": "2026",
    },
]

# Typing errors in the publishers' own metadata.
METADATA_FIXES = {"centerand": "center and", "CoCI": "CoCl"}

# Formulae that arrive as plain text (no <sub> in the metadata).
PLAIN_FORMULAE = re.compile(
    r"(?<![A-Za-z0-9])(CO2|H2O2|H2|NH3|Si3N4|Ni3InN|SiO2|Al2O3|NiCl2|CoCl2)(?![a-z0-9])"
)


def _get_json(url: str, headers: Dict[str, str]) -> Dict[str, Any]:
    r = requests.get(url, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()


def h(s: Optional[str]) -> str:
    return html.escape(s or "")


def h_chem(s: Optional[str]) -> str:
    """Escape text but keep sub/superscripts, and set known plain formulae."""
    t = s or ""
    for wrong, right in METADATA_FIXES.items():
        t = t.replace(wrong, right)
    t = re.sub(r"<(/?)(?:jats:)?(sub|inf|sup)\b[^>]*>",
               lambda m: f"[[{m[1]}{'sub' if m[2] == 'inf' else m[2]}]]", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.escape(re.sub(r"\s+", " ", html.unescape(t)).strip())
    # "Si [[sub]]3[[/sub]] N [[sub]]4[[/sub]] matrix" -> "Si3N4 matrix"
    t = re.sub(r"\s+(?=\[\[su[bp]\]\])", "", t)
    t = re.sub(r"(\[\[/sub\]\])\s+(?=[A-Z][a-z]?\[\[sub\]\])", r"\1", t)
    t = re.sub(r"(\[\[/su[bp]\]\])\s+(?=[.,;)])", r"\1", t)
    t = t.replace("[[/sub]] InN", "[[/sub]]InN")
    t = PLAIN_FORMULAE.sub(lambda m: re.sub(r"(\d+)", r"<sub>\1</sub>", m[0]), t)
    return re.sub(r"\[\[(/?su[bp])\]\]", r"<\1>", t)


def norm_doi(d: Optional[str]) -> str:
    if not d:
        return ""
    d = d.strip().lower()
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    return d


def norm_title_for_dedup(t: Optional[str]) -> str:
    if not t:
        return ""
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("‐", "-").replace("–", "-").replace("—", "-")
    t = re.sub(r"\s+", " ", t).strip().lower()
    return t


def fetch_orcid_works(orcid_id: str) -> List[Dict[str, Any]]:
    """
    ORCID works summary (grouped). Pick one representative per group to reduce duplicates.
    Prefer DOI > year > title.
    """
    url = f"https://pub.orcid.org/v3.0/{orcid_id}/works"
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    data = _get_json(url, headers)

    groups = data.get("group", []) or []
    reps: List[Dict[str, Any]] = []

    for g in groups:
        summaries = g.get("work-summary", []) or []
        if not summaries:
            continue

        candidates: List[Dict[str, Any]] = []

        for s in summaries:
            t = (s.get("title") or {}).get("title") or {}
            title = t.get("value")

            pub_date = s.get("publication-date") or {}
            year = (pub_date.get("year") or {}).get("value")

            doi: Optional[str] = None
            ext_ids = (s.get("external-ids") or {}).get("external-id", []) or []

            for eid in ext_ids:
                if (eid.get("external-id-type") or "").lower() == "doi":
                    doi_val = (eid.get("external-id-value") or "").strip()
                    if doi_val:
                        doi = doi_val
                        break

            if not doi:
                for eid in ext_ids:
                    url_obj = eid.get("external-id-url") or {}
                    u = (url_obj.get("value") or "").strip()
                    m = re.search(r"doi\.org/(10\.\d{4,9}/\S+)", u)
                    if m:
                        doi = m.group(1)
                        break

            candidates.append(
                {
                    "title": title,
                    "year": year,
                    "doi": norm_doi(doi) if doi else None,
                    "type": s.get("type"),
                    "put_code": s.get("put-code"),
                }
            )

        def score(c: Dict[str, Any]):
            has_doi = 1 if c.get("doi") else 0
            has_year = 1 if (c.get("year") and str(c.get("year")).isdigit()) else 0
            has_title = 1 if c.get("title") else 0
            y = int(c["year"]) if (c.get("year") and str(c.get("year")).isdigit()) else -1
            return (has_doi, has_year, y, has_title)

        best = max(candidates, key=score)
        if best.get("title") or best.get("doi"):
            reps.append(best)

    def sort_key(x: Dict[str, Any]):
        y = x.get("year")
        return (-(int(y)) if (y and str(y).isdigit()) else 10**9, (x.get("title") or "").lower())

    reps.sort(key=sort_key)
    return reps


def dedup_final(works: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Final dedup for cases where ORCID groups are split.
    Use (normalized title, year). Prefer entries with DOI.
    """
    seen: Dict[tuple, Dict[str, Any]] = {}

    for w in works:
        year = str(w.get("year") or "").strip()
        key = (norm_title_for_dedup(w.get("title")), year)

        if key not in seen:
            seen[key] = w
            continue

        cur = seen[key]
        cur_has_doi = 1 if cur.get("doi") else 0
        new_has_doi = 1 if w.get("doi") else 0
        if new_has_doi > cur_has_doi:
            seen[key] = w

    tmp = list(seen.values())

    def sort_key(x: Dict[str, Any]):
        y = x.get("year")
        return (-(int(y)) if (y and str(y).isdigit()) else 10**9, (x.get("title") or "").lower())

    tmp.sort(key=sort_key)
    return tmp


def fetch_csl_json(doi: str) -> Optional[Dict[str, Any]]:
    """
    Fetch CSL-JSON via DOI content negotiation.
    """
    doi_n = norm_doi(doi)
    if not doi_n:
        return None

    url = f"https://doi.org/{doi_n}"
    headers = {
        "Accept": "application/vnd.citationstyles.csl+json",
        "User-Agent": USER_AGENT,
    }

    for wait in (0, 2, 5):
        time.sleep(wait)
        try:
            r = requests.get(url, headers=headers, timeout=30)
            if r.status_code == 200:
                return r.json()
        except (requests.RequestException, json.JSONDecodeError):
            pass
    print(f"WARNING: no metadata for {doi_n}")
    return None


def extract_abstract_text(csl_json: Dict[str, Any]) -> Optional[str]:
    abstract = csl_json.get("abstract")
    if not abstract:
        return None

    text = re.sub(r"<jats:title>.*?</jats:title>", " ", str(abstract), flags=re.DOTALL)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^((?:<[^>]+>\s*)*)(?:Abstract\s+)+", r"\1", text, flags=re.IGNORECASE)
    return text or None


def is_shotaro_tada(given: str, family: str) -> bool:
    g = (given or "").strip().lower()
    f = (family or "").strip().lower()
    if f != "tada":
        return False
    # Accept common variants
    return g.startswith("shotaro") or g in {"s.", "s"}


def format_authors_html(csl_json: Dict[str, Any]) -> Optional[str]:
    authors = csl_json.get("author")
    if not authors or not isinstance(authors, list):
        return None

    out: List[str] = []
    for a in authors:
        if not isinstance(a, dict):
            continue
        given = re.sub(r"\b([A-Z])(?=\s|$)", r"\1.", (a.get("given") or "").strip())
        family = (a.get("family") or "").strip()
        if not (given or family):
            continue

        name = f"{given} {family}".strip()
        if is_shotaro_tada(given, family):
            out.append(f"<strong>{h(name)}</strong>")
        else:
            out.append(h(name))

    return ", ".join(out) if out else None


def online_date(w: Dict[str, Any], csl: Optional[Dict[str, Any]]) -> tuple:
    """Date the paper went online. RSC and Elsevier deposit no day, so the date
    the DOI was registered is used for them. Accepted papers come first."""
    if w.get("in_press"):
        return (9999, 12, 31)
    for key in ("published-online", "created"):
        parts = (((csl or {}).get(key) or {}).get("date-parts") or [[]])[0]
        if len(parts) == 3:
            return tuple(parts)
    return (int(w.get("year") or 0), 0, 0)


def add_in_press(works: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    known = {norm_title_for_dedup(w.get("title")) for w in works}
    extra = [dict(p, in_press=True) for p in IN_PRESS
             if norm_title_for_dedup(p["title"]) not in known]
    return sorted(works + extra,
                  key=lambda w: (-int(w.get("year") or 0), (w.get("title") or "").lower()))


def build_html(works: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    parts.append('<div class="pub-list">')

    # A published correction is linked from the entry of the paper it corrects.
    corrections = {norm_title_for_dedup(re.sub(r"(?i)^correction:\s*", "", w["title"])): w["doi"]
                   for w in works
                   if (w.get("title") or "").lower().startswith("correction:") and w.get("doi")}
    works = [w for w in works
             if not (w.get("title") or "").strip().lower().startswith("correction")]
    with ThreadPoolExecutor(max_workers=3) as pool:
        csls = list(pool.map(lambda w: fetch_csl_json(w["doi"]) if w.get("doi") else None, works))

    # Title and year follow the publisher's record; ORCID entries can differ from it.
    entries = []
    for w, csl in zip(works, csls):
        issued = ((csl or {}).get("issued") or {}).get("date-parts") or [[None]]
        entries.append((dict(w, title=(csl or {}).get("title") or w.get("title"),
                             orcid_title=w.get("title"),
                             year=str(issued[0][0] or w.get("year") or "")), csl))
    # Newest first: by journal year, then by the date the paper went online.
    entries.sort(key=lambda e: (int(e[0]["year"] or 0), online_date(*e)), reverse=True)

    for w, csl in entries:
        title = h_chem(w.get("title") or "(untitled)")
        year = w.get("year")
        doi = w.get("doi")
        doi_url = f"https://doi.org/{doi}" if doi else None

        authors_html = format_authors_html(csl) if csl else None
        abstract = extract_abstract_text(csl) if csl else None
        journal = w.get("journal") or (csl or {}).get("container-title")
        if w.get("in_press"):
            authors_html = ", ".join(
                f"<strong>{h(a)}</strong>" if a == "Shotaro Tada" else h(a) for a in w["authors"])

        parts.append('<div class="pub">')
        parts.append(f'  <div class="title">{title}</div>')

        if authors_html:
            parts.append(f'  <div class="authors">{authors_html}</div>')

        meta: List[str] = []
        if journal:
            meta.append(f"<em>{h(journal)}</em>")
        if year:
            meta.append(h(str(year)))
        if doi_url:
            meta.append(f'<a href="{h(doi_url)}" target="_blank" rel="noopener">DOI</a>')
        fix = corrections.get(norm_title_for_dedup(w["orcid_title"]))
        if fix:
            meta.append(f'<a href="https://doi.org/{h(fix)}" target="_blank" rel="noopener">Correction</a>')
        if w.get("in_press"):
            meta.append("Accepted")
        if meta:
            parts.append(f'  <div class="detail">{" · ".join(meta)}</div>')

        if abstract:
            parts.append('  <details class="abs">')
            # RSC deposits only the one-sentence contents entry, not the abstract.
            label = "Abstract" if len(abstract) > 500 else "Summary"
            parts.append(f'    <summary>{label}</summary>')
            parts.append(f'    <div class="abs-body">{h_chem(abstract)}</div>')
            parts.append('  </details>')

        parts.append("</div>")  # .pub

    parts.append("</div>")  # .pub-list
    return "\n".join(parts)


def main():
    works = fetch_orcid_works(ORCID_ID)
    works = add_in_press(dedup_final(works))
    html_out = build_html(works)

    OUT_HTML.write_text(html_out, encoding="utf-8")
    print(f"Wrote: {OUT_HTML}")


if __name__ == "__main__":
    main()