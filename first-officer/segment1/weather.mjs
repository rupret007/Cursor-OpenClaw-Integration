// US city weather beyond the Dallas fast path. A small built-in city table maps a
// recognized city name to lat/lon, no network geocoding. NWS /points resolves the
// forecast grid once per city (cached), then /gridpoints/{office}/{x},{y}/forecast
// is read. Only api.weather.gov is ever contacted.

const NWS_HOST = 'api.weather.gov';
const USER_AGENT = 'Andrea-forecast/1.0 (github.com/rupret007/Cursor-OpenClaw-Integration)';
const GRID_TTL_MS = 24 * 3600 * 1000;

// Dallas is handled exclusively by the fast fixed-grid path in dispatch.mjs, so
// it is intentionally absent here. One city per name; ambiguous US names
// (Portland, Washington) pick a single common city.
export const usCities = new Map([
  ['austin', { lat: 30.2672, lon: -97.7431, label: 'Austin, TX' }],
  ['houston', { lat: 29.7604, lon: -95.3698, label: 'Houston, TX' }],
  ['san antonio', { lat: 29.4241, lon: -98.4936, label: 'San Antonio, TX' }],
  ['fort worth', { lat: 32.7555, lon: -97.3308, label: 'Fort Worth, TX' }],
  ['el paso', { lat: 31.7619, lon: -106.4850, label: 'El Paso, TX' }],
  ['new york city', { lat: 40.7128, lon: -74.0060, label: 'New York, NY' }],
  ['new york', { lat: 40.7128, lon: -74.0060, label: 'New York, NY' }],
  ['los angeles', { lat: 34.0522, lon: -118.2437, label: 'Los Angeles, CA' }],
  ['chicago', { lat: 41.8781, lon: -87.6298, label: 'Chicago, IL' }],
  ['phoenix', { lat: 33.4484, lon: -112.0740, label: 'Phoenix, AZ' }],
  ['philadelphia', { lat: 39.9526, lon: -75.1652, label: 'Philadelphia, PA' }],
  ['san diego', { lat: 32.7157, lon: -117.1611, label: 'San Diego, CA' }],
  ['san francisco', { lat: 37.7749, lon: -122.4194, label: 'San Francisco, CA' }],
  ['seattle', { lat: 47.6062, lon: -122.3321, label: 'Seattle, WA' }],
  ['denver', { lat: 39.7392, lon: -104.9903, label: 'Denver, CO' }],
  ['boston', { lat: 42.3601, lon: -71.0589, label: 'Boston, MA' }],
  ['atlanta', { lat: 33.7490, lon: -84.3880, label: 'Atlanta, GA' }],
  ['miami', { lat: 25.7617, lon: -80.1918, label: 'Miami, FL' }],
  ['nashville', { lat: 36.1627, lon: -86.7816, label: 'Nashville, TN' }],
  ['portland', { lat: 45.5152, lon: -122.6784, label: 'Portland, OR' }],
  ['las vegas', { lat: 36.1699, lon: -115.1398, label: 'Las Vegas, NV' }],
  ['washington', { lat: 38.9072, lon: -77.0369, label: 'Washington, DC' }],
]);

// Longest matching city name wins, so "new york city" beats "new york".
export function resolveUsCity(ask) {
  let best;
  for (const key of usCities.keys()) {
    const pattern = new RegExp('\\b' + key.replace(/ /g, '\\s+') + '\\b');
    if (pattern.test(ask) && (!best || key.length > best.length)) best = key;
  }
  return best;
}

function assertAllowlistedHost(url) {
  if (url.protocol !== 'https:' || url.hostname !== NWS_HOST) throw new Error('Host not allowlisted');
}

// Shared with the Dallas fast path's forecast shape: Central local date, periods
// filtered to the target day, rejects stale or malformed NWS data.
export function formatNwsForecast(locationLabel, day, properties, now) {
  const { updateTime, periods } = properties;
  const age = now - Date.parse(updateTime);
  if (!(age >= -300000 && age < 86400000)) throw new Error('Stale forecast');
  const today = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(now);
  const target = new Date(today + 'T12:00:00Z');
  if (day === 'tomorrow') target.setUTCDate(target.getUTCDate() + 1);
  const date = target.toISOString().slice(0, 10);
  const parts = periods.filter((p) => p.startTime.startsWith(date + 'T') && Date.parse(p.endTime) > now)
    .map((p) => {
      if (p.temperatureUnit !== 'F' || !Number.isFinite(p.temperature) ||
          !/^[a-zA-Z0-9 ,.'()/-]{1,120}$/.test(p.shortForecast)) throw new Error('Invalid forecast');
      return p.shortForecast + (p.isDaytime ? ', high ' : ', overnight low ') + p.temperature + '°F';
    });
  if (!parts.length) throw new Error('No forecast for date');
  const label = target.toLocaleDateString('en-US', { timeZone: 'UTC', weekday: 'long', month: 'short', day: 'numeric' });
  return locationLabel + ', ' + label + '. ' + parts.join('. ') + '. Source: National Weather Service.';
}

const gridCache = new Map();

export async function usCityForecast(cityKey, day, signal, read = fetch, now = Date.now()) {
  const info = usCities.get(cityKey);
  if (!info) throw new Error('Unknown city');
  let grid = gridCache.get(cityKey);
  if (!grid || now - grid.cachedAt > GRID_TTL_MS) {
    const pointsUrl = new URL('https://' + NWS_HOST + '/points/' + info.lat + ',' + info.lon);
    assertAllowlistedHost(pointsUrl);
    const pointsResponse = await read(pointsUrl.toString(), {
      headers: { 'User-Agent': USER_AGENT },
      redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
    });
    if (!pointsResponse.ok) throw new Error('Forecast unavailable');
    const props = (await pointsResponse.json()).properties ?? {};
    const { gridId, gridX, gridY } = props;
    if (!/^[A-Z]{3,4}$/.test(gridId ?? '') || !Number.isInteger(gridX) || !Number.isInteger(gridY)) {
      throw new Error('Invalid forecast grid');
    }
    grid = { gridId, gridX, gridY, cachedAt: now };
    gridCache.set(cityKey, grid);
  }
  const forecastUrl = new URL('https://' + NWS_HOST + '/gridpoints/' + grid.gridId + '/' + grid.gridX + ',' + grid.gridY + '/forecast');
  assertAllowlistedHost(forecastUrl);
  const response = await read(forecastUrl.toString(), {
    headers: { 'User-Agent': USER_AGENT },
    redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
  });
  if (!response.ok) throw new Error('Forecast unavailable');
  const { properties } = await response.json();
  return formatNwsForecast(info.label, day, properties, now);
}

export function _resetGridCacheForTests() {
  gridCache.clear();
}
