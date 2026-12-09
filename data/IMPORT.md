# Property workbook import

Source: [Personal Vault Chicagoland.xlsx](source/Personal%20Vault%20Chicagoland.xlsx).
The preserved original is byte-for-byte identical to the uploaded file.

| Observation | Count |
| --- | ---: |
| Source data rows / imported property records | 1,183 / 1,183 |
| Nonempty neighborhood or municipality labels | 167 |
| Usable supplied website URLs, not yet verified online | 1,055 |
| Missing website cells / website-discovery tasks | 120 / 120 |
| Website text versus hyperlink conflicts | 8 |
| Missing addresses | 5 |
| Missing location labels | 1 |
| Rows containing preserved, unevaluated formulas | 1 |
| Duplicate name/address identity groups | 0 |

All records represent **properties/buildings**, not apartment units. Original
values and hyperlinks are retained in [property-registry.json](property-registry.json)
with source row references and the original file's SHA-256 checksum. Imports do not verify
availability, unit features, or pricing. One reviewed leasing URL correction
is applied at import for 63 E Lake. Its workbook URL uses the `www` host,
which failed Chromium certificate verification. The reviewed official
[63 E Lake leasing site](https://63elake.com/) uses the bare domain and lists
the same property address.

The supplied example's location labels prioritize 108 records: 25 Streeterville,
42 Lakeview, and 41 Lincoln Park. Eleven of those need a website found or conflicting
links reconciled. Location priority never removes the other records.

The malformed formula in `Sheet1!E165` is preserved as text and flagged; it is not
executed or accepted as a map link. In eight website conflicts, both the cell value
and hyperlink destination are preserved rather than silently choosing one.

The interface remains blurb-only. Registry properties are a research queue, not
client-ready unit recommendations.
