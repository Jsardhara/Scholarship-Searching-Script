
# Scholarship Finder (CLI)

A Python script that searches the web for scholarships and filters them with basic heuristics
(keywords, amount threshold, deadline, GPA mention, etc.).

## Quick start

1) Create a virtual environment (optional but recommended)
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
```

2) Install dependencies
```bash
pip install -r requirements.txt
```

3) Run a search (DuckDuckGo engine, no API key needed)
```bash
python scholarship_finder.py   --keywords "computer science, STEM, technology, data science"   --student-level undergraduate   --min-amount 1000   --deadline-after 2025-08-07   --gpa-min 3.0   --include-sites "bold.org, scholarships.com, fastweb.com, niche.com, collegeboard.org"   --results 120   --out scholarships.csv
```

4) (Optional) Use Bing Web Search API for potentially richer results
- Set an environment variable `BING_SEARCH_KEY=<your_azure_key>` and add `--engine bing` to the command.

## Notes

- This tool is heuristic and imperfect. Always verify details on the official scholarship page.
- Respect site terms and robots.txt. Avoid overwhelming any specific website with requests.
- You can tweak filters via flags: `--keywords`, `--location`, `--gpa-min`, `--min-amount`, `--deadline-after`,
  `--citizenship`, `--student-level`, and limit to certain domains with `--include-sites`.

## Output

The script writes a CSV with columns:
`title,url,source,score,amount,deadline,snippet,eligibility_note,scraped_at`

Sort the CSV by `score` or `amount` in your spreadsheet tool to prioritize the best-looking leads.
