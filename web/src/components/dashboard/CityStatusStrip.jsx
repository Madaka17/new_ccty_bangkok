import { useEffect, useState } from 'react';

const WEATHER_POLL_MS = 600000;
import { fetchWaterSummary, fetchAirStations, fetchFloodReports, fetchWeatherNow } from '../../lib/api.js';
import { flowLevel, fmtTime } from './format.js';
import { bkkAverage } from '../../lib/air.js';
import { cityVerdict } from '../../lib/cityVerdict.js';
import { incidentCheck, waterCheck, waterReportCount } from '../../lib/cityChecks.js';
import { freshness, FRESH_LIMIT } from '../../lib/freshness.js';

// One glance, six answers: traffic / weather where the viewer is / rain-water / flood reports / dust / incidents.
// Shown as an expressway sign (verdict + one plain sentence), then the checks that need care as Thai warning signs
// and the calm ones as a plain list.
// Every answer is a link to its page.
// tone: green = fine, yellow = watch, red = act, neutral = no data (colours: .tone-* in index.css).
// `known` = the answer has data. An answer without data is never counted as fine: the summary says the data is
// not all in yet instead of "ออกได้", while a danger already known is shown at once (rules in lib/cityVerdict.js).

const ICON = {
  traffic: 'M5 16v-4l2-5h10l2 5v4M4 16h16M6 16v2M18 16v2M8 13h.01M16 13h.01',
  incident: 'M12 4v9M12 17.5v.01',
  water: 'M3 9c2 0 2 1.5 4.5 1.5S10 9 12 9s2 1.5 4.5 1.5S19 9 21 9M3 15c2 0 2 1.5 4.5 1.5S10 15 12 15s2 1.5 4.5 1.5S19 15 21 15',
  report: 'M5 5h14v10H11l-4 4v-4H5z',
  weather: 'M7 17a4 4 0 0 1 .5-8 5 5 0 0 1 9.5 1.5A3.3 3.3 0 0 1 17 17z',
  air: 'M4 9h10a2.5 2.5 0 1 0-2.5-2.5M4 13h14a2.5 2.5 0 1 1-2.5 2.5M4 17h6',
};
const TONE_LABEL = { green: 'ปกติ', yellow: 'ระวัง', red: 'ระวังมาก', neutral: 'รอข้อมูล' };   // same words as the answer

// The weather tile's text: a failed request says there is no data, never the last reading.
export function weatherText(weather, failed) {
  if (!weather) return failed ? 'ยังไม่มีข้อมูล' : 'กำลังโหลด';
  return `${Math.round(weather.temp)}°C ${weather.text}`;
}

// `tools`: the row under the sign (time of the data, refresh, emergency)
export default function CityStatusStrip({ summary, bkkFlow, trafficAt, incidents, flood, avoid, onNavigate, onIncidents, isActive, tools }) {
  const [water, setWater] = useState(null);
  const [air, setAir] = useState(null);
  const [traffy, setTraffy] = useState(null);
  const [traffyFailed, setTraffyFailed] = useState(false);   // this page's last request for the reports failed
  const [weather, setWeather] = useState(null);   // { temp, code, rain, place }
  const [weatherFailed, setWeatherFailed] = useState(false);   // the last weather request failed: no old reading shown

  useEffect(() => {
    if (!isActive) return;
    let alive = true;
    const tick = () => {
      fetchWaterSummary().then((w) => alive && setWater(w)).catch(() => {});
      fetchAirStations().then((a) => alive && setAir(a)).catch(() => {});
    };
    // flood reports move faster than the rest: every minute
    const reports = () => {
      fetchFloodReports()
        .then((r) => {
          if (!alive) return;
          setTraffy(r);
          setTraffyFailed(false);
        })
        .catch(() => alive && setTraffyFailed(true));
    };
    tick();
    reports();
    const id = setInterval(tick, 300000);
    const rid = setInterval(reports, 60000);
    return () => {
      alive = false;
      clearInterval(id);
      clearInterval(rid);
    };
  }, [isActive]);

  // Weather now at the viewer's location (/api/weather/now, MET Norway via the server). Bangkok centre first;
  // the browser's position is read only if the viewer taps ใช้ตำแหน่งของฉัน, or silently when location is already granted
  const [locateTries, setLocateTries] = useState(0);   // +1 on each tap, so every tap runs the request again
  const [geoDenied, setGeoDenied] = useState(false);
  useEffect(() => {
    if (!isActive) return;
    let alive = true;
    let spot = null;
    const load = () => {
      fetchWeatherNow(spot?.lat, spot?.lng)
        .then((d) => { if (alive) { setWeather({ ...d, mine: !!spot }); setWeatherFailed(false); } })
        .catch(() => { if (alive) { setWeather(null); setWeatherFailed(true); } });
    };
    const locate = () => {
      navigator.geolocation?.getCurrentPosition(
        (p) => { if (!alive) return; spot = { lat: p.coords.latitude.toFixed(2), lng: p.coords.longitude.toFixed(2) }; load(); },
        (err) => { if (alive && err?.code === 1) setGeoDenied(true); },   // 1 = PERMISSION_DENIED
        { timeout: 8000, maximumAge: 600000 },
      );
    };
    load();   // Bangkok now; the viewer's own spot replaces it when located
    let status = null;   // the geolocation PermissionStatus, watched for changes
    if (locateTries > 0) locate();   // a tap asks now
    // Older browsers have no Permissions API: then nothing is read silently and the button shows
    let perm = null;
    try { perm = navigator.permissions?.query?.({ name: 'geolocation' }); } catch { perm = null; }
    perm?.then((r) => {
      if (!alive) return;
      status = r;
      let first = true;
      const apply = () => {
        if (!alive) return;
        setGeoDenied(r.state === 'denied');
        // granted: read silently, except right after a tap, which is already asking
        if (r.state === 'granted' && !(first && locateTries > 0)) locate();
        first = false;
      };
      apply();
      // Allowed (or reset) later in the browser settings: follow it without a reload
      r.onchange = apply;
    }).catch(() => {});
    const id = setInterval(load, WEATHER_POLL_MS);
    return () => {
      alive = false;
      clearInterval(id);
      if (status) status.onchange = null;
    };
  }, [isActive, locateTries]);
  const showLocate = !!weather && !weather.mine;   // the viewer's own spot is not in use yet
  const askLocation = () => setLocateTries((n) => n + 1);
  const weatherStatus = weatherText(weather, weatherFailed);

  // Traffic: Bangkok's score from every road with a colour on the map (traffic/areas, ~3,300 km), the same figure
  // as Bangkok on the traffic panel; the main-roads summary (68 roads) only stands in until it has loaded
  const flow = bkkFlow ?? summary?.flow_index;
  const level = flowLevel(flow);
  const trafficTone = level.key;
  const trafficStatus = flow == null ? 'กำลังโหลด' : level.label;

  // Rain and water in Bangkok (lib/cityChecks.js: what counts, and what is only named as รอบ กทม.)
  const wc = waterCheck(water, flood);
  const { flooding } = wc;
  // The flooded-road count comes from the BMA sensors (flood) once they have loaded, so the check is as old as the
  // older of the two sources: a stalled sensor feed must not hide behind a fresh water summary
  const waterAt = water?.updated_at && flood?.updated_at
    ? Math.min(water.updated_at, flood.updated_at)
    : water?.updated_at || flood?.updated_at;

  // Flood reports: people on Traffy Fondue in the last 6 h who say the water is there now. Aid requests for a past
  // flood and drain complaints are left out (the server's report_kind). Flooded roads from traffic news are not
  // people's reports and stay out of it. Until Traffy has answered once there is no count: "no reports" would be a
  // wrong all-clear. After that a failed update keeps the old count, marked as old.
  const citizen = waterReportCount(traffy);
  const repFailed = !!traffy?.error || traffyFailed;
  // People's reports are a reason to look, never a reason to stay home: at most "watch"
  const repTone = citizen == null ? 'neutral' : citizen === 0 ? 'green' : 'yellow';
  const repStatus = citizen != null ? (citizen === 0 ? 'ไม่มีคนแจ้ง' : `${citizen} เรื่อง`) : repFailed ? 'ยังโหลดไม่ได้' : 'กำลังโหลด';
  const repNote = citizen != null && repFailed ? `อัปเดตไม่สำเร็จ · ข้อมูล ${fmtTime(traffy.updated_at)}\u00a0น.` : null;

  // Air
  // Bangkok's own stations, the same figure as the headline on the PM2.5 page
  const pm = bkkAverage(air?.items)?.pm25 ?? null;
  const airTone = pm == null ? 'neutral' : pm <= 25 ? 'green' : pm <= 37.5 ? 'yellow' : 'red';
  const airStatus = pm == null ? 'กำลังโหลด' : pm <= 15 ? 'อากาศดีมาก' : pm <= 25 ? 'อากาศดี' : pm <= 37.5 ? 'ปานกลาง' : pm <= 75 ? 'เริ่มมีผลต่อสุขภาพ' : 'มีผลต่อสุขภาพ';

  // Accidents and breakdowns, counted apart (lib/cityChecks.js)
  const inc = incidentCheck(incidents);

  // Roads first (what a trip needs), then water, then the weather and the air
  const items = [
    { id: 'traffic', q: 'รถติดไหม', a: trafficStatus, say: `รถ${level.label}`, tone: trafficTone, known: flow != null, at: trafficAt, limit: FRESH_LIMIT.traffic, go: () => onNavigate('map') },
    { id: 'incident', q: 'มีเหตุบนถนนไหม', a: inc.status, say: inc.total ? inc.status : 'ไม่มีอุบัติเหตุ', tone: inc.tone, known: inc.known, at: incidents?.longdo_updated || incidents?.updated, limit: FRESH_LIMIT.incident, go: () => (onIncidents ? onIncidents() : onNavigate('dashboard')) },
    { id: 'water', q: 'ฝนและน้ำ', a: wc.status, say: wc.status, tone: wc.tone, known: wc.known, at: waterAt, limit: FRESH_LIMIT.water, go: () => onNavigate('water') },
    { id: 'report', q: 'มีคนแจ้งว่าน้ำท่วมไหม', sub: 'ใน 6 ชม.', a: repStatus, say: `คนแจ้งว่าน้ำท่วม ${repStatus}`, note: repNote, tone: repTone, known: citizen != null, at: traffy?.updated_at, limit: FRESH_LIMIT.report, go: () => onNavigate('water') },
    { id: 'weather', q: weather?.mine ? 'อากาศตรงนี้' : 'อากาศ กทม.', a: weatherStatus, say: weatherStatus, tone: weather?.tone || 'neutral', known: !!weather, at: weather?.updated_at, limit: FRESH_LIMIT.weather, go: () => onNavigate('water') },
    { id: 'air', q: 'ฝุ่น PM2.5', sub: 'เฉลี่ย 24 ชม. ทั้ง กทม.', a: pm == null ? airStatus : `${pm} · ${bkkAverage(air?.items).label}`, say: `ฝุ่น PM2.5 กทม. ${pm ?? ''} ${airStatus}`, tone: airTone, known: pm != null, at: air?.source_ts || air?.updated_at, limit: FRESH_LIMIT.air, go: () => onNavigate('air') },
  ];
  // The summary: one answer word and one sentence, made from the six answers (rules, no AI: lib/cityVerdict.js)
  const { care, ...verdict } = cityVerdict({ items, trafficTone, flooding, avoid: avoid || [] });
  // Wide and narrow screens alike: what needs care first, then the rest in their own order
  const rest = items.filter((i) => !care.includes(i));
  return (
    <div className="flex flex-col gap-4 sm:gap-6">
      <RoadSign verdict={verdict} />
      {tools}
      <section aria-labelledby="city-now" className={`grid gap-8 ${care.length ? 'lg:grid-cols-2 lg:items-center' : ''}`}>
        <h2 id="city-now" className="sr-only">เช็กก่อนออก 6 เรื่อง</h2>
        {care.length > 0 && (
          <ul className="flex flex-wrap justify-around sm:justify-start gap-x-6 gap-y-6">
            {care.map((i) => (
              <li key={i.id} className={`tone-${i.tone}`}>
                <button type="button" onClick={i.go} className="group cursor-pointer w-40 rounded-xl pb-2 flex flex-col items-center text-center">
                  <span className="warn-sign" aria-hidden="true"><span><CheckIcon id={i.id} className="w-11 h-11" /></span></span>
                  <span className="sr-only">{TONE_LABEL[i.tone]}: </span>
                  <span className="mt-1 text-lg font-bold leading-snug group-hover:underline underline-offset-4">{i.a}</span>
                  <span className="text-sm text-[var(--c-muted)]">{i.q}{i.sub && ` ${i.sub}`}<Fresh at={i.at} limit={i.limit} /></span>
                  {i.note && <span className="text-sm text-[var(--watch-text)]">{i.note}</span>}
                </button>
              </li>
            ))}
          </ul>
        )}
        <div>
          <ul className={care.length ? '' : 'lg:grid lg:grid-cols-2 lg:gap-x-12'}>
            {rest.map((i) => (
              <li key={i.id} className={`tone-${i.tone} border-b border-[var(--c-border)]`}>
                <button type="button" onClick={i.go} className="cursor-pointer w-full min-h-14 py-2 flex items-center gap-3 text-left hover:bg-[var(--c-raised)]">
                  <CheckIcon id={i.id} className="w-6 h-6 shrink-0" />
                  <span className="flex-1 min-w-0 text-base">{i.q}{i.sub && <span className="text-sm text-[var(--c-muted)]"> {i.sub}</span>}</span>
                  <span className="text-right max-w-[55%]">
                    <span className="block text-base font-semibold leading-snug text-[var(--t-text)]">{i.a}</span>
                    <span className="block text-sm"><Fresh at={i.at} limit={i.limit} lead="" /></span>
                    {i.note && <span className="block text-sm text-[var(--watch-text)]">{i.note}</span>}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {showLocate && <LocateHint onAsk={askLocation} denied={geoDenied} />}
        </div>
      </section>
    </div>
  );
}

// How old a check's data is: muted while fresh, in the watch colour once older than its source should be
function Fresh({ at, limit, lead = ' · ' }) {
  const f = freshness(at, limit);
  if (!f) return null;
  return (
    <span className={f.stale ? 'text-[var(--watch-text)] font-semibold' : 'text-[var(--c-muted)] font-normal'}>
      {lead}{f.stale ? `ข้อมูลเก่า ${f.text}` : f.text}
    </span>
  );
}

function CheckIcon({ id, className }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      <path d={ICON[id]} />
    </svg>
  );
}

// Under the weather answer, when it is Bangkok's and not the viewer's: asks for the position on tap
function LocateHint({ onAsk, denied }) {
  if (denied) return <p className="self-start min-h-11 flex items-center text-xs text-[var(--c-muted)]">เปิดสิทธิ์ตำแหน่งในเบราว์เซอร์ก่อน</p>;
  return (
    <button type="button" onClick={onAsk} className="cursor-pointer self-start min-h-11 flex items-center text-xs font-semibold text-[var(--c-ink)] underline underline-offset-2">
      ดูอากาศตรงที่ฉันอยู่
    </button>
  );
}

// The answer on the sign. "ระวัง:" is dropped from the sentence: the answer above it already says so.
function RoadSign({ verdict }) {
  return (
    <section aria-labelledby="city-verdict" className={`road-sign tone-${verdict.tone}`}>
      <p className="text-base sm:text-xl">ตอนนี้ออกไปได้ไหม</p>
      <h1 id="city-verdict">
        {/* breaks only between words ("ออกได้ / แต่ระวัง"), never inside one */}
        {verdict.label.split(' ').map((w, k) => <span key={k} className="whitespace-nowrap">{k ? ' ' : ''}{w}</span>)}
      </h1>
      <p className="text-xl sm:text-3xl font-semibold leading-snug max-w-[24em]">{verdict.headline.replace(/^ระวัง: /, '')}</p>
      {verdict.detail && <p className="mt-2 text-base sm:text-lg max-w-[40em]">{verdict.detail}</p>}
    </section>
  );
}

export function AskForm({ id, onAskText }) {
  const [q, setQ] = useState('');
  return (
    <form
      className="flex flex-wrap gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        const text = q.trim();
        if (text) onAskText(text);
      }}
    >
      <label htmlFor={id} className="basis-full text-base font-semibold">ถาม AI เรื่องถนนที่จะไป</label>
      <input
        id={id}
        type="text"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="เช่น ลาดพร้าวตอนนี้ติดไหม"
        className="flex-[1_1_160px] min-w-0 h-12 px-3.5 rounded-lg bg-[var(--c-surface)] border border-[var(--c-border-strong)] text-base text-[var(--c-ink)] placeholder:text-[var(--c-muted)] focus:outline-none focus:border-[var(--c-primary)] focus:ring-2 focus:ring-[var(--c-primary-tint)]"
      />
      <button type="submit" className="cursor-pointer h-12 px-6 rounded-lg bg-[var(--c-primary-fill)] text-[var(--c-on-primary)] text-base font-semibold hover:bg-[var(--c-primary-hover)] transition-colors duration-150">
        ถาม
      </button>
    </form>
  );
}
