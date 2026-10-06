'use strict';
const $ = (id) => document.getElementById(id);
const example = 'Looking for a studio or one bedroom in Streeterville, Lakeview, or Lincoln Park, with a move in date by October 15. Budget is around $2,000, with flexibility to go higher. Square footage and location are priorities. She wants a spacious room, good kitchen space and counter space, and a larger bathroom with counter space. A building with a gym, common area, workspace, and other amenities would be great, but those are not dealbreakers. An included utility package is not required. Washer and dryer in the building works for her.\n\nShe works in Evanston and currently takes the CTA Red Line, then transfers to the Purple Line, which she prefers. Stops before Wilson are of interest. She expects to drive by November, so transit access matters now, but proximity to the lake does not.';
let criteria = null;
let propertyFocus = [], nextPropertyOffset = null, propertyGeneration = 0;
const el = (tag, text, cls) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
const badge = (text, cls) => el('span', text, 'badge ' + (cls || ''));
function changed() { $('char-count').textContent = $('blurb').value.length.toLocaleString() + ' / 10,000'; criteria = null; propertyGeneration++; $('results').classList.add('hidden'); $('status').textContent = ''; }
$('blurb').addEventListener('input', changed);
$('example').addEventListener('click', () => { $('blurb').value = example; changed(); $('blurb').focus(); $('blurb').setSelectionRange(0, 0); $('blurb').scrollTop = 0; });
async function health() {
  try {
    const r = await fetch('/api/health');
    if (!r.ok) throw Error('Unavailable');
    const h = await r.json();
    $('connection').textContent = h.jev_key_configured ? 'Jev key configured' : 'Jev setup pending';
    $('connection').classList.toggle('ready', h.jev_key_configured);
  } catch { $('connection').textContent = 'Server unavailable'; }
}
health();
async function registryStatus() {
  try {
    const r = await fetch('/api/registry'); if (!r.ok) throw Error(); const d = await r.json();
    $('registry-caption').textContent = d.report.imported_property_records.toLocaleString() + ' properties in your network. Missing websites stay on the research list.';
  } catch { $('registry-caption').textContent = 'Property network unavailable. You can still create a search brief.'; }
}
registryStatus();
async function loadProperties(offset, generation) {
  const query = new URLSearchParams({ offset: String(offset), limit: '12' });
  for (const location of propertyFocus) query.append('focus', location);
  $('more-properties').disabled = true;
  try {
    const r = await fetch('/api/properties?' + query); if (!r.ok) throw Error(); const d = await r.json();
    if (generation !== propertyGeneration) return;
    $('property-summary').textContent = (propertyFocus.length ? d.focus_count.toLocaleString() + ' properties share your location labels. ' : 'No location focus specified. ') + 'All ' + d.total_retained.toLocaleString() + ' remain in the research queue; ' + d.excluded_count + ' excluded. Websites and unit availability still need verification.' + (d.unmatched_focus_labels.length ? ' No exact registry label found for: ' + d.unmatched_focus_labels.join(', ') + '.' : '');
    for (const property of d.properties) {
      const card = el('article', undefined, 'feature property'); const top = el('div', undefined, 'feature-top');
      top.append(el('span', property.name || 'Unnamed property', 'feature-title'), badge(property.priority === 'focus_location' ? 'Location focus' : property.priority === 'location_needs_review' ? 'Location pending' : 'Research queue', property.priority === 'focus_location' ? '' : 'review'));
      card.append(top, el('p', property.location_label || 'Location label missing', 'property-location'), el('p', property.address || 'Address needs verification', 'property-address'));
      if (property.website_url) {
        const link = el('a', 'Property website'); link.href = property.website_url; link.target = '_blank'; link.rel = 'noopener noreferrer'; card.append(link);
      } else card.append(el('p', property.website_candidates.length ? 'Website links conflict — verify before use.' : 'Website discovery needed', 'property-pending'));
      card.append(el('small', 'Spreadsheet row ' + property.source_row + ' · Inventory not inspected'));
      $('properties').append(card);
    }
    nextPropertyOffset = d.next_offset; $('more-properties').classList.toggle('hidden', nextPropertyOffset === null);
  } catch {
    if (generation === propertyGeneration) $('property-summary').textContent = 'The property queue could not load. Your search brief is preserved. Retry creating the brief to reload the queue.';
  } finally { if (generation === propertyGeneration) $('more-properties').disabled = false; }
}
$('more-properties').addEventListener('click', () => { if (nextPropertyOffset !== null) loadProperties(nextPropertyOffset, propertyGeneration); });
function tile(label, value, note) {
  const t = el('div', undefined, 'summary-tile');
  t.append(el('div', label, 'tile-label'), el('div', value, 'tile-value'), el('div', note, 'tile-note'));
  return t;
}
const money = (value) => value == null ? 'Not specified' : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }).format(value);
function render(c) {
  $('summary').replaceChildren(
    tile('Rent', money(c.budget.target.value), [c.budget.target.needs_review ? 'Target needs review.' : 'Monthly target.', c.budget.maximum.value == null ? 'No hard ceiling specified.' : (c.budget.maximum.needs_review ? 'Possible maximum: ' : 'Maximum: ') + money(c.budget.maximum.value), 'Basis: ' + c.budget.basis.replaceAll('_', ' ') + '.'].join(' ')),
    tile('Move-in', c.move_in.date || 'Needs review', (c.move_in.relation === 'unspecified' ? 'Timing needs clarification.' : c.move_in.relation.charAt(0).toUpperCase() + c.move_in.relation.slice(1) + ' this date.') + (c.move_in.needs_review ? ' Confirm the interpretation.' : '')),
    tile('Unit type', c.unit_options.length ? [...new Set(c.unit_options.map(u => u.bedrooms === 0 ? 'Studio' : u.bedrooms + ' bedroom' + (u.bathrooms == null ? '' : ' / ' + u.bathrooms + ' bath')))].join(' or ') : 'Not specified', c.unit_options.some(u => u.needs_review) ? 'Some options need review.' : 'Alternatives stay open.'),
    tile('Neighborhoods', c.locations.filter(l => l.role === 'desired').map(l => l.name).join(', ') || 'Needs review', 'Laundry: ' + c.laundry.replaceAll('_', ' ') + (c.laundry_needs_review ? ' — confirm.' : '.'))
  );
  const notes = [...c.review_notes];
  const unsureLocations = c.locations.filter(l => l.needs_review || l.role === 'avoid');
  if (unsureLocations.length) notes.push('Location details to check: ' + unsureLocations.map(l => l.name + ' (' + l.role + ')').join(', ') + '.');
  for (const f of c.features.filter(f => f.needs_review)) notes.push(f.description + ': confirm the priority and supporting wording.');
  $('review-notes').replaceChildren(...(notes.length ? notes : ['No additional interpretation checks flagged. Apartment facts still require research.']).map(n => el('li', n)));
  $('features').replaceChildren(...c.features.map(f => {
    const n = el('article', undefined, 'feature'); const top = el('div', undefined, 'feature-top');
    top.append(el('span', f.description, 'feature-title'), badge(f.needs_review ? f.priority + ' · review' : f.priority, f.needs_review ? 'review' : f.priority));
    n.append(top);
    if (f.evidence) n.append(el('blockquote', f.evidence.text));
    else n.append(el('blockquote', 'No supporting phrase identified. Keep this open for review.'));
    return n;
  }));
  $('requirements').replaceChildren(...c.requirements.map(r => {
    const n = el('div', undefined, 'statement');
    n.append(badge(r.topic.replaceAll('_', ' ')), document.createTextNode(' '), badge(r.priority + (r.needs_review ? ' · review' : ''), r.needs_review ? 'review' : r.priority), el('p', r.description), el('small', 'Preference weight: ' + r.weight.toFixed(2) + ' · Interpretation confidence: ' + Math.round(r.confidence * 100) + '% (not factual verification)'));
    return n;
  }));
  $('json').textContent = JSON.stringify(c, null, 2);
  $('results').classList.remove('hidden');
  propertyGeneration++; propertyFocus = c.locations.filter(l => l.role === 'desired').map(l => l.name);
  nextPropertyOffset = null; $('properties').replaceChildren(); $('more-properties').classList.add('hidden');
  $('property-summary').textContent = 'Prioritizing your property network…';
  loadProperties(0, propertyGeneration);
}
$('brief-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!$('brief-form').reportValidity()) return;
  criteria = null; $('results').classList.add('hidden');
  $('status').className = ''; $('status').textContent = 'Reading the notes and weighing the priorities with Jev…';
  $('submit').disabled = $('example').disabled = $('blurb').disabled = true;
  $('submit').textContent = 'Interpreting…';
  const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 180000);
  try {
    const r = await fetch('/api/interpret', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' }, body: JSON.stringify({ blurb: $('blurb').value }), signal: controller.signal });
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'These notes could not be interpreted. Please check their length and retry.');
    criteria = data; render(data);
    $('status').textContent = 'Your search brief is ready to review. Original notes and uncertain details are preserved.';
    $('results').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    $('status').className = 'error';
    $('status').textContent = error.name === 'AbortError' ? 'The request took too long. Your notes are still here; try again shortly.' : error.message;
  } finally {
    clearTimeout(timeout); $('submit').disabled = $('example').disabled = $('blurb').disabled = false;
    $('submit').replaceChildren(document.createTextNode('Create search brief '), el('span', '→')); health();
  }
});
$('download').addEventListener('click', () => {
  if (!criteria) return;
  const blob = new Blob([JSON.stringify(criteria, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob); const a = el('a'); a.href = url; a.download = 'rexs-search-criteria.json'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
});
