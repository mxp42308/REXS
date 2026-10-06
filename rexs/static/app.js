'use strict';
const $ = (id) => document.getElementById(id);
const example = 'Looking for a studio or one bedroom in Streeterville, Lakeview, or Lincoln Park, with a move in date by October 15. Budget is around $2,000, with flexibility to go higher. Square footage and location are priorities. She wants a spacious room, good kitchen space and counter space, and a larger bathroom with counter space. A building with a gym, common area, workspace, and other amenities would be great, but those are not dealbreakers. An included utility package is not required. Washer and dryer in the building works for her.\n\nShe works in Evanston and currently takes the CTA Red Line, then transfers to the Purple Line, which she prefers. Stops before Wilson are of interest. She expects to drive by November, so transit access matters now, but proximity to the lake does not.';
let criteria = null, searchResult = null;
let nextPropertyOffset = null, propertyGeneration = 0;
const SEARCH_BATCH_SIZE = 6;
const el = (tag, text, cls) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
const badge = (text, cls) => el('span', text, 'badge ' + (cls || ''));
function changed() { $('char-count').textContent = $('blurb').value.length.toLocaleString() + ' / 10,000'; criteria = null; searchResult = null; propertyGeneration++; $('results').classList.add('hidden'); $('status').textContent = ''; }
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
function unitCard(unit) {
  const card = el('article', undefined, 'feature property'); const top = el('div', undefined, 'feature-top');
  top.append(el('span', (unit.property_name || 'Unnamed property') + (unit.unit_number ? ' · ' + unit.unit_number : ''), 'feature-title'), badge(unit.decision === 'agent_review' ? 'Agent review' : (unit.unit_type || 'Unit')));
  const locationMatch = unit.location_match || {};
  const edgeLabel = locationMatch.type === 'nearby_edge' ? (unit.location + ' · near ' + locationMatch.requested_location + ' edge') : (locationMatch.type === 'address_in_requested_area' ? unit.location + ' · address aligns with ' + locationMatch.requested_location : unit.location);
  card.append(top, el('p', [edgeLabel, money(unit.price), unit.availability || 'Availability noted on the page'].filter(Boolean).join(' · '), 'property-location'));
  if (locationMatch.type === 'nearby_edge' || locationMatch.type === 'address_in_requested_area') card.append(el('small', locationMatch.reason));
  if (unit.address) card.append(el('p', unit.address, 'property-address'));
  if (unit.unit_url) {
    const label = unit.link_kind === 'inventory_record' ? 'Inventory / floorplan page' : 'Unit page';
    const link = el('a', label); link.href = unit.unit_url; link.target = '_blank'; link.rel = 'noopener noreferrer'; card.append(link);
  } else if (unit.website) {
    const link = el('a', 'Property website'); link.href = unit.website; link.target = '_blank'; link.rel = 'noopener noreferrer'; card.append(link);
  }
  if (unit.unit_locator && Object.keys(unit.unit_locator).length) card.append(el('small', 'Unit locator: ' + Object.entries(unit.unit_locator).map(([key, value]) => key + '=' + value).join(' · ')));
  const amenityLine = (label, items) => items && items.length ? el('p', label + ': ' + items.join(' · '), 'property-amenities') : null;
  [amenityLine('Unit', unit.unit_amenities), amenityLine('Building', unit.property_amenities), amenityLine('Standouts', unit.standouts)].filter(Boolean).forEach(line => card.append(line));
  if (unit.unknowns && unit.unknowns.length) card.append(el('small', 'Pending: ' + [...new Set(unit.unknowns)].join(' · ')));
  if (unit.secondary_notes && unit.secondary_notes.length) card.append(el('small', unit.secondary_notes[0]));
  return card;
}
async function loadSearch(offset, generation) {
  $('more-properties').disabled = true;
  try {
    const r = await fetch('/api/search', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' }, body: JSON.stringify({ criteria, offset, limit: SEARCH_BATCH_SIZE }) });
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'The website search could not finish.');
    if (generation !== propertyGeneration) return;
    if (offset === 0) searchResult = data; else searchResult = {
      ...data,
      eligible: [...(searchResult && searchResult.eligible || []), ...data.eligible],
      eligible_count: (searchResult && searchResult.eligible_count || 0) + data.eligible_count,
      unit_decisions: [...(searchResult && searchResult.unit_decisions || []), ...(data.unit_decisions || [])],
      property_coverage: [...(searchResult && searchResult.property_coverage || []), ...(data.property_coverage || [])],
      sites_searched: (searchResult && searchResult.sites_searched || 0) + (data.sites_searched || 0),
      fetch_failures: (searchResult && searchResult.fetch_failures || 0) + (data.fetch_failures || 0),
      pages_without_units: (searchResult && searchResult.pages_without_units || 0) + (data.pages_without_units || 0),
      units_seen: (searchResult && searchResult.units_seen || 0) + (data.units_seen || 0),
    };
    const count = searchResult.eligible.length;
    const searched = searchResult.sites_searched;
    const remaining = data.sites_remaining;
    const unread = (searchResult.fetch_failures ? ' ' + searchResult.fetch_failures.toLocaleString() + ' websites could not be read.' : '') + (searchResult.pages_without_units ? ' ' + searchResult.pages_without_units.toLocaleString() + ' websites had no supported unit list.' : '');
    const locationScope = data.sites_nearby_location ? ' including ' + data.sites_nearby_location.toLocaleString() + ' nearby-edge properties' : '';
    const progress = 'Searched ' + searched.toLocaleString() + ' of ' + data.sites_in_location.toLocaleString() + ' websites' + locationScope + ' · ' + remaining.toLocaleString() + ' remaining. ';
    $('property-summary').textContent = progress + count.toLocaleString() + (count === 1 ? ' agent-review lead has passed ' : ' agent-review leads have passed ') + 'the supported primary gates so far; affordability remains unconfirmed until total recurring cost and the requested-date quote are verified.' + unread;
    for (const unit of data.eligible) $('properties').append(unitCard(unit));
    nextPropertyOffset = data.next_offset;
    $('more-properties').classList.add('hidden');
    if (nextPropertyOffset !== null) {
      setTimeout(() => loadSearch(nextPropertyOffset, generation), 0);
    } else if (!searchResult.eligible.length) {
      $('properties').append(el('p', 'No agent-review lead on the opened pages has all required primary evidence.', 'property-pending'));
    }
  } catch (error) {
    if (generation === propertyGeneration) $('property-summary').textContent = error.message || 'The website search could not finish. The search brief is still here.';
  } finally { if (generation === propertyGeneration) $('more-properties').disabled = false; }
}
$('more-properties').addEventListener('click', () => { if (nextPropertyOffset !== null) loadSearch(nextPropertyOffset, propertyGeneration); });
async function startSearch(generation) {
  try {
    const r = await fetch('/api/search/plan', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' }, body: JSON.stringify({ criteria }) });
    const plan = await r.json();
    if (!r.ok) throw Error(typeof plan.detail === 'string' ? plan.detail : 'The website search could not be planned.');
    if (generation !== propertyGeneration) return;
    const nearby = plan.sites_nearby_location ? ' This includes ' + plan.sites_nearby_location.toLocaleString() + ' nearby-edge properties.' : '';
    $('property-summary').textContent = 'Searched 0 of ' + plan.sites_in_location.toLocaleString() + ' websites · ' + plan.sites_in_location.toLocaleString() + ' remaining.' + nearby + ' Starting the first batch…';
    if (plan.sites_in_location) loadSearch(0, generation);
    else $('property-summary').textContent = 'No property websites matched the interpreted location criteria.';
  } catch (error) {
    if (generation === propertyGeneration) $('property-summary').textContent = error.message || 'The website search could not be planned.';
  }
}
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
  propertyGeneration++; searchResult = null;
  nextPropertyOffset = null; $('properties').replaceChildren(); $('more-properties').classList.add('hidden');
  $('property-summary').textContent = 'Counting matching property websites…';
  startSearch(propertyGeneration);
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
  const payload = searchResult || criteria;
  const blob = new Blob([JSON.stringify(payload, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob); const a = el('a'); a.href = url; a.download = searchResult ? 'rexs-inventory-search.json' : 'rexs-search-criteria.json'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
});
