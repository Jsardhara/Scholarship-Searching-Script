#!/usr/bin/env python3
# Scholarship Finder (Web Search + Heuristics)
# -------------------------------------------
# Searches the web for scholarships and filters results with simple rules.
#
# Default engine uses DuckDuckGo via the `duckduckgo_search` Python package (no API key).
# Optionally use Bing Web Search if you set the environment variable BING_SEARCH_KEY and pass --engine bing.
#
# Disclaimer:
# - This script is best-effort and uses basic heuristics to extract deadlines/amounts from pages.
# - Always read the original page to confirm requirements and dates.
# - Respect each site's terms of use and robots.txt; avoid heavy scraping.
#
# Example:
#   python scholarship_finder.py \
#     --keywords "computer science, STEM, technology, data science" \
#     --location "Pennsylvania, Philadelphia" \
#     --student-level undergraduate \
#     --min-amount 1000 \
#     --deadline-after 2025-08-07 \
#     --gpa-min 3.0 \
#     --include-sites "bold.org, scholarships.com, fastweb.com, niche.com, collegeboard.org" \
#     --results 120 \
#     --engine duckduckgo \
#     --out scholarships.csv
import argparse
import csv
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
import concurrent.futures

import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateparser

# Optional: DuckDuckGo search (no key)
try:
    from duckduckgo_search import DDGS
except Exception:
    DDGS = None

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

@dataclass
class Filters:
    keywords: List[str] = field(default_factory=list)
    location: List[str] = field(default_factory=list)
    include_sites: List[str] = field(default_factory=list)
    exclude_sites: List[str] = field(default_factory=lambda: ["reddit.com", "twitter.com", "facebook.com", "instagram.com", "tiktok.com", "youtube.com", "pinterest.com", "quora.com"])
    student_level: Optional[str] = None  # highschool | undergraduate | graduate | any
    citizenship: Optional[str] = None    # us | international | any
    gpa_min: Optional[float] = None
    min_amount: Optional[int] = None
    deadline_after: Optional[datetime] = None

@dataclass
class Result:
    title: str
    url: str
    snippet: str
    source: str
    score: float = 0.0
    amount: Optional[int] = None
    deadline: Optional[str] = None
    deadline_date: Optional[datetime] = None
    eligibility_note: Optional[str] = None

def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Search the web for scholarships and filter results.")
    ap.add_argument("--keywords", type=str, default="computer science, STEM, technology",
                    help="Comma-separated keywords to search for (e.g., 'computer science, STEM, technology').")
    ap.add_argument("--location", type=str, default="",
                    help="Comma-separated location cues (city/state/country) to prefer (e.g., 'Pennsylvania, Philadelphia').")
    ap.add_argument("--include-sites", type=str, default="",
                    help="Comma-separated domains to prefer (e.g., 'bold.org, scholarships.com'). Leave blank for any.")
    ap.add_argument("--exclude-sites", type=str, default="",
                    help="Comma-separated domains to exclude.")
    ap.add_argument("--student-level", choices=["highschool", "undergraduate", "graduate", "any"], default="undergraduate")
    ap.add_argument("--citizenship", choices=["us", "international", "any"], default="any")
    ap.add_argument("--gpa-min", type=float, default=None)
    ap.add_argument("--min-amount", type=int, default=None)
    ap.add_argument("--deadline-after", type=str, default=None, help="Only keep scholarships with deadlines after this date (YYYY-MM-DD).")
    ap.add_argument("--engine", choices=["duckduckgo", "bing"], default="duckduckgo")
    ap.add_argument("--results", type=int, default=100, help="Approximate number of search results to consider.")
    ap.add_argument("--timeout", type=int, default=20, help="Page fetch timeout (seconds).")
    ap.add_argument("--out", type=str, default="scholarships.csv", help="Path to CSV output file.")
    return ap.parse_args()

def norm_list(s: str) -> List[str]:
    if not s:
        return []
    return [x.strip().lower() for x in s.split(",") if x.strip()]

def build_queries(keywords: List[str], student_level: str, location: List[str]) -> List[str]:
    suffixes = []
    if student_level and student_level != "any":
        suffixes.append(student_level)
    suffixes.extend(["scholarship", "deadline", "apply"])
    queries = []
    base_kw = keywords or ["scholarship"]
    for kw in base_kw:
        parts = [kw]
        if location:
            parts.append(" ".join(location[:2]))  # include up to first 2 location cues
        parts.extend(suffixes)
        queries.append(" ".join(parts))
    # Add a few general queries
    queries.append("computer science scholarships 2025 deadline")
    queries.append("STEM scholarships undergraduate apply 2025")
    return list(dict.fromkeys(queries))  # dedupe, keep order

def search_duckduckgo(queries: List[str], limit: int) -> List[Dict[str, Any]]:
    if DDGS is None:
        raise RuntimeError("duckduckgo_search not installed. Install dependencies from requirements.txt")
    results = []
    per_query = max(5, limit // max(1, len(queries)))
    with DDGS() as ddgs:
        for q in queries:
            for r in ddgs.text(q, region="us-en", safesearch="moderate", max_results=per_query):
                # r keys: title, href, body, etc.
                if "href" in r:
                    results.append({
                        "name": r.get("title", ""),
                        "url": r["href"],
                        "snippet": r.get("body", ""),
                    })
    return results

def search_bing(queries: List[str], limit: int) -> List[Dict[str, Any]]:
    key = os.environ.get("BING_SEARCH_KEY")
    if not key:
        raise RuntimeError("BING_SEARCH_KEY env var not set for --engine bing")
    endpoint = "https://api.bing.microsoft.com/v7.0/search"
    headers = {"Ocp-Apim-Subscription-Key": key}
    results = []
    per_query = max(10, limit // max(1, len(queries)))
    for q in queries:
        offset = 0
        fetched = 0
        while fetched < per_query:
            params = {"q": q, "count": 25, "offset": offset, "textDecorations": False, "textFormat": "Raw"}
            resp = requests.get(endpoint, headers=headers, params=params, timeout=20)
            resp.raise_for_status()
            data = resp.json()
            web_pages = (data.get("webPages") or {}).get("value") or []
            for item in web_pages:
                results.append({
                    "name": item.get("name", ""),
                    "url": item.get("url", ""),
                    "snippet": item.get("snippet", ""),
                })
            got = len(web_pages)
            if got == 0:
                break
            fetched += got
            offset += got
            time.sleep(0.2)  # be polite
    return results

AMOUNT_RE = re.compile(r"(?:\$|USD\s*[\$]?)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,})(?:\s*(?:to|-|–|—)\s*(?:\$|USD\s*[\$]?)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,}))?", re.I)
DEADLINE_LINE_RE = re.compile(r"(deadline|application due|apply by)\s*[:\-–—]?\s*(.+)", re.I)
GPA_RE = re.compile(r"(\b[0-4]\.[0-9]{1,2}\b)\s*GPA", re.I)

def extract_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    # Remove script/style
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    # Normalize whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text

def parse_deadline(text: str) -> Optional[datetime]:
    # Try to find a line mentioning deadline
    for line in text.splitlines():
        m = DEADLINE_LINE_RE.search(line)
        if m:
            date_str = m.group(2)
            try:
                dt = dateparser.parse(date_str, fuzzy=True)
                if dt:
                    return dt
            except Exception:
                continue
    # Fallback: look for any date-like string
    for m in re.finditer(r"([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})|(\d{1,2}/\d{1,2}/\d{2,4})|(\d{4}-\d{1,2}-\d{1,2})", text):
        date_str = m.group(0)
        try:
            dt = dateparser.parse(date_str, fuzzy=True)
            if dt:
                return dt
        except Exception:
            pass
    return None

def parse_amount(text: str) -> Optional[int]:
    # Return the max amount found
    amounts = []
    for m in AMOUNT_RE.finditer(text):
        nums = [m.group(1), m.group(2)]
        for n in nums:
            if not n:
                continue
            n = int(n.replace(",", ""))
            amounts.append(n)
    return max(amounts) if amounts else None

def extract_eligibility_note(text: str) -> Optional[str]:
    # Find a short snippet around "Eligibility" or "Who can apply"
    idx = text.lower().find("eligibility")
    if idx == -1:
        idx = text.lower().find("who can apply")
    if idx != -1:
        start = max(0, idx - 120)
        end = min(len(text), idx + 280)
        snippet = text[start:end]
        snippet = re.sub(r"\s+", " ", snippet).strip()
        return snippet[:400]
    return None

def domain_of(url: str) -> str:
    try:
        return re.sub(r"^www\.", "", re.search(r"://([^/]+)/?", url).group(1))
    except Exception:
        return ""

def fetch_page(url: str, timeout: int) -> Optional[str]:
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        if r.status_code == 200 and "text/html" in r.headers.get("Content-Type", ""):
            return r.text[:2_000_000]  # cap 2MB
    except Exception:
        return None
    return None

def score_page(text: str, meta: Dict[str, str], flt: Filters) -> float:
    score = 0.0
    L = text.lower()
    if "scholarship" not in L and "fellowship" not in L and "grant" not in L:
        score -= 5

    # Keyword matches
    for kw in flt.keywords:
        if kw.lower() in L:
            score += 1.5

    # Student level cues
    if flt.student_level and flt.student_level != "any":
        level_map = {
            "highschool": ["high school", "hs senior", "grade 12"],
            "undergraduate": ["undergraduate", "college student", "bachelor", "sophomore", "junior", "senior", "freshman"],
            "graduate": ["graduate", "master", "PhD", "doctoral"]
        }
        for cue in level_map.get(flt.student_level, []):
            if cue.lower() in L:
                score += 1.2

    # Location cues
    for loc in flt.location:
        if loc and loc.lower() in L:
            score += 0.8

    # Citizenship cues
    if flt.citizenship == "us" and ("u.s. citizen" in L or "permanent resident" in L):
        score += 1.2
    if flt.citizenship == "international" and ("international student" in L):
        score += 1.2

    # Penalties for irrelevant content
    for bad in ["student loan", "loan repayment"]:
        if bad in L:
            score -= 3

    # Basic sanity: presence of apply/how to apply
    if "apply" in L or "application" in L:
        score += 0.5

    return score

def should_keep(result: Result, flt: Filters) -> bool:
    # Amount threshold
    if flt.min_amount and result.amount:
        if result.amount < flt.min_amount:
            return False
    # Deadline
    if flt.deadline_after and result.deadline_date:
        if result.deadline_date < flt.deadline_after:
            return False
    # GPA threshold
    if flt.gpa_min and result.eligibility_note:
        # If GPA mentioned and below threshold, drop
        m = GPA_RE.search(result.eligibility_note)
        if m:
            try:
                g = float(m.group(1))
                if g < flt.gpa_min:
                    return False
            except Exception:
                pass
    return True

def main():
    args = parse_args()
    flt = Filters(
        keywords=norm_list(args.keywords),
        location=norm_list(args.location),
        include_sites=norm_list(args.include_sites),
        exclude_sites=(norm_list(args.exclude_sites) or Filters().exclude_sites),
        student_level=args.student_level,
        citizenship=args.citizenship,
        gpa_min=args.gpa_min,
        min_amount=args.min_amount,
        deadline_after=dateparser.parse(args.deadline_after).date() if args.deadline_after else None
    )

    # Build queries
    queries = build_queries(flt.keywords, flt.student_level, flt.location)

    # Search
    if args.engine == "bing":
        raw = search_bing(queries, args.results)
    else:
        raw = search_duckduckgo(queries, args.results)

    # Deduplicate by URL and filter by include/exclude sites
    seen = set()
    candidates = []
    for r in raw:
        url = r.get("url") or r.get("href")
        if not url or url in seen:
            continue
        seen.add(url)
        dom = domain_of(url).lower()
        if any(ex in dom for ex in flt.exclude_sites):
            continue
        if flt.include_sites and not any(inc in dom for inc in flt.include_sites):
            # If include-sites is set, skip non-included domains
            continue
        candidates.append({"title": r.get("name", ""), "url": url, "snippet": r.get("snippet", ""), "source": dom})

    # Fetch and analyze pages in parallel
    results: List[Result] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        future_to_item = {ex.submit(fetch_page, c["url"], args.timeout): c for c in candidates}
        for fut in concurrent.futures.as_completed(future_to_item):
            item = future_to_item[fut]
            html = fut.result()
            if not html:
                continue
            text = extract_text(html)
            sc = score_page(text, item, flt)
            amt = parse_amount(text)
            dl_dt = parse_deadline(text)
            dl_str = dl_dt.strftime("%Y-%m-%d") if dl_dt else None
            elig = extract_eligibility_note(text)
            res = Result(
                title=item["title"][:300] or "(no title)",
                url=item["url"],
                snippet=item["snippet"][:400],
                source=item["source"],
                score=sc,
                amount=amt,
                deadline=dl_str,
                deadline_date=dl_dt.date() if dl_dt else None,
                eligibility_note=elig,
            )
            if should_keep(res, flt):
                results.append(res)

    # Sort by score, then amount desc, then deadline soonest
    results.sort(key=lambda r: (-(r.score), -(r.amount or 0), (r.deadline_date or datetime.max.date())))

    # Write CSV
    out_path = args.out
    fieldnames = ["title", "url", "source", "score", "amount", "deadline", "snippet", "eligibility_note", "scraped_at"]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        now = datetime.now(timezone.utc).isoformat()
        for r in results:
            w.writerow({
                "title": r.title,
                "url": r.url,
                "source": r.source,
                "score": round(r.score, 2),
                "amount": r.amount if r.amount is not None else "",
                "deadline": r.deadline if r.deadline else "",
                "snippet": r.snippet,
                "eligibility_note": r.eligibility_note or "",
                "scraped_at": now,
            })

    print(f"Saved {len(results)} results to {out_path}")
    if len(results) > 0:
        print("Top 5:")
        for r in results[:5]:
            print(f"- {r.title}  (${r.amount or 'N/A'})  deadline={r.deadline or 'N/A'}  [{r.source}] -> {r.url}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
