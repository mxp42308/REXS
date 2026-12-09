"""True Excel (.xlsx) export of ranked unit matches."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter


COLUMNS = [
    ('fit_score', 'Fit score'),
    ('tier', 'Tier'),
    ('property_name', 'Property'),
    ('unit_number', 'Unit #'),
    ('bedrooms', 'Beds'),
    ('bathrooms', 'Baths'),
    ('sqft', 'Sqft'),
    ('rent_min', 'Rent (listed)'),
    ('rent_max', 'Rent max'),
    ('effective_rent', 'Effective rent'),
    ('concession_monthly', 'Concession /mo'),
    ('price_url', 'Price source URL'),
    ('price_snippet', 'Price evidence'),
    ('price_field', 'Price field'),
    ('availability', 'Availability'),
    ('available_now', 'Available now?'),
    ('specials', 'Specials'),
    ('address', 'Address'),
    ('location_label', 'Neighborhood'),
    ('unit_url', 'Unit URL'),
    ('website_url', 'Building URL'),
    ('maps_url', 'Maps URL'),
    ('extract_source', 'Extract source'),
    ('watch', 'Watch / uncertain'),
    ('watch_reason', 'Watch reason'),
    ('rent_confidence', 'Rent confidence'),
    ('reasons', 'Why'),
]


def _available_now(avail) -> str:
    if not avail:
        return ''
    s = str(avail).casefold()
    if 'now' in s or 'immediate' in s or 'move-in ready' in s or 'move in ready' in s:
        return 'yes'
    if any(m in s for m in ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec', '/')):
        return 'future'
    return 'unknown'


def _write_cell(ws, row, col, val):
    """Scraped text that looks like a formula stays literal text. Numbers stay numbers."""
    cell = ws.cell(row, col)
    if isinstance(val, str) and val[:1] in '=+-@\t\r':
        cell.value = val
        cell.data_type = 's'
        return cell
    cell.value = val
    return cell


def matches_to_xlsx(matches) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = 'Units'
    header_font = Font(bold=True)
    for col, (_, title) in enumerate(COLUMNS, start=1):
        cell = ws.cell(1, col, title)
        cell.font = header_font
        cell.alignment = Alignment(wrap_text=True)

    for row_i, m in enumerate(matches or [], start=2):
        row = {
            **m,
            'specials': ' | '.join(m.get('specials') or []),
            'reasons': ' | '.join((m.get('reasons') or [])[:5]),
            'available_now': _available_now(m.get('availability')),
            'watch': 'yes' if m.get('watch') else '',
        }
        for col, (key, _) in enumerate(COLUMNS, start=1):
            val = row.get(key)
            if isinstance(val, bool):
                val = 'yes' if val else ''
            _write_cell(ws, row_i, col, '' if val is None else val)

    widths = [10, 10, 28, 10, 8, 8, 8, 12, 10, 12, 12, 40, 40, 14, 18, 12, 40, 36, 16, 40, 36, 36, 12, 10, 28, 10, 50]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.auto_filter.ref = f'A1:{get_column_letter(len(COLUMNS))}{max(1, len(matches or []) + 1)}'
    ws.freeze_panes = 'A2'

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
