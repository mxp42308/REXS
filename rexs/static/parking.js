'use strict';

const byId = id => document.getElementById(id);
const storageKey = 'rexs.personalParking.v1';
const chicagoClock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const chicagoTime = milliseconds => chicagoClock.format(milliseconds).replace(' ', 'T');
function chicagoEpoch(input) {
  const utc = Date.parse(input + ':00Z');
  if (!Number.isFinite(utc)) return NaN;
  // Chicago observes UTC-5 or UTC-6. During the repeated hour use the first occurrence.
  return [5, 6].map(hours => utc + hours * 3600000).find(ms => chicagoTime(ms) === input) ?? NaN;
}

let saved = {};
try { saved = JSON.parse(localStorage.getItem(storageKey)) || {}; } catch {}
const homes = Array.isArray(saved.homes) ? saved.homes.filter(h => h && typeof h.address === 'string' && Number.isFinite(h.lat) && Number.isFinite(h.lng)) : [];
let curbs = Array.isArray(saved.curbs) ? saved.curbs.filter(c => c?.geometry?.type === 'LineString' && Array.isArray(c.geometry.coordinates) && c.properties) : [];
let current = homes.find(h => h.address === saved.selected) || homes[0];
let remote = [], requestNumber = 0, lookupNumber = 0, draft = null;
const now = Math.ceil(Date.now() / 1800000) * 1800000;
byId('arrival').value = saved.arrival || chicagoTime(now);
byId('departure').value = saved.departure || chicagoTime(now + 7200000);

const map = L.map('map').setView([41.94, -87.65], 14);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).on('tileerror', () => { byId('tile-status').textContent = 'Some street map tiles could not load. Check your connection before tracing a curb.'; }).addTo(map);
const markers = L.layerGroup().addTo(map), streets = L.layerGroup().addTo(map);
const homeIcon = L.divIcon({className: 'parking-pin', iconSize: [15, 15], iconAnchor: [7, 7]});
const freeStyle = {color: '#008358', weight: 6, opacity: .9};
const line = (points, style) => L.polyline(points.map(([lng, lat]) => [lat, lng]), style);
function save() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({homes, curbs, selected: current?.address, arrival: byId('arrival').value, departure: byId('departure').value}));
  } catch { document.querySelector('.parking-note').textContent = 'Browser storage is unavailable. This map will last for this session.'; }
}
function button(label, action, cls) {
  const element = document.createElement('button');
  element.type = 'button'; element.textContent = label; element.className = cls;
  element.addEventListener('click', action);
  return element;
}
function textElement(tag, value) {
  const node = document.createElement(tag); node.textContent = value; return node;
}
function windowTimes() {
  const arrival = chicagoEpoch(byId('arrival').value), departure = chicagoEpoch(byId('departure').value);
  if (arrival % 1800000 !== 0 || departure % 1800000 !== 0) return null;
  return departure > arrival ? {arrival, departure} : null;
}
function providerURL(home, times) {
  return 'https://www.spotangels.com/map?' + new URLSearchParams({
    lat: home.lat, lng: home.lng, spLat: home.lat, spLng: home.lng, spAddress: home.address,
    zoom: 17, product: 'parking', ...times,
  });
}
let chosenView = null;
function renderView() {
  const ready = Boolean(current && windowTimes());
  const showProvider = ready && (chosenView || (document.querySelector('#curbs li') ? 'personal' : 'provider')) === 'provider';
  byId('view-switch').hidden = !ready;
  byId('provider-view').hidden = !showProvider;
  byId('personal-view').hidden = showProvider;
  byId('show-provider').setAttribute('aria-pressed', String(showProvider));
  byId('show-personal').setAttribute('aria-pressed', String(!showProvider));
  if (showProvider) {
    const url = byId('provider').href;
    const frame = byId('provider-frame');
    if (frame.getAttribute('src') !== url) frame.src = url;
  } else {
    map.invalidateSize();
  }
}
byId('show-provider').addEventListener('click', () => { chosenView = 'provider'; renderView(); });
byId('show-personal').addEventListener('click', () => { chosenView = 'personal'; renderView(); });
function stopDrawing() {
  draft = null;
  byId('line-form').hidden = true;
  byId('start-line').hidden = false;
  byId('map').classList.remove('drawing');
  byId('line-form').reset();
}
function drawStreets() {
  streets.clearLayers();
  const list = byId('curbs'); list.replaceChildren();
  const times = windowTimes();
  if (!times) return;
  const local = curbs.filter(({properties: p}) => homes.some(h => h.address === p.home) && p.arrival <= times.arrival && p.departure >= times.departure);
  for (const feature of [...remote, ...local]) {
    const p = feature.properties;
    const label = p.street + ' · ' + p.source;
    line(feature.geometry.coordinates, freeStyle).addTo(streets).bindPopup(textElement('span', label));
    const item = document.createElement('li');
    item.append(textElement('span', label));
    if (local.includes(feature)) {
      const remove = button('Remove', () => { curbs = curbs.filter(c => c !== feature); save(); drawStreets(); }, 'text-button');
      remove.setAttribute('aria-label', 'Remove curb ' + p.street); item.append(remove);
    }
    list.append(item);
  }
  if (draft) {
    line(draft, {color:'#8d531e', weight:4, dashArray:'5 5'}).addTo(streets);
    for (const [lng, lat] of draft) L.circleMarker([lat, lng], {radius:4, color:'#8d531e'}).addTo(streets);
    byId('save-line').disabled = draft.length < 2;
    byId('undo-point').disabled = !draft.length;
  }
}
async function refreshParking() {
  const request = ++requestNumber;
  const times = windowTimes();
  stopDrawing(); remote = []; drawStreets();
  byId('window-status').textContent = times ? '' : 'Choose a Chicago time on the hour or half hour. Departure must be after arrival.';
  const ready = Boolean(current && times);
  byId('provider').hidden = !ready; byId('street-tools').hidden = !ready;
  byId('coverage').textContent = '';
  if (!ready) {
    byId('provider-frame').removeAttribute('src');
    renderView();
    return;
  }
  byId('provider').href = providerURL(current, times);
  renderView();
  byId('coverage').textContent = 'Checking free curb coverage…';
  const responses = await Promise.allSettled(homes.map(async home => {
    const params = new URLSearchParams({lat:home.lat, lng:home.lng, ...times});
    const response = await fetch('/api/parking/streets?' + params);
    if (!response.ok) throw Error('Parking data unavailable');
    return response.json();
  }));
  if (request !== requestNumber) return;
  const features = new Map();
  let available = 0;
  const failed = responses.some(result => result.status === 'rejected');
  for (const response of responses) {
    if (response.status !== 'fulfilled' || !response.value.available) continue;
    available++;
    for (const feature of response.value.features) features.set(feature.id ?? JSON.stringify(feature), feature);
  }
  remote = [...features.values()];
  byId('coverage').textContent = failed && available === 0
    ? 'The saved street data could not be loaded. You can still check the SpotAngels map.'
    : available === 0
    ? 'Use the SpotAngels map to check parking rules. Save a checked curb under My homes & marked curbs.'
    : (available < homes.length ? 'Coverage is incomplete for some addresses. ' : '') +
      (remote.length ? 'Mapped free curbs cover the full parking window.' : 'No supplied curb records cover this window. Check SpotAngels for nearby streets.');
  drawStreets(); renderView();
}
function renderHomes() {
  const list = byId('addresses'); list.replaceChildren(); markers.clearLayers();
  for (const home of homes) {
    const select = () => selectHome(home);
    L.marker([home.lat, home.lng], {icon: homeIcon, title: home.address, alt: home.address}).addTo(markers)
      .bindTooltip(textElement('span', home.address)).on('click', select);
    const item = document.createElement('li');
    const focus = button(home.address, select, '');
    focus.setAttribute('aria-pressed', String(home === current));
    const remove = button('Remove', () => {
      homes.splice(homes.indexOf(home), 1);
      if (home === current) current = homes[0];
      selectHome(current);
    }, 'text-button');
    remove.setAttribute('aria-label', 'Remove address ' + home.address);
    item.append(focus, remove); list.append(item);
  }
}
function selectHome(home) {
  chosenView = null;
  current = home;
  if (home) map.setView([home.lat, home.lng], 17);
  renderHomes(); refreshParking(); save();
}
async function addAddress(address) {
  if (!address.trim()) return;
  const attempt = ++lookupNumber;
  byId('address-status').textContent = 'Finding the building…';
  try {
    const response = await fetch('/api/parking/address?' + new URLSearchParams({address}));
    const home = await response.json();
    if (attempt !== lookupNumber) return;
    if (!response.ok) throw Error(typeof home.detail === 'string' ? home.detail : 'Address lookup failed.');
    const existing = homes.find(h => h.address === home.address);
    if (!existing) homes.push(home);
    selectHome(existing || home);
    byId('address').value = '';
    byId('address-status').textContent = existing ? 'Showing the saved address.' : 'Address added to your map.';
  } catch (error) {
    if (attempt === lookupNumber) byId('address-status').textContent = error.message || 'Address lookup failed.';
  }
}
byId('address-form').addEventListener('submit', event => { event.preventDefault(); addAddress(byId('address').value); });
for (const id of ['arrival', 'departure']) byId(id).addEventListener('change', () => { refreshParking(); save(); });
byId('start-line').addEventListener('click', () => {
  draft = []; byId('line-form').hidden = false; byId('start-line').hidden = true;
  byId('map').classList.add('drawing'); byId('street').focus(); drawStreets();
});
byId('cancel-line').addEventListener('click', () => { stopDrawing(); drawStreets(); });
byId('undo-point').addEventListener('click', () => { draft.pop(); drawStreets(); });
map.on('click', event => {
  if (!draft) return;
  const point = [event.latlng.lng, event.latlng.lat];
  if (!draft.length || draft.at(-1).some((coordinate, i) => coordinate !== point[i])) draft.push(point);
  drawStreets();
});
byId('line-form').addEventListener('submit', event => {
  event.preventDefault();
  const street = byId('street').value.trim(), times = windowTimes();
  if (!current || !times || !street || !draft || draft.length < 2) return;
  curbs.push({type:'Feature', geometry:{type:'LineString', coordinates:draft},
    properties:{street, home:current.address, source:'Manually checked on SpotAngels', ...times}});
  stopDrawing(); save(); drawStreets();
});
byId('print-map').addEventListener('click', () => {
  const center = map.getCenter(), zoom = map.getZoom();
  const bounds = L.latLngBounds(homes.map(h => [h.lat, h.lng]));
  streets.eachLayer(layer => { if (layer.getBounds) bounds.extend(layer.getBounds()); });
  if (bounds.isValid()) map.fitBounds(bounds, {padding:[30, 30], maxZoom:17, animate:false});
  window.addEventListener('afterprint', () => map.setView(center, zoom), {once:true});
  window.print();
});
function readAddressLink() {
  const address = new URLSearchParams(location.hash.slice(1)).get('address');
  if (address) {
    history.replaceState(null, '', location.pathname + location.search);
    byId('address').value = address;
    addAddress(address);
  }
}
window.addEventListener('hashchange', readAddressLink);
selectHome(current);
readAddressLink();
