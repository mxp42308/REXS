# Search recovery report

## Evidence boundary

The supplied benchmark is a normalized projection of the October 5, 2026 audit.
It contains 191 unit observations but no raw HTML, 129-URL seed list, request logs,
or actual Jev response. It can verify normalization and gate decisions; it cannot
prove HTTP/DOM adapter recall or be treated as current inventory. A live crawl is
also not an October replay.

## Baseline loss points found

- `rexs/search.py:677` previously capped discovery at 6 property pages and 8 unit
  pages. It only opened exact-unit pages after all preliminary gates passed, so a
  missing inventory-page lease window could prevent the page containing that
  window from being opened.
- `scripts/apartment_pipeline.py:314` only decoded direct JSON script bodies with
  `apartment_number`. JSON assigned to an identifiable hydration variable and
  RentCafe-style tables were unsupported, which explains why the generic adapter
  could not discover Avenir and Uncommon.
- The old dedupe in `rexs/search.py` used a tuple of mutable observations and had
  no source precedence. Exact-unit facts were not merged into the inventory row;
  square-footage/floorplan conflicts and similar-unit rows were not represented.
- `_availability_ok` at `rexs/search.py:220` allowed an earlier displayed date to
  override a structured lease-window end. Thus “Available Now” could incorrectly
  pass when the requested date was after the allowed start window.
- `_ceiling` at `rexs/search.py:144` added $150 even to fixed budgets. The
  historical $2,100 total-spending comparison explicitly authorized no increase.
- Amenities were page-wide strings without exact-unit/all-units/building/
  select-units/future scope. Missing laundry could be treated as false, while
  navigation or “coming soon” text could become a false positive.
- Search returned aggregate failures and eligible cards, but did not preserve
  every excluded/held record with gate value, threshold, source, and reason.
- `select_sites` at `rexs/search.py:105` still needs the original Jev output and
  supplied 129-URL seed set to determine whether a historical “nearby areas”
  instruction was lost before crawling. The benchmark alone cannot establish the
  intended registry expansion.

## Implemented recovery

- `scripts/apartment_pipeline.py:121` safely decodes direct JSON and identifiable
  hydration assignments with `json.loads`/`raw_decode`; scripts are never
  evaluated.
- `scripts/apartment_pipeline.py:244` adds header-driven visible inventory-table
  parsing, preserves leading-zero unit numbers, and records `UnitID`,
  `FloorPlanID`, `myOlePropertyId`, shared-page link kind, and leasing-options URL.
- `rexs/search.py:527` removes only known tracking parameters. Unit, floorplan,
  move-in, pagination, and leasing-widget query parameters remain intact.
- `rexs/search.py:633` merges exact-unit observations by unit identity, gives
  exact-unit fields precedence, and records square-footage/floorplan conflicts
  without allowing “similar units” to overwrite the selected unit.
- `rexs/search.py:677` crawls up to 20 discovery pages and 100 promising exact-unit
  pages, records unfinished queues, and opens exact-unit pages before final
  availability classification.
- `rexs/search.py:318` records amenity source snippets and scope. Required in-unit
  laundry only passes from exact-unit or explicit all-unit evidence; “coming
  soon” remains future evidence.
- `rexs/search.py:380` emits matched/unmet/unverified assessments for location,
  unit type, price, availability, and required laundry. Every observation is
  retained as `agent_review`, `excluded`, or `unverified`. No crawler result is a
  confirmed affordability match because fee completeness and a requested-date
  quote are not available.
- `rexs/search.py:540` and `rexs/search.py:832` expose per-page and per-property
  coverage: requested/final URL, status, content hash, retrieval/cache metadata,
  parser version, adapters, raw/distinct/enriched counts, decision counts, and
  unfinished queue count.
- `rexs/replay.py:33` explicitly imports the older benchmark contract instead of
  passing it to the apartment-handoff validator.

## Normalized historical gates

The replay report emits each requirement with priority, value, operator, source
field, and explicit/assumed status:

- Location: preferred neighborhoods with nearby tradeoffs allowed; not a hard
  allowlist.
- Unit type: absent from the normalized benchmark client block and therefore
  unverified, not invented.
- Price: advertised base rent at or below the $2,100 total-monthly comparison is
  eligible for internal review only. Unknown total cost can never confirm fit.
- Availability: November 25, 2026 must lie inside the published lease-start
  window. “Available Now” does not override an earlier closing window.
- In-unit washer/dryer: required and supported only by scoped official evidence.
- Natural light, south-facing exposure, large windows, gym, and commute are
  ranking preferences, not hard exclusions.

## Frozen normalized-observation replay

Command:

```sh
uv run python scripts/replay_search_benchmark.py \
  /path/to/cursor-search-replay-benchmark.json \
  --strict --out /tmp/rexs-replay-report.json
```

Result:

- 191 observations imported with 191 unique unit keys.
- Decisions: 161 `exclude_price`, 7 `exclude_late`, 7
  `hold_move_in_window`, 1 `hold_laundry`, and 15 `agent_review`.
- The 15 selected keys match exactly: six Eleven40, seven 63 E Lake, Avenir
  #1401, and Uncommon #305.
- Zero missing leads, zero unexpected leads, zero decision discrepancies, and
  zero confirmed budget matches.

Historical unit counts were: Bush Temple 16, Ardus 10, Eleven40 20, Century
Tower 18, 1001 S State 21, River City 24, Saint Grand 11, 63 E Lake 22, Millie
24, 805 LaSalle 19, Leo 4, Avenir 1, and Uncommon 1.

## Verification and remaining gaps

Automated tests cover hydration JSON, visible RentCafe tables, functional query
parameters/IDs, leading-zero identifiers, fixed versus flexible price policy,
closed lease windows, preserved unknown price, scoped amenities, all listed
historical boundary cases, and the full 191-observation replay.

Raw extraction recall remains unmeasured because the supplied files contain no
frozen HTML. A reproducible extraction replay still needs main inventory and one
exact-unit fixture for 63 E Lake and Eleven40, plus Avenir/Uncommon table and
read-only leasing fixtures. A comparable fresh live crawl still needs the actual
129-URL seed list and normalized Jev output; substituting the 1,183-property
registry would test a different search population.
