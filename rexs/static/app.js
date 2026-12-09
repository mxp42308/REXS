'use strict';
const $ = (id) => document.getElementById(id);
const example = 'Looking for a studio or one bedroom in Streeterville, Lakeview, or Lincoln Park, with a move in date by October 15. Budget is around $2,000, with flexibility to go higher. Square footage and location are priorities. She wants a spacious room, good kitchen space and counter space, and a larger bathroom with counter space. A building with a gym, common area, workspace, and other amenities would be great, but those are not dealbreakers. An included utility package is not required. Washer and dryer in the building works for her.\n\nShe works in Evanston and currently takes the CTA Red Line, then transfers to the Purple Line, which she prefers. Stops before Wilson are of interest. She expects to drive by November, so transit access matters now, but proximity to the lake does not.';

const BED_CHOICES = [0, 1, 2, 3, 4];
const BATCH = 8;
const HIT_SCORE = 75;

let criteria = null;
let scanGeneration = 0;
let scanAbort = false;
let scanBusy = false;
let accumulatedMatches = [];
let lastHitCount = 0;
let lastJobId = null;
let lastScanCoverage = null;
let activeEventSource = null;
let viewMode = { scan: 'list', results: 'list' };
const geoCache = new Map(); // address -> {lat,lng,label}|null
let liveMap = null;
let resultsMap = null;
let refineMap = null;
let mapLayers = { scan: null, results: null };
let refineNbhLayer = null;
let refineNbhByLabel = new Map(); // label -> leaflet layer
let mapConfig = null;
let mapConfigPromise = null;
let neighborhoodGeo = null;

const refineState = {
  neighborhoods: new Map(), // label -> on/off (all Chicago areas)
  fromNotes: new Set(),     // labels mentioned in the blurb
};

const el = (tag, text, cls) => {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
};

const money = (value) => value == null
  ? '?'
  : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(value);

function showScreen(name) {
  for (const s of document.querySelectorAll('.screen')) {
    s.classList.toggle('hidden', s.dataset.screen !== name);
  }
  if (name === 'scan' || name === 'results') {
    applyView(name);
    setTimeout(() => {
      const map = name === 'scan' ? liveMap : resultsMap;
      if (map) map.invalidateSize();
    }, 50);
  }
  if (name === 'refine') {
    setTimeout(() => {
      if (refineMap) refineMap.invalidateSize();
      else ensureRefineMap();
    }, 40);
  }
}

async function loadMapConfig() {
  if (mapConfig) return mapConfig;
  if (mapConfigPromise) return mapConfigPromise;
  mapConfigPromise = fetch('/api/map-config')
    .then((r) => r.json())
    .then((cfg) => {
      mapConfig = cfg;
      return cfg;
    })
    .catch(() => {
      mapConfig = {
        provider: 'osm',
        url: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        attribution: '&copy; OpenStreetMap',
        maxZoom: 19,
        dark_css: true,
      };
      return mapConfig;
    });
  return mapConfigPromise;
}

async function ensureMap(which) {
  const id = which === 'scan' ? 'live-map' : 'results-map';
  const host = $(id);
  if (!host || typeof L === 'undefined') return null;
  let map = which === 'scan' ? liveMap : resultsMap;
  if (map) return map;
  const cfg = await loadMapConfig();
  host.classList.toggle('osm-dark', !!cfg.dark_css);
  map = L.map(host, {
    zoomControl: true,
    attributionControl: true,
    scrollWheelZoom: true,
  }).setView([41.8781, -87.6298], 11);
  const layerOpts = {
    attribution: cfg.attribution || '',
    maxZoom: cfg.maxZoom || 19,
  };
  if (cfg.subdomains) layerOpts.subdomains = cfg.subdomains;
  L.tileLayer(cfg.url, layerOpts).addTo(map);
  mapLayers[which] = L.layerGroup().addTo(map);
  if (which === 'scan') liveMap = map;
  else resultsMap = map;
  return map;
}

function pinIcon(score, { watch, multi } = {}) {
  const cls = 'pin' + (watch ? ' watch' : (score < 50 ? ' miss' : ''));
  const label = multi
    ? '[' + Math.round(score) + '·' + multi + ']'
    : '[' + Math.round(score) + ']';
  return L.divIcon({
    className: cls,
    html: label,
    iconSize: [multi ? 48 : 36, 16],
    iconAnchor: [multi ? 24 : 18, 8],
  });
}

function popupHtml(m) {
  const score = Math.round(m.fit_score != null ? m.fit_score : (m.score || 0));
  const multi = (m.unit_count || 1) > 1;
  const beds = m.bedrooms == null ? '?' : (m.bedrooms === 0 ? 'studio' : m.bedrooms + 'bd');
  const rent = m.rent_min == null ? '?' : money(m.rent_min);
  const title = multi
    ? (m.property_name || 'property')
    : ((m.property_name || 'property') + (m.unit_number ? ' #' + m.unit_number : ''));
  const bits = [
    '<strong>' + escapeHtml(title) + '</strong>',
    multi ? '<span class="multi-tag">multiple units · ' + m.unit_count + '</span>' : '',
    escapeHtml([beds, rent, score + '/100', m.location_label].filter(Boolean).join(' · ')),
    escapeHtml(m.address || ''),
  ];
  if (m.price_snippet) {
    bits.push('<span class="price-ev">price: ' + escapeHtml(m.price_snippet) + '</span>');
  }
  const links = [];
  const priceHref = m.price_url || m.unit_url || m.source_url;
  if (m.rent_min != null && priceHref) {
    links.push('<a href="' + escapeAttr(priceHref) + '" target="_blank" rel="noopener noreferrer">price source</a>');
  }
  const site = m.website_url || m.unit_url || m.source_url;
  if (site && site !== priceHref) links.push('<a href="' + escapeAttr(site) + '" target="_blank" rel="noopener noreferrer">property</a>');
  else if (site && m.rent_min == null) links.push('<a href="' + escapeAttr(site) + '" target="_blank" rel="noopener noreferrer">property</a>');
  if (m.maps_url) links.push('<a href="' + escapeAttr(m.maps_url) + '" target="_blank" rel="noopener noreferrer">gmaps</a>');
  if (links.length) bits.push(links.join(' · '));
  if (m.broker_folder || m.broker_status) {
    bits.push('<span class="broker-note">' + escapeHtml(m.broker_folder || m.broker_status) + '</span>');
  }
  const specials = (m.specials || []).slice(0, 3);
  if (specials.length) bits.push('<em>specials: ' + escapeHtml(specials.join(' · ')) + '</em>');
  return bits.filter(Boolean).join('<br>');
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function escapeAttr(s) {
  return escapeHtml(s).replace(/`/g, '');
}

async function geocodeAddresses(addresses) {
  const need = [];
  for (const a of addresses) {
    if (!a || geoCache.has(a)) continue;
    need.push(a);
  }
  if (!need.length) return;
  for (let i = 0; i < need.length; i += 40) {
    const batch = need.slice(i, i + 40);
    try {
      const r = await fetch('/api/geocode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' },
        body: JSON.stringify({ addresses: batch }),
      });
      const data = await r.json();
      if (!r.ok) continue;
      const results = data.results || {};
      for (const addr of batch) {
        if (Object.prototype.hasOwnProperty.call(results, addr)) geoCache.set(addr, results[addr]);
      }
    } catch {
      // Leave the batch uncached so a later pass can retry.
    }
  }
}

function resolveCoords(m) {
  if (m.lat != null && m.lng != null) return { lat: m.lat, lng: m.lng };
  if (m.address && geoCache.get(m.address)) return geoCache.get(m.address);
  return null;
}

async function renderMap(which, matches) {
  const map = await ensureMap(which);
  if (!map || !mapLayers[which]) return;
  const filtered = matches.filter(
    (m) => isConfirmedMatch(m) && (m.fit_score ?? m.score ?? 0) >= HIT_SCORE
  );
  // One pin per property — avoid stacked unit copies.
  const rows = collapseByProperty(filtered);
  const needGeo = rows.filter((m) => (m.lat == null || m.lng == null) && m.address);
  const addrs = [...new Set(needGeo.map((m) => m.address).filter(Boolean))];
  await geocodeAddresses(addrs);
  mapLayers[which].clearLayers();
  const bounds = [];
  for (const m of rows) {
    const g = resolveCoords(m);
    if (!g) continue;
    const score = m.fit_score ?? m.score ?? 0;
    const multi = (m.unit_count || 1) > 1 ? m.unit_count : 0;
    const marker = L.marker([g.lat, g.lng], {
      icon: pinIcon(score, { watch: !!m.watch, multi }),
    });
    marker.bindPopup(popupHtml(m));
    mapLayers[which].addLayer(marker);
    bounds.push([g.lat, g.lng]);
  }
  if (bounds.length) {
    map.fitBounds(bounds, { padding: [28, 28], maxZoom: 14 });
  } else {
    map.setView([41.8781, -87.6298], 11);
  }
  setTimeout(() => map.invalidateSize(), 30);
}

function applyView(which) {
  const mode = viewMode[which] || 'list';
  const listId = which === 'scan' ? 'live-hits' : 'matches';
  const mapId = which === 'scan' ? 'live-map' : 'results-map';
  $(listId).classList.toggle('hidden', mode !== 'list');
  $(mapId).classList.toggle('hidden', mode !== 'map');
  for (const btn of document.querySelectorAll('.view-toggle[data-for="' + which + '"] .view-btn')) {
    btn.setAttribute('aria-pressed', btn.dataset.view === mode ? 'true' : 'false');
  }
  if (mode === 'map') {
    renderMap(which, accumulatedMatches);
  }
}

for (const toggle of document.querySelectorAll('.view-toggle')) {
  toggle.addEventListener('click', (event) => {
    const btn = event.target.closest('.view-btn');
    if (!btn) return;
    const which = toggle.dataset.for;
    viewMode[which] = btn.dataset.view;
    applyView(which);
  });
}

function stubEvidence(text) {
  const t = String(text || 'refine');
  return { text: t, start: 0, end: Math.max(t.length, 1) };
}

function selectedNeighborhoods() {
  const out = [];
  for (const [label, on] of refineState.neighborhoods) if (on) out.push(label);
  return out;
}

function updateRefineCount() {
  const n = selectedNeighborhoods().length;
  $('run-search').disabled = n === 0 || scanBusy;
  $('refine-count').textContent = n === 0
    ? 'enable a neighborhood'
    : n + ' area' + (n === 1 ? '' : 's') + ' shortlisted';
  const hint = $('refine-map-hint');
  if (hint) {
    hint.textContent = n
      ? n + ' shortlisted · only these websites will be scraped'
      : 'click neighborhoods on the map to shortlist · nothing scrapes until one is on';
  }
}

function setNeighborhoodEnabled(label, on, { silent } = {}) {
  if (!refineState.neighborhoods.has(label)) return;
  refineState.neighborhoods.set(label, !!on);
  const layer = refineNbhByLabel.get(label);
  if (layer) styleNbhLayer(layer, !!on);
  for (const chip of document.querySelectorAll('#refine-neighborhoods .toggle')) {
    if (chip.dataset.label !== label) continue;
    chip.setAttribute('aria-pressed', on ? 'true' : 'false');
    chip.classList.toggle('from-notes', refineState.fromNotes.has(label) && !!on);
  }
  renderSelectedChips();
  if (!silent) updateRefineCount();
}

function toggleNeighborhood(label) {
  setNeighborhoodEnabled(label, !refineState.neighborhoods.get(label));
}

function styleNbhLayer(layer, on) {
  layer.setStyle({
    className: on ? 'nbh-on' : 'nbh-off',
    fillColor: on ? '#88ff88' : '#555555',
    fillOpacity: on ? 0.42 : 0.12,
    color: on ? '#88ff88' : '#777777',
    weight: on ? 1.6 : 1,
  });
}

function renderSelectedChips() {
  const host = $('refine-selected');
  if (!host) return;
  host.replaceChildren();
  const selected = selectedNeighborhoods();
  if (!selected.length) {
    host.append(el('span', 'none shortlisted yet', 'meta'));
    return;
  }
  for (const label of selected) {
    const btn = el('button', label + ' ×', 'toggle');
    btn.type = 'button';
    btn.setAttribute('aria-pressed', 'true');
    if (refineState.fromNotes.has(label)) btn.classList.add('from-notes');
    btn.addEventListener('click', () => setNeighborhoodEnabled(label, false));
    host.append(btn);
  }
}

function makeToggle(label, pressed, onToggle) {
  const btn = el('button', label, 'toggle');
  btn.type = 'button';
  btn.dataset.label = label;
  btn.setAttribute('aria-pressed', pressed ? 'true' : 'false');
  if (pressed && refineState.fromNotes.has(label)) btn.classList.add('from-notes');
  btn.addEventListener('click', () => {
    const next = btn.getAttribute('aria-pressed') !== 'true';
    onToggle(next);
  });
  return btn;
}

async function loadNeighborhoodGeo() {
  if (neighborhoodGeo) return neighborhoodGeo;
  const r = await fetch('/api/neighborhood-map');
  if (!r.ok) throw Error('neighborhood map unavailable');
  neighborhoodGeo = await r.json();
  return neighborhoodGeo;
}

async function ensureRefineMap() {
  const host = $('refine-map');
  if (!host || typeof L === 'undefined') return null;
  if (refineMap) {
    refineMap.invalidateSize();
    return refineMap;
  }
  const cfg = await loadMapConfig();
  host.classList.toggle('osm-dark', !!cfg.dark_css);
  refineMap = L.map(host, {
    zoomControl: true,
    attributionControl: true,
    scrollWheelZoom: true,
  }).setView([41.89, -87.65], 11);
  const layerOpts = { attribution: cfg.attribution || '', maxZoom: cfg.maxZoom || 19 };
  if (cfg.subdomains) layerOpts.subdomains = cfg.subdomains;
  L.tileLayer(cfg.url, layerOpts).addTo(refineMap);
  return refineMap;
}

async function renderRefineMap() {
  const map = await ensureRefineMap();
  if (!map) return;
  let geo;
  try {
    geo = await loadNeighborhoodGeo();
  } catch {
    return;
  }
  if (refineNbhLayer) {
    map.removeLayer(refineNbhLayer);
  }
  refineNbhByLabel = new Map();
  refineNbhLayer = L.geoJSON(geo, {
    style: (feat) => {
      const on = !!refineState.neighborhoods.get(feat.properties.label);
      return {
        fillColor: on ? '#88ff88' : '#555555',
        fillOpacity: on ? 0.42 : 0.12,
        color: on ? '#88ff88' : '#777777',
        weight: on ? 1.6 : 1,
      };
    },
    onEachFeature: (feat, layer) => {
      const label = feat.properties.label;
      refineNbhByLabel.set(label, layer);
      layer.bindTooltip(label, { sticky: true, direction: 'top', opacity: 0.9 });
      layer.on('click', () => toggleNeighborhood(label));
      layer.on('mouseover', () => layer.setStyle({ weight: 2.4, color: '#e8e8e8' }));
      layer.on('mouseout', () => styleNbhLayer(layer, !!refineState.neighborhoods.get(label)));
    },
  }).addTo(map);

  const onLayers = [];
  for (const [label, on] of refineState.neighborhoods) {
    if (!on) continue;
    const layer = refineNbhByLabel.get(label);
    if (layer) onLayers.push(layer);
  }
  if (onLayers.length) {
    const group = L.featureGroup(onLayers);
    map.fitBounds(group.getBounds(), { padding: [24, 24], maxZoom: 12 });
  } else {
    map.setView([41.89, -87.65], 11);
  }
  setTimeout(() => map.invalidateSize(), 30);
}

function fillNeighborhoodToggles(selected, allLabels) {
  const selectedSet = new Set(selected || []);
  refineState.fromNotes = selectedSet;
  const labels = (allLabels && allLabels.length) ? allLabels : [...selectedSet];
  refineState.neighborhoods = new Map(labels.map((l) => [l, selectedSet.has(l)]));
  const host = $('refine-neighborhoods');
  host.replaceChildren();
  if (!labels.length) {
    host.append(el('span', 'no chicago areas available', 'meta'));
  } else {
    for (const label of labels) {
      host.append(makeToggle(label, selectedSet.has(label), (on) => setNeighborhoodEnabled(label, on)));
    }
  }
  renderSelectedChips();
  updateRefineCount();
  renderRefineMap();
}

function fillBedToggles(c) {
  const active = new Set((c.unit_options || []).map((u) => u.bedrooms));
  const host = $('refine-beds');
  host.replaceChildren();
  for (const beds of BED_CHOICES) {
    const label = beds === 0 ? 'studio' : String(beds);
    host.append(makeToggle(label, active.has(beds), () => {}));
  }
}

async function loadNearby(focus) {
  try {
    const query = new URLSearchParams();
    for (const f of focus || []) query.append('focus', f);
    const r = await fetch('/api/location-options?' + query);
    if (!r.ok) throw Error();
    const d = await r.json();
    const selected = (d.selected && d.selected.length) ? d.selected : (focus || []);
    const all = d.all_labels || [];
    fillNeighborhoodToggles(selected, all);
  } catch {
    fillNeighborhoodToggles(focus || [], focus || []);
  }
}

function populateRefineForm(c) {
  $('refine-target').value = c.budget?.target?.value != null ? c.budget.target.value : '';
  $('refine-maximum').value = c.budget?.maximum?.value != null ? c.budget.maximum.value : '';
  $('refine-flexibility').value = c.budget?.flexibility || 'unspecified';
  $('refine-move-date').value = c.move_in?.date || '';
  $('refine-move-relation').value = c.move_in?.relation || 'unspecified';
  $('refine-laundry').value = c.laundry || 'unspecified';
  fillBedToggles(c);
  const desired = (c.locations || []).filter((l) => l.role === 'desired').map((l) => l.name);
  fillNeighborhoodToggles(desired, []);
  loadNearby(desired);
}

function activeBeds() {
  return [...$('refine-beds').querySelectorAll('.toggle')]
    .filter((b) => b.getAttribute('aria-pressed') === 'true')
    .map((b) => {
      const t = b.textContent.trim();
      return t === 'studio' ? 0 : parseInt(t, 10);
    })
    .filter((n) => !Number.isNaN(n));
}

function numOrNull(id) {
  const raw = $(id).value.trim();
  if (!raw) return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

function applyCriteriaFromRefine(base) {
  const c = structuredClone(base);
  const target = numOrNull('refine-target');
  const maximum = numOrNull('refine-maximum');
  c.budget = c.budget || {};
  c.budget.target = { ...(c.budget.target || {}), value: target, needs_review: false, confidence: target == null ? 0 : 1 };
  c.budget.maximum = { ...(c.budget.maximum || {}), value: maximum, needs_review: false, confidence: maximum == null ? 0 : 1 };
  c.budget.flexibility = $('refine-flexibility').value || 'unspecified';
  c.budget.flexibility_needs_review = false;
  c.move_in = c.move_in || {};
  c.move_in.date = $('refine-move-date').value || null;
  c.move_in.relation = $('refine-move-relation').value || 'unspecified';
  c.move_in.needs_review = false;
  c.laundry = $('refine-laundry').value || 'unspecified';
  c.laundry_needs_review = false;

  const beds = activeBeds();
  const priorByBed = new Map((base.unit_options || []).map((u) => [u.bedrooms, u]));
  if (beds.length) {
    c.unit_options = beds.map((bedrooms) => {
      if (priorByBed.has(bedrooms)) return structuredClone(priorByBed.get(bedrooms));
      const label = bedrooms === 0 ? 'studio' : bedrooms + ' bedroom';
      return { bedrooms, bathrooms: null, evidence: stubEvidence(label), confidence: 1, needs_review: false };
    });
  } else {
    c.unit_options = [];
  }

  const enabled = selectedNeighborhoods();
  const priorLoc = new Map((base.locations || []).map((l) => [l.name, l]));
  const kept = (base.locations || []).filter((l) => l.role !== 'desired');
  const desired = enabled.map((name) => {
    if (priorLoc.has(name) && priorLoc.get(name).role === 'desired') {
      return { ...structuredClone(priorLoc.get(name)), role: 'desired', needs_review: false };
    }
    return { name, role: 'desired', evidence: stubEvidence(name), confidence: 1, needs_review: false };
  });
  c.locations = [...desired, ...kept];
  return c;
}

async function health() {
  try {
    const r = await fetch('/api/health');
    if (!r.ok) throw Error();
    const h = await r.json();
    const scrapeReady = !!(h.inventory_ready ?? (h.scraper_configured || h.tinyfish_configured));
    const backend = h.inventory_backend || 'local';
    const parts = [
      h.jev_key_configured ? 'jev ok' : 'jev?',
      scrapeReady ? (backend === 'local' ? 'scraper ok' : 'tinyfish ok') : 'scraper?',
      h.carto_configured ? 'map ok' : 'map osm',
    ];
    $('connection').textContent = parts.join(' · ');
    $('connection').classList.toggle('ready', !!(h.jev_key_configured && scrapeReady));
  } catch {
    $('connection').textContent = 'offline';
    $('connection').classList.remove('ready');
  }
}
health();
loadMapConfig();

$('blurb').addEventListener('input', () => {
  $('char-count').textContent = $('blurb').value.length + '/10000';
  $('status').textContent = '';
  $('status').className = 'msg';
});

$('example').addEventListener('click', () => {
  $('blurb').value = example;
  $('char-count').textContent = example.length + '/10000';
  $('blurb').focus();
});

function asciiBar(done, total, width = 28) {
  if (!total) return '[' + ' '.repeat(width) + ']   ?';
  const ratio = Math.min(1, Math.max(0, done / total));
  const filled = Math.round(ratio * width);
  const pct = Math.round(ratio * 100);
  return '[' + '#'.repeat(filled) + '-'.repeat(width - filled) + '] ' + pct + '%';
}

function propertyKey(m) {
  return m.property_id || m.website_url || m.address || m.property_name || matchKey(m);
}

function collapseByProperty(matches) {
  const byProp = new Map();
  for (const m of matches || []) {
    const key = propertyKey(m);
    const cur = byProp.get(key);
    if (!cur) {
      byProp.set(key, { ...m, unit_count: 1, units: [m] });
      continue;
    }
    cur.unit_count += 1;
    cur.units.push(m);
    const curScore = cur.fit_score ?? cur.score ?? 0;
    const nextScore = m.fit_score ?? m.score ?? 0;
    if (nextScore > curScore) {
      const count = cur.unit_count;
      const units = cur.units;
      Object.assign(cur, m);
      cur.unit_count = count;
      cur.units = units;
    }
    // The card keeps one unit's beds, rent, and price cite together.
    // Other units stay on cur.units.
    if (m.specials && m.specials.length) {
      const have = new Set((cur.specials || []).map((s) => String(s).casefold?.() || String(s).toLowerCase()));
      cur.specials = cur.specials || [];
      for (const s of m.specials) {
        const k = String(s).toLowerCase();
        if (have.has(k)) continue;
        have.add(k);
        cur.specials.push(s);
      }
    }
  }
  return [...byProp.values()].sort(
    (a, b) => (b.fit_score || b.score || 0) - (a.fit_score || a.score || 0)
      || (a.rent_min || 1e9) - (b.rent_min || 1e9)
  );
}

function isConfirmedMatch(m) {
  if (!m || m.watch) return false;
  if (m.bedrooms == null || m.rent_min == null) return false;
  if ((m.rent_confidence ?? 0) < 0.85) return false;
  if (m.price_field === 'floorplan_range') return false;
  if (m.confirmed === false) return false;
  const src = String(m.extract_source || '').toLowerCase();
  if (src === 'html_home' || src === 'watch') return false;
  // Vacant-unit signal: unit # and/or availability text from inventory.
  if (!m.unit_number && !m.availability) return false;
  if (m.confirmed === true) return true;
  return src === 'network' || src === 'html_availability' || src === 'html' || src === 'memory' || src === 'cache';
}

function hitCount(matches) {
  return collapseByProperty(matches.filter((m) => isConfirmedMatch(m) && (m.fit_score ?? m.score ?? 0) >= HIT_SCORE)).length;
}

function matchKey(m) {
  return [m.property_id || '', m.unit_number || '', m.bedrooms ?? '', m.unit_url || m.website_url || '', m.floorplan || ''].join('|');
}

function mergeMatches(existing, incoming) {
  const map = new Map();
  for (const m of existing) map.set(matchKey(m), m);
  for (const m of incoming) map.set(matchKey(m), m);
  return [...map.values()].sort((a, b) => (b.fit_score || b.score || 0) - (a.fit_score || a.score || 0) || (a.rent_min || 1e9) - (b.rent_min || 1e9));
}

function hitsOnly(matches) {
  return collapseByProperty(
    matches.filter((m) => isConfirmedMatch(m) && (m.fit_score ?? m.score ?? 0) >= HIT_SCORE)
  );
}

function linkEl(label, href) {
  if (!href) return null;
  const a = el('a', label);
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}

function renderMatchCards(matches, host, { emptyText, hitsOnly: onlyHits } = {}) {
  const target = host || $('matches');
  const rows = onlyHits ? hitsOnly(matches) : collapseByProperty(matches);
  target.replaceChildren();
  if (!rows.length) {
    if (emptyText) target.append(el('div', emptyText, 'empty'));
    return;
  }
  for (const m of rows) {
    const score = Math.round(m.fit_score != null ? m.fit_score : (m.score || 0));
    const multi = (m.unit_count || 1) > 1;
    const beds = m.bedrooms == null ? '?' : (m.bedrooms === 0 ? 'studio' : m.bedrooms + 'bd');
    const baths = m.bathrooms != null ? m.bathrooms + 'ba' : null;
    const rent = m.rent_min == null
      ? 'price ?'
      : (m.rent_max && m.rent_max !== m.rent_min ? money(m.rent_min) + '–' + money(m.rent_max) : money(m.rent_min));
    const card = el('article', undefined, 'card' + (m.watch ? ' watch' : '') + (multi ? ' multi' : ''));
    const cap = el('div', undefined, 'cap');
    const badgeLabel = m.watch
      ? 'WATCH'
      : (m.is_hard_hit ? 'HARD' : (score >= HIT_SCORE ? 'HIT' : (score < 50 ? 'MISS' : 'OK')));
    const badge = (window.RexsFX && RexsFX.pixelBadge)
      ? RexsFX.pixelBadge(badgeLabel + ' ' + score, { hard: !!m.is_hard_hit, miss: !m.watch && score < 50, watch: !!m.watch })
      : el('span', score + '/100', 'score' + (m.watch ? ' watch' : ''));
    if (m.watch && badge.classList) badge.classList.add('watch');
    const capRight = el('div', undefined, 'cap-right');
    if (multi) {
      const multiBadge = el('span', 'multiple units', 'multi-badge');
      multiBadge.title = m.unit_count + ' units at this property';
      capRight.append(multiBadge);
    }
    capRight.append(badge);
    cap.append(el('span', m.watch ? '+-- watch --+' : (multi ? '+-- property --+' : '+-- unit --+')), capRight);
    const body = el('div', undefined, 'body');
    const rentConf = m.rent_confidence;
    const eff = m.effective_rent != null && m.effective_rent !== m.rent_min
      ? 'eff ' + money(m.effective_rent)
      : null;
    const rentNote = rent === 'price ?'
      ? 'rent unknown'
      : (rentConf != null && rentConf < 0.7 ? rent + '  ·  rent unsure' : rent);
    const name = multi
      ? (m.property_name || 'property')
      : ((m.property_name || 'property') + (m.unit_number ? '  #' + m.unit_number : ''));
    const detailBits = multi
      ? [m.unit_count + ' units', rentNote, m.availability || null]
      : [beds, baths, rentNote, eff, m.sqft ? m.sqft + ' sf' : null, m.availability || null];
    if (m.units.some(unit => unit.stale)) {
      detailBits.push(multi ? 'includes stale inventory' : 'stale inventory');
    }
    if (m.units.some(unit => unit.snapshot_complete === false)) {
      detailBits.push('availability not fully verified');
    }
    body.append(
      el('div', name, 'name'),
      el('div', detailBits.filter(Boolean).join('  ·  '), 'detail'),
      el('div', [m.address, m.location_label, multi ? null : m.floorplan].filter(Boolean).join('  ·  ') || 'address pending', 'addr')
    );
    if (m.broker_status || m.broker_folder) {
      const brokerLabel = ({
        works_with_brokers: 'works with brokers',
        does_not_pay: 'does not pay (confirm)',
        flats_partial: 'flats · some brokers',
        group_fox: 'group fox (confirm %)',
        horizon: 'horizon (confirm %)',
        mac: 'mac',
        unconfirmed: 'broker status unconfirmed',
      })[m.broker_status] || m.broker_folder || m.broker_status;
      body.append(el('div', 'map · ' + brokerLabel, 'broker-note'));
    }
    if (m.watch && m.watch_reason) {
      body.append(el('div', m.watch_reason, 'why'));
    }
    const links = el('div', undefined, 'links');
    const priceHref = m.price_url || m.unit_url || m.source_url;
    const priceLink = (m.rent_min != null) ? linkEl('price source', priceHref) : null;
    if (priceLink) {
      if (m.price_snippet) priceLink.title = m.price_snippet;
      priceLink.classList.add('price-source');
      links.append(priceLink);
    }
    const siteHref = m.website_url || m.unit_url || m.source_url;
    const siteLink = linkEl(multi ? 'property page' : 'unit page', siteHref);
    const mapsLink = linkEl('maps', m.maps_url);
    for (const a of [siteLink, mapsLink]) if (a) links.append(a);
    if (m.address) {
      const parking = el('a', 'parking map');
      parking.href = '/static/parking.html#' + new URLSearchParams({address: m.address});
      parking.target = 'rexs-parking';
      links.append(parking);
    }
    if (links.childNodes.length) body.append(links);
    if (m.price_snippet && m.rent_min != null) {
      const cite = el('div', '› ' + m.price_snippet, 'price-cite');
      body.append(cite);
    }
    const specials = (m.specials || []).filter(Boolean);
    if (specials.length) {
      const box = el('div', undefined, 'specials');
      box.append(el('div', 'rastreo · specials', 'specials-label'));
      for (const s of specials.slice(0, 4)) box.append(el('div', '› ' + s, 'specials-item'));
      body.append(box);
    } else {
      body.append(el('div', 'rastreo · no specials detected on scraped pages', 'specials muted'));
    }
    if ((m.reasons || []).length) body.append(el('div', m.reasons.slice(0, 3).join(' '), 'why'));
    card.append(cap, body);
    target.append(card);
  }
}

function updateProgress(looked, total, matches) {
  $('progress-bar').textContent = asciiBar(looked, total);
  if (total == null) {
    $('progress-line').textContent = 'shortlisting websites…';
  } else {
    $('progress-line').textContent = 'looked at ' + looked + ' of a shortlisted ' + total + ' websites.';
  }
  const hits = hitCount(matches);
  $('progress-hits').textContent = hits + ' propert' + (hits === 1 ? 'y' : 'ies') + ' hit the spot so far.';
  $('live-hint').textContent = hits ? hits + ' live' : 'hits appear here as they land';
  if (hits > lastHitCount && window.RexsFX) {
    const newest = hitsOnly(matches)[0];
    RexsFX.impact(newest && newest.is_hard_hit ? 'hard' : 'hit');
  }
  lastHitCount = hits;
  renderMatchCards(matches, $('live-hits'), {
    hitsOnly: true,
    emptyText: looked ? 'still hunting — nothing strong enough yet' : null,
  });
  if (viewMode.scan === 'map') renderMap('scan', matches);
}

function closeEventSource() {
  if (activeEventSource) {
    try { activeEventSource.close(); } catch (_) { /* ignore */ }
    activeEventSource = null;
  }
}

function renderResultsCriteria(c) {
  const options = (c.unit_options || []).map(({ bedrooms, bathrooms }) => {
    const beds = bedrooms === 0 ? 'Studio' : bedrooms + ' bed';
    return bathrooms == null ? beds : beds + ' / ' + bathrooms + ' bath';
  });
  const locations = (c.locations || []).filter(location => location.role === 'desired')
    .map(location => location.name);
  const budget = [];
  if (c.budget?.target?.value != null) budget.push(money(c.budget.target.value) + ' target');
  if (c.budget?.maximum?.value != null) budget.push(money(c.budget.maximum.value) + ' max');

  let moveIn = '';
  if (c.move_in?.date) {
    const date = new Date(c.move_in.date + 'T00:00:00Z');
    const label = Number.isNaN(date.valueOf()) ? c.move_in.date :
      new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'UTC' }).format(date);
    const relation = { on: '', by: 'by ', from: 'from ', flexible: 'around ' }[c.move_in.relation] || '';
    moveIn = 'Move in ' + relation + label;
  } else if (c.move_in?.relation === 'flexible') {
    moveIn = 'Flexible move-in';
  }

  const laundry = {
    in_unit_required: 'In-unit laundry required',
    in_unit_preferred: 'In-unit laundry preferred',
    shared_acceptable: 'Shared laundry OK',
  }[c.laundry];
  const summary = [options.join(', '), budget.join(' / '), locations.join(', '), moveIn, laundry];
  $('results-criteria').textContent = summary.filter(Boolean).join(' · ') || 'No filters specified';

  const avoid = (c.locations || []).filter(location => location.role === 'avoid').map(location => location.name);
  const preferences = [...new Set([...(c.requirements || []), ...(c.features || [])]
    .map(item => item.description?.trim()).filter(Boolean))];
  const notes = [c.original_blurb, avoid.length ? 'Avoid ' + avoid.join(', ') : '', preferences.join(' · ')]
    .filter(Boolean);
  $('results-brief-content').replaceChildren(...notes.map(note => el('p', note)));
  const details = $('results-brief');
  details.open = false;
  details.classList.toggle('hidden', !notes.length);
}


async function runFullScan(c, generation) {
  scanBusy = true;
  scanAbort = false;
  accumulatedMatches = [];
  lastHitCount = 0;
  lastJobId = null;
  lastScanCoverage = null;
  closeEventSource();
  showScreen('scan');
  $('live-hits').replaceChildren();
  $('progress-line').className = 'msg';
  if (window.RexsFX) RexsFX.impact('hit');
  updateProgress(0, null, []);
  $('stop-scan').disabled = false;
  $('run-search').disabled = true;

  let total = null;
  let looked = 0;
  let failed = false;
  let scanCoverage = null;

  try {
    const r = await fetch('/api/scan-jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' },
      body: JSON.stringify({ criteria: c }),
    });
    const start = await r.json();
    if (!r.ok) throw Error(typeof start.detail === 'string' ? start.detail : 'scan failed');
    lastJobId = start.job_id;
    total = start.total ?? null;
    updateProgress(0, total, []);

    await new Promise((resolve, reject) => {
      const es = new EventSource('/api/scan-jobs/' + encodeURIComponent(start.job_id) + '/events');
      activeEventSource = es;
      es.onmessage = (msg) => {
        if (generation !== scanGeneration) {
          es.close();
          resolve();
          return;
        }
        let ev;
        try { ev = JSON.parse(msg.data); } catch (_) { return; }
        if (ev.type === 'started') {
          total = ev.total ?? total;
          updateProgress(0, total, accumulatedMatches);
        } else if (ev.type === 'matches' || ev.type === 'progress' || ev.type === 'property') {
          looked = ev.looked ?? looked;
          total = ev.total ?? total;
          if (ev.matches && ev.matches.length) {
            accumulatedMatches = mergeMatches(accumulatedMatches, ev.matches);
          }
          updateProgress(looked, total || looked, accumulatedMatches);
          if (ev.type === 'property' && ev.inventory_state) {
            const message = ev.verified_empty ? 'verified zero available units' : {
              blocked: 'source blocked',
              rate_limited: ev.retry_at
                ? 'rate limited, retry after ' + new Date(ev.retry_at * 1000).toLocaleTimeString()
                : 'source rate limited',
              failed: 'availability could not be verified',
              unverified: 'availability could not be fully verified',
            }[ev.inventory_state];
            if (message) $('progress-line').textContent = (ev.name || 'Property') + ' · ' + message;
          }
          if (ev.waiting && (ev.current_url || (Array.isArray(ev.scanning) && ev.scanning.length))) {
            const names = Array.isArray(ev.scanning) ? ev.scanning.filter(Boolean).slice(0, 2).join(', ') : '';
            const urlBit = ev.current_url ? ' · ' + String(ev.current_url).replace(/^https?:\/\//, '').slice(0, 60) : '';
            $('progress-line').textContent =
              'on ' + (names || 'site') + urlBit + ' · checking live availability';
          }
        } else if (ev.type === 'done') {
          looked = ev.looked ?? looked;
          total = ev.total ?? total;
          if (ev.matches) accumulatedMatches = ev.matches;
          scanCoverage = ev.coverage || null;
          updateProgress(looked, total || looked, accumulatedMatches);
          es.close();
          resolve();
        } else if (ev.type === 'error') {
          scanCoverage = ev.coverage || null;
          es.close();
          reject(Error(ev.error || 'scan failed'));
        }
      };
      es.onerror = () => {
        // Browser retries EventSource; if job already finished, pull final state.
        fetch('/api/scan-jobs/' + encodeURIComponent(start.job_id))
          .then((resp) => resp.json())
          .then((job) => {
            if (!job || job.status === 'queued' || job.status === 'running') return;
            looked = job.looked ?? looked;
            total = job.total ?? total;
            if (job.matches) accumulatedMatches = job.matches;
            scanCoverage = job.coverage || null;
            updateProgress(looked, total || looked, accumulatedMatches);
            es.close();
            if (job.status === 'error') reject(Error(job.error || 'scan failed'));
            else resolve();
          })
          .catch(() => { /* keep stream */ });
      };
    });
  } catch (error) {
    failed = true;
    if (generation === scanGeneration && error.name !== 'AbortError') {
      $('progress-line').textContent = error.message || 'scan failed';
      $('progress-line').className = 'msg error';
      if (window.RexsFX) RexsFX.impact('miss');
    }
  } finally {
    closeEventSource();
    scanBusy = false;
    $('stop-scan').disabled = true;
    updateRefineCount();
  }

  if (generation !== scanGeneration) return;
  if (scanAbort) {
    $('progress-hits').textContent = hitCount(accumulatedMatches) + ' properties hit the spot (stopped early).';
  }
  renderResultsCriteria(c);
  const propsShown = collapseByProperty(accumulatedMatches).length;
  lastScanCoverage = scanCoverage;
  const inventoryOutcomes = scanCoverage?.inventory_outcomes || [];
  const blocked = inventoryOutcomes.filter(outcome => outcome.state === 'blocked');
  const rateLimited = inventoryOutcomes.filter(outcome => outcome.state === 'rate_limited').length;
  const unverified = inventoryOutcomes.filter(outcome =>
    outcome.state === 'failed' || outcome.state === 'unverified'
  ).length;
  const verifiedEmpty = inventoryOutcomes.filter(outcome => outcome.verified_empty).length;
  $('results-summary').textContent =
    'looked at ' + (total != null ? Math.min(looked, total) + '/' + total : looked) +
    ' websites · ' + hitCount(accumulatedMatches) + ' hit the spot · ' +
    propsShown + ' properties' +
    (blocked.length ? ' · ' + blocked.length + ' sources blocked' : '') +
    (rateLimited ? ' · ' + rateLimited + ' sources rate limited' : '') +
    (unverified ? ' · ' + unverified + ' with unverified availability' : '') +
    (verifiedEmpty ? ' · ' + verifiedEmpty + ' verified empty' : '') +
    (failed ? ' · errors' : '');
  renderMatchCards(accumulatedMatches, $('matches'), {
    hitsOnly: true,
    emptyText: 'no confirmed vacant units (beds + price from availability). try different areas or open building sites manually.',
  });
  if (blocked.length) {
    const details = el('details');
    details.append(el('summary', 'Blocked properties (' + blocked.length + ')'));
    const list = el('ul');
    for (const outcome of blocked) {
      const property = outcome.property_name || outcome.property_id || 'Unknown property';
      const reasons = {
        cloudflare_challenge: 'Cloudflare challenge',
        suspected_cloudflare_challenge: 'Possible Cloudflare challenge',
        suspected_datadome_challenge: 'Possible CAPTCHA challenge',
        authentication_required: 'Authentication required',
        access_denied: 'Access denied',
      };
      const reason = reasons[outcome.blocked_reason] ||
        (outcome.blocked_status >= 400 ? 'HTTP ' + outcome.blocked_status :
          (outcome.blocked_reason || 'Reason unavailable'));
      const label = outcome.blocked_deferred ? 'Deferred after ' + reason : reason;
      const item = el('li', property + ' · ' + label);
      const url = outcome.blocked_origin_url || outcome.blocked_url;
      if (url) item.append(' · ' + url);
      list.append(item);
    }
    details.append(list);
    $('matches').append(details);
  }
  if (inventoryOutcomes.length) {
    const report = el('details');
    report.append(el('summary', 'Property-by-property scan report (' + inventoryOutcomes.length + ')'));
    const list = el('ul');
    const outcomes = {
      live_matches: 'Units passed filters',
      filtered_out: 'Units found, none passed filters',
      verified_empty: 'Verified no availability',
      unverified: 'Availability could not be verified',
      timed_out: 'Timed out',
      blocked: 'Source blocked',
      rate_limited: 'Rate limited',
      failed: 'Source could not be read',
      not_attempted: 'Not attempted',
      interrupted: 'Scan stopped before this property finished',
    };
    for (const outcome of [...inventoryOutcomes].sort((a, b) =>
      (a.property_name || '').localeCompare(b.property_name || '')
    )) {
      const name = outcome.property_name || outcome.property_id || 'Unknown property';
      const label = outcomes[outcome.outcome || outcome.state] || 'Outcome unavailable';
      const pages = outcome.pages_attempted == null ? '' : ' · ' + outcome.pages_readable + '/' +
        outcome.pages_attempted + ' pages read';
      const partial = outcome.observed_unit_count && !outcome.snapshot_complete ? ' · partial inventory' : '';
      const summary = name + ' · ' + label + pages + partial;
      const evidence = outcome.pages || [];
      const units = outcome.observed_units || [];
      const errors = outcome.fetch_errors || [];
      if (!evidence.length && !units.length && !errors.length) {
        list.append(el('li', summary));
        continue;
      }
      const item = el('li');
      const trace = el('details');
      trace.append(el('summary', summary));
      const checks = el('ul');
      for (const page of evidence) {
        const stage = (page.stage || 'page').replaceAll('_', ' ');
        const status = page.deferred ? 'deferred' : (page.status ? 'HTTP ' + page.status : '');
        checks.append(el('li', [stage, status, page.final_url || page.url].filter(Boolean).join(' · ')));
      }
      for (const unit of units) {
        const number = unit.unit_number ? 'Unit ' + unit.unit_number : 'Unit number unavailable';
        checks.append(el('li', [number, money(unit.rent_min), unit.availability, unit.price_url || unit.source_url]
          .filter(Boolean).join(' · ')));
      }
      for (const error of errors) {
        checks.append(el('li', [error.error, error.url].filter(Boolean).join(' · ')));
      }
      trace.append(checks);
      item.append(trace);
      list.append(item);
    }
    report.append(list);
    $('matches').append(report);
  }
  showScreen('results');
  // Always seed the results map so toggling map never loses units/scores.
  renderMap('results', hitsOnly(accumulatedMatches));
  if (viewMode.results !== 'map') {
    // Keep list visible; map is pre-warmed underneath.
  }
}

$('brief-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!$('brief-form').reportValidity()) return;
  $('status').className = 'msg';
  $('status').textContent = 'reading notes…';
  $('submit').disabled = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 180000);
  try {
    const r = await fetch('/api/interpret', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' },
      body: JSON.stringify({ blurb: $('blurb').value }),
      signal: controller.signal,
    });
    const data = await r.json();
    if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'interpret failed');
    criteria = data;
    populateRefineForm(data);
    $('status').textContent = '';
    showScreen('refine');
  } catch (error) {
    $('status').className = 'msg error';
    $('status').textContent = error.name === 'AbortError' ? 'timed out' : (error.message || 'failed');
    if (window.RexsFX) RexsFX.impact('miss');
  } finally {
    clearTimeout(timeout);
    $('submit').disabled = false;
    health();
  }
});

$('run-search').addEventListener('click', () => {
  if (!criteria || scanBusy) return;
  const refined = applyCriteriaFromRefine(criteria);
  criteria = refined;
  scanGeneration += 1;
  runFullScan(refined, scanGeneration);
});

$('stop-scan').addEventListener('click', () => {
  scanAbort = true;
  $('progress-line').textContent = 'stopping…';
  if (lastJobId) {
    fetch('/api/scan-jobs/' + encodeURIComponent(lastJobId) + '/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' },
      body: '{}',
    }).catch(() => {});
  }
});

$('back-input').addEventListener('click', () => {
  scanGeneration += 1;
  scanAbort = true;
  showScreen('input');
});

$('back-refine').addEventListener('click', () => {
  showScreen('refine');
});

$('again').addEventListener('click', () => {
  scanGeneration += 1;
  scanAbort = true;
  criteria = null;
  accumulatedMatches = [];
  $('blurb').value = '';
  $('char-count').textContent = '0/10000';
  $('status').textContent = '';
  showScreen('input');
});

$('download').addEventListener('click', () => {
  if (!criteria) return;
  const payload = {
    criteria, matches: accumulatedMatches, job_id: lastJobId, scan_report: lastScanCoverage,
    blocked_properties: (lastScanCoverage?.inventory_outcomes || []).filter(outcome => outcome.state === 'blocked'),
  };
  const blob = new Blob([JSON.stringify(payload, null, 2) + '\n'], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = el('a');
  a.href = url;
  a.download = 'rexs.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

$('download-xlsx').addEventListener('click', async () => {
  if (!accumulatedMatches.length) return;
  $('download-xlsx').disabled = true;
  try {
    if (lastJobId) {
      const a = el('a');
      a.href = '/api/scan-jobs/' + encodeURIComponent(lastJobId) + '/export.xlsx';
      a.download = 'rexs-units.xlsx';
      a.click();
      return;
    }
    const r = await fetch('/api/export-xlsx', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-REXS-Client': 'brief-ui' },
      body: JSON.stringify({ matches: accumulatedMatches }),
    });
    if (!r.ok) {
      const data = await r.json().catch(() => ({}));
      throw Error(typeof data.detail === 'string' ? data.detail : 'excel export failed');
    }
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = el('a');
    a.href = url;
    a.download = 'rexs-units.xlsx';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    $('results-summary').textContent = (error && error.message) || 'excel export failed';
  } finally {
    $('download-xlsx').disabled = false;
  }
});
