# REXS

A simple, one-field interface for turning apartment discovery-call notes into
source-linked search criteria using Typesafe Jev.

## Current capabilities

Paste a blurb and choose **Create search brief**. The backend identifies candidate
amounts, dates, unit types, and place names in the source. Jev chooses among those
candidates and judges priorities using `Choice` and `Score`. Python validates the
answers and assembles typed JSON. The page displays budget, timing, unit options,
location, preferences, source statements, and review notes. Download the JSON for
the research workflow.

This version implements brief interpretation, preference scoring, and an audited
official-site inventory crawl. The crawler follows inventory, exact-unit,
amenities, features, FAQ, and parking links; parses embedded inventory and visible
RentCafe-style tables; enriches promising units; and reports parser/fetch/coverage
gaps separately from empty inventory. Results are internal-review leads, not
confirmed affordability. It does not discover every missing official website,
render JavaScript-only inventory, or write Craft documents.

## Setup and run

Requires Python 3.12+ and `uv`. In this cloud environment:

```sh
cd /workspace/REXS
bash scripts/install.sh
bash scripts/start.sh
```

The app binds to loopback port 8000. Cloud onboarding does not support a browser
preview link; local HTTP requests can validate the running app.

### On your own computer (Mac, Windows, or Linux)

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), extract the
project archive, and open a terminal in its `REXS` folder. These commands use the
same project paths on each operating system:

```sh
uv sync --locked --python 3.12
uv run python scripts/run_local.py --prompt-key
```

`uv` can install Python 3.12 if needed. The launcher asks for your Jev API key in a
hidden terminal prompt, keeps it only in the server process, and starts the app.
Open `http://127.0.0.1:8000` in your local browser. Leave the terminal running;
Ctrl+C stops the server. If the port is occupied, add `--port 8001` and use that
port in your browser. Do not double-click the HTML file; the Python backend serves
the UI and handles Jev calls.

To view the interface without a key, omit `--prompt-key`:

```sh
uv run python scripts/run_local.py
```

The UI and property-registry API work without a key; interpreting a new blurb
requires a working Jev key. Use **Try an example**, then **Create search brief**
to exercise interpretation. This sends notes to Typesafe and consumes API credits.
Review the criteria, pending details, and property queue, and download the JSON.
Craft publishing is not implemented. Live search is deterministic HTML research;
rendered-only widgets remain explicit unsupported-parser findings.

In a second terminal in the same folder, run the automated checks:

```sh
uv run pytest -q
```

They use mocked Jev responses and do not charge credits. Optional browser checks:

```sh
uv run playwright install chromium
uv run python scripts/browser_smoke.py
```

Keep the app running on port 8000 for browser checks. The script uses system
Chromium when available, otherwise the Playwright browser installed above. You
can set `REXS_CHROMIUM_PATH` to another installed Chromium executable. These checks
use mocked Jev interpretation and the real property registry, not live AI output.

Each cloud task already has an isolated environment. Use this existing checkout;
do not create a Git worktree unless explicitly requested.

### Typesafe credentials

In environment settings, supply the `TYPESAFE_API_KEY` secret and allow HTTPS to
`api.typesafe.ai`. `docs.typesafe.ai` is included for documentation access. Review
and save the draft, then publish through the environment UI when ready. Draft
saving alone does not inject credentials or update runtime network policy.

The server reads the injected environment variable. It never requests keys through
the page, writes them to files, or sends them back to the browser. `.env.example`
is a reference only; the app does not load `.env` automatically. For local use,
provide the key through your shell/secret manager. Keep SDK debug logging off for
client notes. The SDK destination is fixed to `https://api.typesafe.ai`.

A configured key is not proof of working API access. Run the live check after
secure setup:

```sh
cd /workspace/REXS
.venv/bin/python scripts/check_jev.py
```

This sends a synthetic brief to Jev and spends a small amount of API usage. It
checks flexible rent, alternative unit types, and shared laundry interpretation.
Semantic live checks have not been run without credentials.

## Data and safeguards

- Only one required input: the original blurb.
- Every source sentence is retained, including uncommon preferences and transit
  context. Unsupported normalization remains a review item. Original text remains
  intact, including rejected candidate mentions.
- Rent targets and hard maximums are separate. Flexibility never authorizes an
  invented maximum. Unknown budget basis remains unknown.
- Dates without years use the current Chicago year and require review. Past dates
  do not silently roll to the next year. Relative dates remain in original text
  when not normalized.
- Unit-type alternatives and arbitrary location candidates are evaluated
  individually. Candidate discovery is bounded and heuristic, not universal NER.
- Required, preferred, optional, avoid, context, and unclear are distinct. Raw
  judgments, source offsets, actual model names, and token usage are retained.
- A 0.70 interpretation threshold is an initial operational heuristic, not a
  measured accuracy guarantee. Low-confidence results stay visible for review.
- The API rejects incomplete responses, unsupported choices, invalid confidence,
  nonfinite numbers, and out-of-range scores. Requests have limits on notes,
  sentence/candidate counts, batches, concurrent briefs, timeout, and retries.
- The app keeps notes in browser memory until refresh or replacement and sends
  them to Typesafe on submission. It does not persist notes server-side. Download
  is explicit. Typesafe's own retention policy is separate.
- The development server binds locally, accepts same-origin requests, validates
  host headers, and renders source text as text. A public deployment would need
  its own authentication and hosting configuration.

## APIs

`GET /api/health` reports app availability and key presence, never key values.

`POST /api/interpret` accepts `{"blurb": "..."}`. Send `Content-Type:
application/json` and `X-REXS-Client: brief-ui`. The response conforms to
`schemas/search-criteria.schema.json`. Missing credentials return an actionable
503; no synthetic inference is substituted into the real workflow.

`POST /api/score` accepts `criteria` plus `assessments` with a `requirement_id`,
`status` (`matched`, `unmet`, `unknown`, `conflicting`), and `source_ids`.
IDs are source sentence IDs or `feature:<feature-id>`. Research adapters must verify
the cited sources before constructing assessments. The scorer treats unsourced
assessments as unknown. It returns a preference score, evidence coverage, pending
checks, and explicit hard failures. It cannot return `confirmed_match`; complete
pricing, availability, identity, and requirement checks belong in handoff validation.

## Validation

```sh
cd /workspace/REXS
.venv/bin/python -m pytest -q
.venv/bin/python scripts/browser_smoke.py
.venv/bin/python scripts/apartment_pipeline.py validate \
  examples/apartment-handoff-template.json \
  --schema schemas/apartment-handoff.schema.json
```

The browser check requires a running app and Chromium; cloud Chromium is available
at `/usr/bin/chromium`. Tests use explicitly identified fixtures and a mocked SDK
transport; they do not validate live Jev quality or charge credits. The browser
check covers the real missing-key path, mocked results, JSON download, safe text
rendering, mobile layout, and stale-result clearing.

For saved HTML extraction:

```sh
.venv/bin/python scripts/apartment_pipeline.py extract \
  --html PAGE.html --url https://official.example/units \
  --retrieved-at ORIGINAL_TIMESTAMP --out /tmp/observations.json
```

An extraction is observations, not a verified client match. Use the explicit
schema argument for handoff validation because the original script is retained
unchanged and the schema lives in `schemas/`.

For the supplied historical normalized benchmark:

```sh
uv run python scripts/replay_search_benchmark.py \
  /path/to/cursor-search-replay-benchmark.json --strict \
  --out /tmp/rexs-replay-report.json
```

This checks policy decisions across all historical observations without fetching
today's websites. The benchmark contains no raw HTML, so this command cannot test
HTTP retrieval or DOM extraction and never imports the two supplemental records
as current inventory.

### Respectful crawl policy

Live research uses an identifiable `REXSResearchBot` user agent, checks and caches
`robots.txt`, spaces requests to the same host, honors `Retry-After`, performs at
most one bounded retry for transient failures, and pauses a host after repeated
failures. Responses are cached briefly and revalidated when validators are
available. Discovery stays on the property domain or a small allowlist of directly
linked leasing providers. CAPTCHA, explicit denial, and unrelated external links
are never bypassed.

Optional environment controls:

```sh
REXS_USER_AGENT='REXSResearchBot/0.1 (contact: you@example.com)'
REXS_MIN_HOST_INTERVAL_SECONDS=1.5
REXS_HTTP_CACHE_TTL_SECONDS=300
REXS_NEARBY_LOCATION_MILES=0.75
```

Use a real monitored contact in the user agent for sustained operation. Increasing
speed can increase load and block risk; the defaults favor respectful access.

### Chicago neighborhood edges

Exact spreadsheet neighborhood labels remain the primary location evidence.
For common north-side Chicago neighborhoods, the search also uses the numbered
street grid and stable cross streets to include properties inside or within 0.75
miles of the requested north/south boundary. For example, a Lincoln Park-labeled
property at 2555 N Clark can appear as a Lakeview edge result, while a property
farther south will not. Cards retain the spreadsheet label and explain the edge
reason; they are never silently relabeled. If Jev identifies the location wording
as explicitly required, nearby expansion is disabled.

## Repository layout

| Path | Purpose |
| --- | --- |
| `rexs/static/` | One-input responsive frontend |
| `rexs/candidates.py` | Source-span candidate discovery |
| `rexs/jev.py` | Bounded Jev questions and SDK integration |
| `rexs/interpret.py` | Validated search criteria and review guards |
| `rexs/scoring.py` | Source-backed preference scoring |
| `schemas/` | Search-criteria contract and original handoff schema |
| `prompts/` | Original Researcher and Craft master prompts |
| `scripts/` | Install, start, live check, browser smoke, original extractor |
| `tests/` | Regression tests and clearly labeled test fixtures |

The intended next workflow remains Researcher → validated handoff JSON → Craft
selector. The saved starter client values are examples, never permanent search
defaults.

## Your property network

The original `Personal Vault Chicagoland.xlsx` is preserved byte-for-byte in
`data/source/`. Its 1,183 data rows are imported as **property/building records**,
never individual units. `data/property-registry.json` includes normalized fields,
original cell values, hyperlink targets, source worksheet/row references, stable
IDs, flags, and a coverage report. No spreadsheet formula is executed and no
website is contacted by the import.

The workbook has 167 nonempty location labels, encompassing both neighborhoods
and surrounding municipalities. Its gaps are retained: 120 missing website cells,
8 conflicting website text/hyperlink pairs, 5 missing addresses, and 1 missing
location label. There are 1,055 usable supplied website links; these still need
property-identity and official-site verification. One malformed map formula is
preserved and flagged, not evaluated.

After interpretation, the page displays a paginated property research queue. Your
example's Streeterville, Lakeview, and Lincoln Park labels prioritize 108 records.
Eleven of those still need website discovery or link reconciliation. All 1,183
records remain accessible. Location matching changes order, not inclusion; missing
sites or locations never delete a record. Slashes in supplied combined labels are
recognized as separate label aliases. Cities parsed from addresses include Illinois
and surrounding states and remain unverified spreadsheet observations.

`GET /api/registry` returns source metadata and the coverage report.
`GET /api/properties?focus=Lakeview&focus=Lincoln%20Park&offset=0&limit=12`
returns the research queue, overall counts, row references, website candidates,
next actions, and a `next_offset`. A zero-focus result is not an empty registry;
unmatched location wording is reported for review. The API never labels registry
properties as available units or confirmed client matches.

Rebuild from the preserved source with:

```sh
cd /workspace/REXS
.venv/bin/python scripts/import_properties.py
```

`scripts/install.sh` also refreshes the generated registry. The importer rejects
unsupported sheet headers rather than silently skipping them. Source duplicates
remain separate rows with a shared identity group; different properties on the
same management website are never merged. Updating this spreadsheet does not
refresh live apartment availability.
