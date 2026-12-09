# REXS live inventory validation

**Live-scrape validation: blocked.** REXS runs only on localhost inside the
restricted coding workspace. There is no live deployment or separate container
to connect. The observations below are from the attached macOS ARM workspace.
The app can bind to localhost and still need outbound HTTPS to fetch property
inventory. Live source coverage, including configured JSON feeds, remains
unvalidated.

## Browser runtime

The lock and the installed Python package both resolve Playwright 1.63.0.
Playwright's dry run specifies Chromium revision 1243, Chrome for Testing
153.0.8010.12, and its matching headless shell. Installing that revision into a
writable directory failed with `ENOTFOUND cdn.playwright.dev`. Connectivity
probes to the Google Chrome for Testing storage host and the Microsoft
Playwright download host also failed DNS resolution. Launching through the
production scraper entry point failed because the revision-1243 headless
executable was absent. The workspace also rejected the loopback listener used
by the rendered UI inspector with `EPERM`.

## Mac Terminal preflight

The user's regular Mac Terminal installed Chromium revision 1243 and its
matching headless shell. The offline production launch passed with Chrome
153.0.8010.12. DNS and HTTPS worked for the download host (HTTP 400 at its
root) and both property home URLs (HTTP 301). These probes establish
connectivity. Live extraction and redirect destinations still need checking.

The coding session can see the installed executable but still fails DNS and
cannot launch Chromium because macOS denies its Mach port registration.
Run targeted live samples from the regular Mac Terminal:

```sh
uv run --locked python scripts/inventory_sample.py "The Sinclair" "Wolf Point East"
```

The sample logs observed unit IDs, prices, availability, errors, timing, and
whether a copy of existing inventory was preserved. Application inventory
files stay untouched. Compare the output with each property's live inventory.

## First live samples

The user's regular Mac Terminal ran the production scanner. Both runs
preserved the existing snapshot and completed with zero extracted units,
zero fetch errors, and an unverified outcome.

| Property | Last page read | Readable / attempted | Elapsed | Diagnosis |
| --- | --- | --- | --- | --- |
| The Sinclair | Event venue pricing | 2 / 2 | 3.105 s | The registry linked to a venue at 17 N Wabash. The apartment's official site identifies 1201 N La Salle, matching the registry address. |
| Wolf Point East | Floor-plan list | 2 / 2 | 4.272 s | The listing links to separate unit detail pages and has a second listing page. |

These samples exposed listing-source and extraction gaps. Neither produced an
HTTP 403, so neither validates access-denial handling. Property-specific
registry and crawling changes were removed from this pass to keep the fix in
the common scraper. Both Playwright entry points use the same denial,
challenge, and cooldown policy across registry hosts. A denial or recognized
challenge is reported as blocked. Subsequent reads on the affected hostname
are deferred through its cooldown while unrelated hosts can proceed.
Configured HTTP feeds retain their own host pacing and retry policy.

[Venue pricing](https://www.thesinclairchicago.com/pricing) ·
[Sinclair apartments](https://www.sinclairapts.com/) ·
[Wolf Point East listing](https://www.wolfpointeast.com/floor-plans) ·
[Wolf Point East A1 units](https://www.wolfpointeast.com/floor-plans/1149210/)

## Live attempts

Each row used the normal Playwright property scrape and an independent HTTPS
HEAD reachability probe with HTTPX. The application attempted zero page
navigations for each property. The elapsed times exclude report generation.
A temporary memory directory held a pre-existing sentinel snapshot per property
so that the preservation check did not modify application inventory.

| Registry source | Chromium outcome and elapsed | HTTPS probe and elapsed | Units returned / actual | Completeness checks | Prior inventory preserved |
| --- | --- | --- | --- | --- | --- |
| The Sinclair · thesinclairchicago.com | Launch failed · 0.236 s | DNS failed · 0.019 s | 0 / unknown | Unavailable | Yes, byte for byte |
| Eugenie Terrace · eugenieterrace.com | Launch failed · 0.158 s | DNS failed · 0.001 s | 0 / unknown | Unavailable | Yes, byte for byte |
| Wolf Point East · wolfpointeast.com | Launch failed · 0.160 s | DNS failed · 0.001 s | 0 / unknown | Unavailable | Yes, byte for byte |
| Wolf Point West · wolfpointwest.com | Launch failed · 0.153 s | DNS failed · 0.001 s | 0 / unknown | Unavailable | Yes, byte for byte |
| One Bennett Park · onebennettpark.com | Launch failed · 0.156 s | DNS failed · 0.001 s | 0 / unknown | Unavailable | Yes, byte for byte |
| Optima Signature · optimasignature.com | Launch failed · 0.155 s | DNS failed · 0.001 s | 0 / unknown | Unavailable | Yes, byte for byte |

These registry entries are connectivity candidates. Their source types, unit
counts and live behavior remain unclassified. A DNS failure is a transport
failure. A source block requires a response such as HTTP 403 or a recognized
challenge.

## Fixture evidence and remaining live coverage

| Scenario | Local evidence | Live acceptance evidence still needed |
| --- | --- | --- |
| Static HTML | Rendered-text fixture yielded unit 1204 at $2,450 with availability text. Result remained partial. | Compare property identity, visible unit IDs, prices and availability against the property page. |
| JavaScript inventory | Browser scans can require exact inventory XHR or fetch URLs. | Capture the required response and compare its payload and the rendered inventory, including delayed rendering. |
| External leasing provider | Mock HTTP redirect required an explicitly approved URL and matching property ID in the final feed. | Confirm the provider's property identifier and independently match the building and inventory. |
| Pagination | A browser fixture with a second page returned one partial row and preserved the old snapshot. A feed carrying unexpected pagination metadata was rejected. | Traverse every source page or cursor and compare a deduplicated inventory to provider totals. The browser path follows advertised listing pagination and relevant floor-plan links within its request and time limits. Full coverage remains unverified. |
| Explicit empty inventory | A complete empty JSON fixture replaced a prior snapshot. An incomplete empty response preserved it. | Observe an authoritative empty response or provider empty state for the intended property. Browser-only empty results remain unverified. |
| Blocked source | Mock HTTP 403 and browser challenge fixtures produced blocked outcomes. | Observe a real access denial through the authorized route and confirm that the saved snapshot and timestamp survive. |

The browser crawler reads up to eight inventory pages after the homepage,
including links to floor-plan details and explicit pagination. It can read
up to two offers pages within a 30-second property budget. Public JSON
embedded in those pages can contribute unit availability and advertised
offers. Embedded data and navigation results remain partial observations
unless an authoritative feed verifies completeness.

The UI reports blocked sources in scan progress and results totals. The
completed list also names blocked properties and includes the response code
or challenge reason when available. Cards
identify partial inventory and stale observations. Verified zero availability
has its own outcome. JavaScript syntax and source checks ran locally. The
rendered UI inspection remains pending.

## Transport decision

Configured authoritative JSON feeds use standard HTTPX over TLS. The contract
is a single complete response from an approved endpoint. Browser fingerprint
profiles add no identity, data coverage or pagination evidence to that
contract. JavaScript sources use Chromium because they need rendered browser
behavior. Neither path relies on proxy rotation to handle source denials.
A deployment with an approved egress proxy has a separate connectivity
requirement. No direct HTTP proxy or live proxy route was validated here.
The local registry had zero configured authoritative JSON feeds during this run.

## Local runtime diagnostics

Run these checks inside the same container or environment and under the same
user as the scraper. From the project root, replace the hostname with the
exact host in the failure. Start with `cdn.playwright.dev` for the observed
browser download failure. Repeat for each failing property host and any
configured download mirror or proxy hostname.

```sh
rexs_failing_host='cdn.playwright.dev'  # Replace with the exact failing hostname.
getent hosts "$rexs_failing_host"
curl -v --connect-timeout 10 --max-time 20 \
  "https://$rexs_failing_host/" -o /dev/null
```

For the Linux build, use the locked project environment to install Chromium
and its OS dependencies. If OS package installation requires privileges, run
that step in the build stage and verify Chromium launches as the scraper user.

```sh
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$PWD/.playwright-browsers}"
uv run --locked playwright install --with-deps chromium
```

Inspect the effective `PLAYWRIGHT_BROWSERS_PATH`, `HTTPS_PROXY`,
`PLAYWRIGHT_DOWNLOAD_HOST`, and `PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST` in the
build and runtime environments. The Chromium-specific download host overrides
the general download host. Use the locked Playwright installer to select the
browser build and report its expected location. Redact proxy credentials and
authorization headers from logs shared with the team.
[Playwright Python browser installation](https://playwright.dev/python/docs/browsers)

| First observed failure | Investigate |
| --- | --- |
| DNS lookup fails | Resolver settings, network restrictions, or the configured proxy hostname. |
| DNS resolves and the connection times out | Routing, firewall rules, or proxy requirements. |
| HTTPS succeeds and the browser executable is missing | Installation logs, image packaging, and the browser cache path visible to the scraper user. |
| Chromium launches and the website returns HTTP 403 | The website's access behavior and the response it returned. |
| Inventory loads and the extracted data differs | Provider adapter, parsing, and pagination. |

## Deployment gate

For this localhost-only setup, this gate tracks live scraping readiness.
A separate deployment image is not applicable.

The build entry point, `scripts/install.sh`, now installs Chromium from the
locked Playwright package. The build and server launcher share a project-local
browser cache by default. If the deployment separates build and runtime
filesystems, carry that cache into the runtime image and make it readable and
executable by the runtime user. Set the same `PLAYWRIGHT_BROWSERS_PATH` in both
phases if overriding the default.

Run the preflight under the same user and environment as the server. Pass the
selected property and approved feed URLs. It checks DNS and TLS-verified HTTPS
for the Playwright CDN and each supplied URL. It also launches Chromium through
the production scraper and renders local HTML in an offline context, even when
connectivity fails. Either failure produces a nonzero exit status. A returned HTTP code proves connectivity and is
recorded separately from source access. A 403 still requires source diagnosis.

```sh
PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$PWD/.playwright-browsers}" \
  .venv/bin/python scripts/inventory_preflight.py \
  https://thesinclairchicago.com https://wolfpointeast.com
```

| Required result | Current evidence |
| --- | --- |
| Browser installation | Locked Chromium installed successfully from regular Mac Terminal. |
| Runtime | In the attached restricted workspace, Playwright 1.63.0 matched the lock, DNS failed for the CDN and both property hosts, and the independent offline Chromium launch failed because the expected headless shell was missing. The preflight reported both failures and exited with status 1. |
| Source | Live extraction accuracy and rendered list and map states remain unverified. |

Then exercise one independently identified source for each scenario above.
Capture the source URL, transport, timestamps, returned and independently
observed unit counts, identity and per-unit comparisons, pagination evidence,
and the before/after snapshot checksum and observation timestamp. Include
verified empty and blocked results in the UI check. Live validation remains
open until these records are available.
