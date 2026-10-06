# Apartment research requirements

## Availability is a primary selection requirement

The research workflow must inspect current and future availability, including
units that will become available before an acceptable client lease start. Neither
a spreadsheet property listing nor a generic "available now" building banner
establishes availability for a specific unit on the requested date.

For every potential unit, capture:

- Exact property and unit identity with a public unit-specific locator.
- Current availability status and earliest supported move-in date.
- Any minimum/maximum allowed lease-start date and acceptable lease terms.
- Date-specific pricing and evidence that the requested start is allowed.
- Actual retrieval time, source, conflicts, and last recheck before handoff.

Interpret the client's timing relation correctly. "By October 15" is a deadline;
"on October 15" is an exact date. Do not silently force a deadline into an exact
date or assume the client will accept an unspecified earlier start. If an allowed
date within the client's window still needs choosing, keep the lead pending.

Decision rules:

- Include future units whose timing might fit; do not limit discovery to currently
  vacant units or a marketing page's first result.
- Retain missing dates and unresolved availability conflicts as pending checks.
- Exclude a unit when verified timing cannot fit the client's acceptable window.
- A confirmed match requires unit-specific timing support, verified date pricing,
  supported hard requirements, and comparable budget fit.
- Recheck candidate availability before presenting it as a match. Never imply an
  inventory hold or guaranteed availability.

The property registry is only the source of buildings to research. The live
research crawl now fetches deterministic HTML, follows inventory and exact-unit
links, and records unsupported or unreadable sources separately from empty
inventory. It does not render JavaScript-only widgets or make incomplete pricing
and availability evidence conclusive. A preference score cannot verify
availability. Use the existing handoff contract/validator for researched units;
if client deadline/window semantics require extending that contract, make that
change explicitly before producing confirmed matches.
