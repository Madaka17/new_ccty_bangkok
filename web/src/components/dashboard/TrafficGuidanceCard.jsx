import { useState, useEffect, useCallback } from 'react';
import { Card, Badge, Button, Skeleton, ErrorState } from './ui.jsx';
import { fetchTrafficGuidance, fetchAreaGuidance } from '../../lib/api.js';

const POLL_MS = 60000;
const BANGKOK = '10';
const MAX_HOTSPOTS = 3;
const MAX_ALTS = 3;
const FIRST_CARDS = 6; // cards shown before "ดูทั้งหมด"; the rest open on demand so the overview stays short

// ถนนสายหลัก: ติดตรงไหน เลี่ยงทางไหน ทุกอย่างในการ์ดนี้มาจาก /api/traffic/guidance ซึ่งสร้างใหม่ทุกนาที
// จากเส้นสีแผนที่ Longdo + จำนวนรถจากกล้อง กทม. + เหตุการณ์ (ไม่มีข้อความคงที่)
// ถนนแต่ละสายคั่นด้วยเส้นบางในแผงเดียว: ชื่อ คำแนะนำ (คำตอบมาก่อน) จุดที่ติด ทางเลี่ยง
// เลือกจังหวัด/อำเภอในการ์ด "รถติดแค่ไหนตอนนี้": การ์ดเป็นถนนในพื้นที่นั้นแทน (/api/traffic/guidance/area)
// ยกเว้นเลือกกรุงเทพฯ ทั้งจังหวัด ซึ่งใช้ 12 เส้นทางหลักเดิม
export default function TrafficGuidanceCard({ province = '', amphoe = '' }) {
  const [filter, setFilter] = useState('all');
  const [showAll, setShowAll] = useState(false);
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);
  const [slow, setSlow] = useState(false);
  const byArea = !!province && !(province === BANGKOK && !amphoe);

  // `current()` is false once another area was picked, so a late answer for the old one is dropped
  const load = useCallback((current = () => true) => {
    setLoading(true);
    return (byArea ? fetchAreaGuidance(province, amphoe) : fetchTrafficGuidance())
      .then((d) => {
        if (!current()) return;
        setData(d);
        setError(false);
      })
      .catch(() => current() && setError(true))
      .finally(() => current() && setLoading(false));
  }, [byArea, province, amphoe]);

  useEffect(() => {
    // A new area: drop the old cards (skeleton) first
    let live = true;
    setData(null);
    setError(false);
    setFilter('all');
    setShowAll(false);
    setSlow(false);
    const run = () => load(() => live);
    run();
    const id = setInterval(run, POLL_MS);
    const slowId = setTimeout(() => live && setSlow(true), 4000);   // an area's first answer can take a minute
    return () => {
      live = false;
      clearInterval(id);
      clearTimeout(slowId);
    };
  }, [load]);

  const items = data?.items || [];
  const isBusy = (c) => c.status === 'congested' || c.status === 'moderate' || c.status === 'incident';
  const countCongested = items.filter(isBusy).length;
  const countFree = items.filter((c) => c.status === 'free').length;
  const countIncidents = items.filter((c) => c.status === 'incident').length;

  const filtered = items.filter((c) => {
    if (filter === 'congested') return isBusy(c);
    if (filter === 'free') return c.status === 'free';
    if (filter === 'incidents') return c.status === 'incident';
    return true;
  });
  const visible = showAll ? filtered : filtered.slice(0, FIRST_CARDS);

  const chip = (key, label) => (
    <button
      type="button"
      aria-pressed={filter === key}
      onClick={() => setFilter(key)}
      className={`cursor-pointer min-h-11 sm:min-h-9 px-3 rounded-md text-sm font-semibold transition-colors duration-150 ${
        filter === key ? 'bg-[var(--c-sel-bg)] text-[var(--c-sel-text)]' : 'text-[var(--c-muted)] hover:bg-[var(--c-raised)] hover:text-[var(--c-ink)]'
      }`}
    >
      {label}
    </button>
  );

  return (
    <Card className="p-4 sm:p-5 flex flex-col gap-4">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h3 className="text-[15px] font-semibold text-ink-900 leading-6">
            ถนนสายหลัก{byArea && data?.area ? ` ${data.area}` : ''}: ติดตรงไหน เลี่ยงทางไหน
          </h3>
          <p className="text-[13px] text-slate-600 mt-0.5 leading-5">
            {byArea ? 'ถนนในพื้นที่ที่เลือก เรียงจากที่ติดมากสุด · อัปเดตทุก 5 นาที' : 'อัปเดตทุก 1 นาที'}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 self-start sm:self-auto">
          {chip('all', `ทั้งหมด ${items.length}`)}
          {chip('congested', `รถติด ${countCongested}`)}
          {chip('free', `คล่องตัว ${countFree}`)}
          {countIncidents > 0 && chip('incidents', `มีเหตุ ${countIncidents}`)}
        </div>
      </div>

      {error && !data ? (
        <ErrorState message="โหลดข้อมูลถนนไม่สำเร็จ" onRetry={() => load()} retrying={loading} />
      ) : !data ? (
        <div className="flex flex-col gap-2">
          {byArea && slow && (
            <p role="status" className="text-sm text-ink-600">กำลังเตรียมข้อมูลถนนของพื้นที่นี้ ครั้งแรกอาจใช้เวลาถึง 1 นาที</p>
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {[1, 2, 3, 4, 5, 6].map((n) => (
              <Skeleton key={n} className="h-60" />
            ))}
          </div>
        </div>
      ) : !items.length ? (
        <p className="text-sm text-ink-500">พื้นที่นี้มีถนนสายหลักบนแผนที่จราจรน้อยเกินไป ยังสรุปไม่ได้</p>
      ) : (
        <ul className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-x-8">
          {visible.map((c) => {
            const hotspots = c.hotspots.slice(0, MAX_HOTSPOTS);
            const alts = (c.alternatives || []).slice(0, MAX_ALTS);
            const incident = c.incidents?.[0];
            return (
              <li key={c.id} className="flex flex-col gap-3 border-t border-[var(--c-border)] py-5">
                <div className="flex items-start justify-between gap-3">
                  <h4 className="min-w-0 text-base font-semibold text-[var(--c-ink)] leading-snug">{c.name}</h4>
                  <Badge tone={c.tone} dot={c.status === 'incident' || c.status === 'congested'} className="shrink-0">
                    {/* "คล่องตัว" above "รถติดรวม 6.9 กม." read as a contradiction */}
                    {c.status === 'free' && c.red_km >= 1 ? 'ส่วนใหญ่คล่อง' : c.status_label}
                  </Badge>
                </div>
                <p className="text-sm text-[var(--c-ink)]">{c.action}</p>
                {/* an incident line shows only when there is an incident (no officer advice on public cards) */}
                {incident && (
                  <p className="text-sm text-[var(--act-text)]">
                    <span className="font-semibold">เหตุตอนนี้: </span>{incident.title}
                  </p>
                )}
                <p className="text-xs text-[var(--c-muted)]">
                  {c.zone} · {c.red_km ? <>รถติดรวม <span className="num">{c.red_km}</span> กม.</> : 'ไม่มีช่วงที่รถติด'}
                </p>
                {hotspots.length > 0 && (
                  <div>
                    <p className="text-xs text-[var(--c-muted)] mb-1">จุดที่รถติดตอนนี้</p>
                    <ul className="flex flex-col gap-1">
                      {hotspots.map((s, i) => (
                        <li key={i} className="flex items-baseline gap-3 text-sm">
                          <span className="text-[var(--c-ink)] truncate min-w-0 flex-1" title={s.label}>{s.label}</span>
                          <span className="text-xs text-[var(--c-muted)] shrink-0"><span className="num">{s.km}</span> กม.</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <div>
                  <p className="text-xs text-[var(--c-muted)] mb-1">ทางเลี่ยง</p>
                  {alts.length ? (
                    <ul className="flex flex-col gap-1">
                      {alts.map((a) => (
                        <li key={a.name} className="flex items-baseline gap-3 text-sm">
                          <span className="text-[var(--c-ink)] truncate min-w-0 flex-1" title={a.name}>{a.name}</span>
                          <span className={`text-xs shrink-0 ${a.recommended ? 'text-[var(--ok-text)]' : 'text-[var(--watch-text)]'}`}>{a.recommended ? 'รถคล่อง' : 'รถชะลอตัว'}</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-[var(--c-muted)]">ยังไม่มีข้อมูลทางเลี่ยง</p>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {data && filtered.length > FIRST_CARDS && (
        <div className="flex justify-center">
          <Button size="sm" onClick={() => setShowAll((v) => !v)} aria-expanded={showAll}>
            {showAll ? 'แสดงน้อยลง' : `ดูทั้งหมด ${filtered.length} เส้นทาง`}
          </Button>
        </div>
      )}
    </Card>
  );
}
