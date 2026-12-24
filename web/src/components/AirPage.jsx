// PM2.5 page: how dusty it is now, which districts are worst, and the 3-day outlook. Public, for anyone in Bangkok.
import { useEffect, useRef, useState } from 'react';
import { fetchAirForecast, fetchAirNational, fetchAirStations } from '../lib/api.js';
import { airAdvice, bkkAverage, districtRanking, tickStep } from '../lib/air.js';
import { trackView } from '../lib/telemetry.js';
import { Button, Card, ErrorState, Skeleton } from './dashboard/ui.jsx';
import { PageHeader } from './dashboard/primitives.jsx';
import { fmtDateTime, fmtTime } from './dashboard/format.js';
import { RankList } from './RankList.jsx';

const POLL_MS = 600000;
const TOP_DISTRICTS = 10;
const SOURCE_LINE = 'ข้อมูล: กทม., กรมควบคุมมลพิษ, ค่าพยากรณ์โดยประมาณ';

// Level pill: the band colour is the fill; text is dark ink, or white on the darkest band, so it stays readable
const textOn = (level) => (level === 'very_unhealthy' ? '#ffffff' : '#1a2228');

export function LevelPill({ color, level, children }) {
  return (
    <span
      className="inline-flex items-center rounded-md px-2 py-0.5 text-xs font-semibold leading-4 max-w-full text-center"
      style={{ backgroundColor: color, color: textOn(level) }}
    >
      {children}
    </span>
  );
}

// Bangkok calendar day of a unix time, as 'YYYY-MM-DD'
const bkkDay = (t) => new Date(t * 1000 + 7 * 3600 * 1000).toISOString().slice(0, 10);
const DAY_TAGS = { '-1': 'เมื่อวาน', 0: 'วันนี้', 1: 'พรุ่งนี้', 2: 'มะรืนนี้' };

export function OutlookChart({ hours, label = 'กราฟแนวโน้มฝุ่น 3 วันข้างหน้า', now }) {
  const [hover, setHover] = useState(null);
  const boxRef = useRef(null);
  const [W, setW] = useState(320);
  const H = 162;
  const L = 34;
  const R = 16;
  const T = now == null ? 10 : 18;   // with a "now" line, room above the plot for its label
  const B = 36;

  // Draw at 1 unit = 1 CSS px: the viewBox width is the container's measured width
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return undefined;
    const measure = () => setW(Math.round(el.getBoundingClientRect().width) || 320);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = hours.length;
  const top = Math.max(40, Math.ceil(Math.max(...hours.map((h) => h.pm25)) / 10) * 10);
  const x = (i) => L + (i / (n - 1)) * (W - L - R);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const path = hours.map((h, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(h.pm25).toFixed(1)}`).join(' ');
  // The past ends where the forecast starts: a line at the first hour at or after `now`, labelled above the plot
  const nowI = now == null ? -1 : hours.findIndex((h) => h.t >= now);
  const nowX = nowI < 0 ? null : x(nowI);
  const nowAnchor = nowX <= L + 20 ? 'start' : W - nowX <= 30 ? 'end' : 'middle';
  const yTicks = [0, top / 2, top];
  // ticks at Bangkok hours that are a multiple of the step (so 00:00 / 12:00 stay on the clock, not index math)
  const xStep = tickStep(W - L - R, n);
  const bkkHourOf = (t) => new Date((t + 7 * 3600) * 1000).getUTCHours();
  // a 24 h step labels noon, the middle of each day, so the ticks do not all read 00:00
  const tickHour = (i) => (xStep === 24 ? bkkHourOf(hours[i].t) === 12 : bkkHourOf(hours[i].t) % xStep === 0);
  const xLabels = hours.map((h, i) => i).filter(tickHour);
  const last = hours[n - 1];
  // day tag under a tick, only where the day changes (and on the first tick)
  const today = bkkDay(Date.now() / 1000);
  const dayOf = (t) => Math.round((Date.parse(bkkDay(t)) - Date.parse(today)) / 86400000);
  const dayTag = (i, pos) => {
    const d = dayOf(hours[i].t);
    if (pos > 0 && d === dayOf(hours[xLabels[pos - 1]].t)) return '';
    return DAY_TAGS[d] || '';
  };

  const pick = (e) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const sx = ((e.clientX - rect.left) / rect.width) * W;
    const i = Math.round(((sx - L) / (W - L - R)) * (n - 1));
    setHover(Math.min(n - 1, Math.max(0, i)));
  };

  const hv = hover != null ? hours[hover] : null;
  return (
    <div ref={boxRef} className="w-full">
      <p className="text-xs text-slate-600 h-5" aria-live="polite">
        {hv ? `${fmtTime(hv.t)} น. ประมาณ ${Math.round(hv.pm25)}` : ' '}
      </p>
      <svg
        width={W}
        height={H}
        viewBox={`0 0 ${W} ${H}`}
        className="block w-full touch-pan-y"
        role="img"
        aria-label={label}
        onPointerMove={pick}
        onPointerDown={pick}
        onPointerLeave={() => setHover(null)}
      >
        {yTicks.map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} style={{ stroke: 'var(--c-border)' }} strokeWidth="1" />
            <text x={L - 6} y={y(v) + 4} textAnchor="end" className="text-[10px]" style={{ fill: 'var(--c-muted)' }}>
              {Math.round(v)}
            </text>
          </g>
        ))}
        {xLabels.map((i, pos) => (
          <text key={i} x={x(i)} y={H - 20} textAnchor={i === 0 ? 'start' : W - x(i) <= 15 ? 'end' : 'middle'} className="text-[10px]" style={{ fill: 'var(--c-muted)' }}>
            {fmtTime(hours[i].t)}
            <tspan x={x(i)} dy="13" style={{ fontWeight: 600 }}>{dayTag(i, pos)}</tspan>
          </text>
        ))}
        {nowX != null && (
          <g>
            <line x1={nowX} x2={nowX} y1={T} y2={H - B} style={{ stroke: 'var(--c-border-strong)' }} strokeWidth="1" />
            <text x={nowX} y={11} textAnchor={nowAnchor} className="text-[10px]" style={{ fill: 'var(--c-muted)' }}>ตอนนี้</text>
          </g>
        )}
        <path d={path} fill="none" style={{ stroke: 'var(--c-primary)' }} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        {hv && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} style={{ stroke: 'var(--c-muted)' }} strokeWidth="1" />
            <circle cx={x(hover)} cy={y(hv.pm25)} r="4" style={{ fill: 'var(--c-primary)', stroke: 'var(--c-surface)' }} strokeWidth="2" />
          </g>
        )}
        <circle cx={x(n - 1)} cy={y(last.pm25)} r="4" style={{ fill: 'var(--c-primary)', stroke: 'var(--c-surface)' }} strokeWidth="2" />
      </svg>
    </div>
  );
}

// The 24 h mean drives the level and advice; the latest hour (when the server has it) shows beside it
function Summary({ avg, hourly }) {
  if (avg === undefined) return <Skeleton className="h-16 w-48" />;
  if (avg === null) return <p className="text-base text-slate-700">ยังไม่มีข้อมูลฝุ่น</p>;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
        {hourly && (
          <div className="flex flex-col gap-1">
            <span className="text-xs text-slate-600 whitespace-nowrap">{`ชั่วโมงล่าสุด (${fmtTime(hourly.ts)} น.)`}</span>
            <span className="text-2xl font-semibold tabular-nums text-slate-900" title="ไมโครกรัมต่อลูกบาศก์เมตร">
              {hourly.pm25}
            </span>
            <span className="text-xs text-slate-600 whitespace-nowrap">{`จาก ${hourly.points} จุดวัด`}</span>
          </div>
        )}
        <div className="flex flex-col gap-1">
          <span className="text-xs text-slate-600 whitespace-nowrap">เฉลี่ย 24 ชม.</span>
          <span className="text-2xl font-semibold tabular-nums text-slate-900" title="ไมโครกรัมต่อลูกบาศก์เมตร">
            {avg.pm25}
          </span>
          <LevelPill color={avg.color} level={avg.level}>
            <span className="text-base">{avg.label}</span>
          </LevelPill>
        </div>
      </div>
      <p className="text-sm text-slate-700">{airAdvice(avg.level)}</p>
    </div>
  );
}

// "ตอนนี้" only when the latest hour is there; an older server sends no hour and the card reads as the 24 h figure
export function NowCard({ avg, hourly }) {
  return (
    <Card className="p-4 lg:col-span-2">
      <h3 className="text-[15px] font-semibold text-slate-900 mb-2">{hourly ? 'ตอนนี้ใน กทม.' : 'ฝุ่นใน กทม.'}</h3>
      <Summary avg={avg} hourly={hourly} />
    </Card>
  );
}

// Provinces by their 24 h mean, nationwide (/api/air/national). Hidden until that request has arrived.
export function ProvinceCard({ national }) {
  const [showAll, setShowAll] = useState(false);
  if (!national) return null;
  const rows = national.provinces || [];
  const shown = showAll ? rows : rows.slice(0, TOP_DISTRICTS);
  const max = rows.length ? Math.max(...rows.map((r) => r.pm25)) : 0;
  return (
    <Card className="p-4">
      <h3 className="text-[15px] font-semibold text-slate-900">จังหวัดที่ฝุ่นมากที่สุด</h3>
      <p className="text-xs text-slate-500">ค่าเฉลี่ย 24 ชม. ทั่วประเทศ</p>
      {rows.length === 0 && <p className="text-sm text-slate-700 mt-3">ยังไม่มีข้อมูลฝุ่น</p>}
      <RankList
        max={max}
        rows={shown.map((r) => ({ ...r, name: r.province, title: `${r.province} · ${r.points} จุดวัด` }))}
      />
      {rows.length > TOP_DISTRICTS && (
        <Button size="sm" variant="ghost" className="mt-3" aria-expanded={showAll} onClick={() => setShowAll((v) => !v)}>
          {showAll ? 'ซ่อนบางจังหวัด' : 'ดูทุกจังหวัด'}
        </Button>
      )}
      <p className="text-xs text-slate-500 mt-3">หลายจังหวัดมีจุดวัดเดียว ค่าอาจไม่แทนทั้งจังหวัด</p>
    </Card>
  );
}

export default function AirPage({ isActive, onNavigate }) {
  const [stations, setStations] = useState(null);     // /api/air/stations
  const [forecast, setForecast] = useState(null);     // /api/air/forecast, null until ready
  const [national, setNational] = useState(null);     // /api/air/national: every province; null = hidden
  const [failed, setFailed] = useState(false);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => trackView('air'), []);

  useEffect(() => {
    if (!isActive) return;
    let alive = true;
    const tick = () => {
      fetchAirStations()
        .then((s) => { if (alive) { setStations(s); setFailed(false); } })
        .catch(() => alive && setFailed(true));
      // The outlook is optional: a failed request keeps the last good answer
      fetchAirForecast()
        .then((f) => { if (alive && f) setForecast(f); })
        .catch(() => {});
      // The province card is optional too: hidden until the first answer, and a failed update keeps the last one
      fetchAirNational()
        .then((n) => alive && n.items?.length && setNational(n))
        .catch(() => {});
    };
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [isActive]);

  const items = stations?.items;
  const avg = stations ? bkkAverage(items) : undefined;
  const ranking = stations ? districtRanking(items) : [];
  const maxPm = ranking.length ? Math.max(...ranking.map((r) => r.pm25)) : 0;
  const shown = showAll ? ranking : ranking.slice(0, TOP_DISTRICTS);
  const days = forecast?.days || [];
  const hours = forecast?.hours || [];
  const hasHours = hours.length > 1;

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="ฝุ่น PM2.5"
        description={stations?.updated_at ? `ข้อมูลล่าสุด ${fmtDateTime(stations.updated_at)}` : 'กำลังโหลดข้อมูล'}
      />

      {failed && !stations && <ErrorState message="โหลดข้อมูลฝุ่นไม่สำเร็จ ระบบจะลองใหม่เอง" />}

      <div className="grid gap-4 lg:grid-cols-2 lg:items-start">
        <NowCard avg={avg} hourly={stations?.bkk_1h} />

        {forecast && (
          <Card className="p-4">
            <h3 className="text-[15px] font-semibold text-slate-900">ฝุ่น 3 วันข้างหน้า</h3>
            <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
              {days.map((d) => (
                <div key={d.date} className="flex flex-row items-center justify-between gap-2 sm:flex-col sm:justify-start sm:gap-1 rounded-lg border border-slate-200 p-2 min-w-0 text-center">
                  <span className="text-xs text-slate-600">{d.label}</span>
                  <LevelPill color={d.color} level={d.level}>{d.label_th}</LevelPill>
                </div>
              ))}
            </div>
            {hasHours && (
              <div className="mt-4">
                <OutlookChart hours={hours} />
              </div>
            )}
            <p className="text-xs text-slate-500 mt-2">ค่าประมาณ อาจต่างจากจุดวัดจริง</p>
          </Card>
        )}

        <Card className="p-4">
          <h3 className="text-[15px] font-semibold text-slate-900">เขตที่ฝุ่นมากที่สุด</h3>
          <p className="text-xs text-slate-500">ค่าเฉลี่ย 24 ชม.</p>
          {stations && ranking.length === 0 && <p className="text-sm text-slate-700 mt-3">ยังไม่มีข้อมูลฝุ่น</p>}
          {!stations && <Skeleton className="h-40 mt-3" />}
          <RankList max={maxPm} rows={shown.map((r) => ({ ...r, name: r.district }))} />
          {ranking.length > TOP_DISTRICTS && (
            <Button size="sm" variant="ghost" className="mt-3" aria-expanded={showAll} onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'ซ่อนบางเขต' : 'ดูทุกเขต'}
            </Button>
          )}
        </Card>

        <ProvinceCard national={national} />

        <div className="lg:col-span-2 flex flex-col gap-3 items-start">
          <Button variant="primary" onClick={() => onNavigate('map')}>ดูจุดวัดฝุ่นบนแผนที่</Button>
          <p className="text-xs text-slate-500">{SOURCE_LINE}</p>
        </div>
      </div>
    </div>
  );
}
