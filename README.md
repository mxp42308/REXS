# REXS

REXS turns apartment discovery-call notes into search criteria, prioritizes a
Chicagoland property registry, scans property inventory, and exports results.
FastAPI serves the API and the browser interface from one Python process.

## What works

- Interpret notes with Typesafe Jev into typed, source-linked criteria.
- Browse the supplied property registry and neighborhood map.
- Scan inventory with local Playwright Chromium or the optional TinyFish backend.
- Follow scan progress, cancel a scan, and export results to Excel or JSON.
- Host a private instance behind HTTPS with a shared password.

Inventory results are observations that need source verification. Partial,
blocked, and unverified results are distinct from verified empty inventory.
Craft publishing and automatic discovery of missing property websites are not
implemented. See the [inventory validation record](docs/inventory-validation.md)
for the remaining live-source checks.

## Run locally

Install Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
Clone your repository or extract its archive, then run these commands from the
project root:

```sh
uv sync --locked --python 3.12
uv run --locked playwright install chromium
cp .env.example .env
uv run --locked python scripts/run_local.py
```

On Windows, copy `.env.example` to `.env` with your file manager. On Linux,
install Chromium's system dependencies with
`uv run --locked playwright install --with-deps chromium`.

Open <http://127.0.0.1:8000>. Keep the terminal running. Use `--port 8001`
if port 8000 is occupied. The local launcher loads `.env` without overriding
existing environment variables. The UI and registry work without API keys.

Set `TYPESAFE_API_KEY` in `.env` to interpret notes. Alternatively, run
`uv run --locked python scripts/run_local.py --prompt-key` to enter the key
without saving it. Interpretation sends notes to Typesafe and consumes credits.
The default inventory backend uses local Chromium. TinyFish requires
`INVENTORY_BACKEND=tinyfish` and `TINYFISH_API_KEY`.

The included registry works without reimporting the source workbook.
`bash scripts/install.sh` installs dependencies and Chromium, then rebuilds the
registry. That script and `scripts/start.sh` share `.playwright-browsers`.
Use both scripts together if choosing that browser location.

## Host a private instance

Follow [Deploy REXS on a Linux server](docs/deployment.md) for the Caddy and
systemd setup. Hosting requires a domain, HTTPS, a password, writable data
storage, and one application worker.

Scan jobs and login sessions live in process memory. A restart ends active jobs
and signs users out. Disk caches survive if the data directory survives.
This deployment is intended for a trusted group sharing one password. It has
no per-user accounts or job isolation.

## Verify changes

```sh
uv run --locked pytest -q
```

The GitHub Actions workflow runs these tests on Python 3.12 and checks the
release archive. Tests use fixtures and mocked providers. They do not establish
live Jev access or inventory accuracy.

For the browser smoke check, start a separate app on port 8000 without hosted
mode, then run:

```sh
uv run --locked python scripts/browser_smoke.py
```

The smoke check uses fixture interpretation and the real registry. It checks
rendering, downloads, mobile layout, and source-text handling. It is separate
from the automated unit-test workflow.

To verify Jev access after setting credentials, run
`uv run --locked --env-file .env python scripts/check_jev.py`. This sends a synthetic brief and
consumes API credits. Use the [inventory deployment gate](docs/inventory-validation.md#deployment-gate)
to check browser launch and outbound connectivity on the hosting server.

## Package and share

Run `sh scripts/package_safe.sh` to create a distribution archive beside the
project. It includes `.env.example` and excludes environment secrets, runtime
caches, browser binaries, and local audit files. The archive includes the supplied
property dataset. Review that dataset before sharing the repository or archive.
No project license has been selected in this copy.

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
  them to Typesafe on submission. Scan jobs retain criteria in server memory.
  Creating a new scan prunes expired jobs. A process restart clears all jobs.
  Downloads are explicit. Typesafe's own retention policy is separate.
- The development server binds locally, accepts same-origin requests, validates
  host headers, and renders source text as text. Hosted mode adds a shared-password
  gate. See [deployment instructions](docs/deployment.md).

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
.venv/bin/python -m pytest -q
.venv/bin/python scripts/browser_smoke.py
.venv/bin/python scripts/apartment_pipeline.py validate \
  examples/apartment-handoff-template.json \
  --schema schemas/apartment-handoff.schema.json
```

The browser check requires a running app on port 8000 and installed Chromium.
Set `REXS_CHROMIUM_PATH` to select a specific executable. Tests use explicitly
identified fixtures and a mocked SDK transport; they do not validate live Jev quality or charge credits. The browser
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
.venv/bin/python scripts/import_properties.py
```

`scripts/install.sh` also refreshes the generated registry. The importer rejects
unsupported sheet headers rather than silently skipping them. Source duplicates
remain separate rows with a shared identity group; different properties on the
same management website are never merged. Updating this spreadsheet does not
refresh live apartment availability.

### Verified inventory feeds

Set `REXS_INVENTORY_SOURCES` to a JSON object keyed by REXS property ID. Each
value is an array whose first entry is the authorized HTTPS inventory endpoint.
Additional entries explicitly approve redirect destinations for that property.
The endpoint must return the same property ID and a complete list of available
units in a single JSON response.

```json
{
  "property_id": "property-id",
  "complete": true,
  "units": [
    {"unit_number": "301", "bedrooms": 1, "rent_min": 2100, "availability": "Now"}
  ]
}
```

An empty `units` array with `complete: true` records verified zero availability.
Each search checks its shortlisted properties live. The browser path can follow
availability listings, floor-plan details and pagination within its property
budget. Saved inventory is excluded from matching and budget filters. The
results list and JSON export include the run's per-property outcomes. The JSON
also includes visited source URLs and unit price and availability evidence with
observation timestamps.
A provider feed must be verified before adding it
to the configuration.

For a browser-rendered property with known required inventory requests, set
`REXS_BROWSER_INVENTORY_RESPONSES` to a JSON map of property IDs to exact
XHR or fetch URLs. The scraper checks that those responses arrive, return HTTP
200, and contain content without a recognized challenge. Browser results still
require independent property and pagination validation to establish completeness.
