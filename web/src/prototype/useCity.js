// PROTOTYPE: the home page's live answers in one hook (the rules are the real ones from lib/).
import { useEffect, useState } from 'react';
import { fetchJson } from '../lib/api.js';
import { bkkAverage } from '../lib/air.js';
import { cityVerdict } from '../lib/cityVerdict.js';
import { incidentCheck, waterCheck, waterReportCount } from '../lib/cityChecks.js';
import { FRESH_LIMIT, freshness } from '../lib/freshness.js';
import { todayDayType } from '../lib/bestTime.js';
import { flowLevel } from '../components/dashboard/format.js';

const SOURCES = {
  summary: '/api/traffic/summary?top=25', areas: '/api/traffic/areas', incidents: '/api/incidents', water: '/api/water/summary',
  air: '/api/air/stations', flood: '/api/flood/status', reports: '/api/flood/reports', weather: '/api/weather/now',
  best: `/api/bma/best_time?road=&day=${todayDayType()}`, news: '/api/news',
};

export default function useCity() {
  const [d, setD] = useState({});
  useEffect(() => {
    const load = () => Object.entries(SOURCES).forEach(([k, url]) =>
      fetchJson(url, k).then((v) => setD((o) => ({ ...o, [k]: v }))).catch(() => {}));
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  }, []);

  const flow = (d.areas?.ready ? d.areas.provinces?.find((p) => p.code === '10')?.flow : null) ?? d.summary?.flow_index;
  const lv = flowLevel(flow);
  const wc = waterCheck(d.water, d.flood);
  const inc = incidentCheck(d.incidents);
  const people = waterReportCount(d.reports);
  const pm = bkkAverage(d.air?.items);
  const pmTone = !pm ? 'neutral' : pm.pm25 <= 25 ? 'green' : pm.pm25 <= 37.5 ? 'yellow' : 'red';
  const items = [
    { id: 'traffic', q: 'รถติดไหม', short: 'รถ', a: flow == null ? 'กำลังโหลด' : lv.label, say: `รถ${lv.label}`, tone: lv.key, known: flow != null, at: d.areas?.updated_at || d.summary?.updated_at, href: '/#/map' },
    { id: 'incident', q: 'มีเหตุบนถนนไหม', short: 'อุบัติเหตุ', a: inc.status, say: inc.total ? inc.status : 'ไม่มีอุบัติเหตุ', tone: inc.tone, known: inc.known, at: d.incidents?.longdo_updated, href: '/#/safety' },
    { id: 'water', q: 'ฝนและน้ำ', short: 'ฝนและน้ำ', a: wc.status, say: wc.status, tone: wc.tone, known: wc.known, at: d.water?.updated_at, href: '/#/water' },
    { id: 'report', q: 'มีคนแจ้งน้ำท่วมไหม', short: 'คนแจ้งน้ำท่วม', a: people == null ? 'กำลังโหลด' : people ? `${people} เรื่อง` : 'ไม่มีคนแจ้ง', say: `คนแจ้งน้ำท่วม ${people} เรื่อง`, tone: people == null ? 'neutral' : people ? 'yellow' : 'green', known: people != null, at: d.reports?.updated_at, href: '/#/water' },
    { id: 'weather', q: 'อากาศ กทม.', short: 'อากาศ', a: d.weather ? `${Math.round(d.weather.temp)}° ${d.weather.text}` : 'กำลังโหลด', say: d.weather?.text || '', tone: d.weather?.tone || 'neutral', known: !!d.weather, at: d.weather?.updated_at, href: '/#/water' },
    { id: 'air', q: 'ฝุ่น PM2.5', short: 'ฝุ่น PM2.5', a: pm ? `${pm.pm25} ${pm.label}` : 'กำลังโหลด', say: pm ? `ฝุ่น PM2.5 ${pm.pm25} ${pm.label}` : '', tone: pmTone, known: !!pm, at: d.air?.source_ts || d.air?.updated_at, href: '/#/air' },
  ].map((i) => ({ ...i, limit: FRESH_LIMIT[i.id], ago: freshness(i.at, FRESH_LIMIT[i.id])?.text || '' }));
  const verdict = cityVerdict({ items, trafficTone: lv.key, flooding: wc.flooding });
  const roads = (d.summary?.congested || []).slice(0, 5);
  return { items, verdict, roads, best: d.best, news: d.news?.items || [], flow, updatedAt: d.summary?.updated_at };
}
