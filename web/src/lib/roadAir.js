// Road PM2.5 helpers for the road page. The server gives one row per road (see /api/air/roads).

// Roads by `now`, highest first, with unknown values last. Matches name, section or district.
export function findRoads(roads, query) {
  const q = String(query || '').trim().toLowerCase();
  const hit = (r) => !q || [r.name, r.section, r.district].some((s) => String(s || '').toLowerCase().includes(q));
  const val = (r) => (typeof r.now === 'number' ? r.now : -Infinity);
  return roads.filter(hit).sort((a, b) => val(b) - val(a) || (a.now == null) - (b.now == null));
}

// Roads where the 24 h forecast is 50% or more likely to pass the threshold
export function riskCount(roads) {
  return roads.filter((r) => typeof r.chance === 'number' && r.chance >= 50).length;
}
