import { useEffect, useId, useState } from 'react';
import { Card, SectionHeader, Segmented, Skeleton, ErrorState } from './ui.jsx';
import { fetchBestTime } from '../../lib/api.js';
import { todayDayType, hourRange, LEVEL_TH } from '../../lib/bestTime.js';

// ออกกี่โมงดี: the hour with the fewest cars (free-flowing) and the busiest hour on a road, from the hourly
// car-count profile of the BMA cameras. The bars use the tone classes so light and dark themes share one palette;
// they are toned down except the current hour, so the eye lands on now.
const LEVEL_TONE = { free: 'tone-green', moderate: 'tone-yellow', heavy: 'tone-red' };
const DAY_OPTIONS = [['workday', 'วันทำงาน'], ['weekend', 'เสาร์-อาทิตย์']];
const MAX_BAR_PX = 112; // bar area height; the tallest bar fills it
const QUIET_BAR = 'bg-[color-mix(in_srgb,var(--t-ring)_45%,var(--c-surface))]';
// The commute windows, shown above the bars: the answer, then the chart behind it (start hours 06-09 and 16-19)
const COMMUTE_ROWS = [
  ['morning', 'ช่วงเช้า', '06:00–10:00'],
  ['evening', 'ช่วงเย็น', '16:00–20:00'],
];

// Current hour in Bangkok (UTC+7)
const bkkHour = (date = new Date()) => (date.getUTCHours() + 7) % 24;

export default function BestTimeCard({ isActive }) {
  const [road, setRoad] = useState('');
  const [day, setDay] = useState(() => todayDayType());
  const [data, setData] = useState(null);
  // The road list is kept apart from `data` so the select keeps its options and value while loading or after an error
  const [roads, setRoads] = useState([]);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);
  const [retryTick, setRetryTick] = useState(0);
  const selectId = useId();

  // No polling: the profile changes hourly. Refetch on each picker change, and when the page becomes active.
  // Each request clears the previous bars, so stale bars never sit under a changed picker.
  useEffect(() => {
    if (!isActive) return undefined;
    let live = true;
    setLoading(true);
    setData(null);
    setError(false);
    fetchBestTime(road, day)
      .then((d) => {
        if (!live) return;
        setData(d);
        if (d.roads?.length) setRoads(d.roads);
      })
      .catch(() => live && setError(true))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [road, day, isActive, retryTick]);

  const hours = data?.hours || [];
  const values = hours.map((h) => h.avg).filter((v) => typeof v === 'number');
  const max = values.length ? Math.max(...values) : 0;
  const now = bkkHour();
  const commute = data?.commute;
  const anyWindow = COMMUTE_ROWS.some(([key]) => commute?.[key]?.best);

  return (
    <Card className="p-4 sm:p-5 flex flex-col gap-4" aria-labelledby={`${selectId}-title`}>
      <SectionHeader
        id={`${selectId}-title`}
        title="ออกกี่โมงดี"
        description={data ? `ช่วงที่รถน้อยและรถมาก จากกล้อง กทม. ${data.days_of_data} วัน` : 'ช่วงที่รถน้อยและรถมาก จากกล้อง กทม.'}
      />

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        <label htmlFor={selectId} className="sr-only">เลือกถนน</label>
        <select
          id={selectId}
          value={road}
          onChange={(e) => setRoad(e.target.value)}
          style={{ backgroundColor: 'var(--c-surface)', color: 'var(--c-ink)', borderColor: 'var(--c-border)' }}
          className="min-w-0 max-w-full w-full sm:w-80 h-11 sm:h-9 rounded-md border px-2 text-sm"
        >
          <option value="">ทั้งกรุงเทพฯ</option>
          {roads.map((r) => (
            <option key={r.road} value={r.road}>{`${r.road} (${r.cameras} กล้อง)`}</option>
          ))}
        </select>
        <Segmented label="เลือกวัน" options={DAY_OPTIONS} value={day} onChange={setDay} />
      </div>

      {error ? (
        <ErrorState message="โหลดข้อมูลไม่สำเร็จ" onRetry={() => setRetryTick((n) => n + 1)} retrying={loading} />
      ) : !data ? (
        <Skeleton className="h-40" />
      ) : (
        <>
          {anyWindow ? (
            <dl className="grid grid-cols-1 sm:grid-cols-2 border-y border-[var(--c-border)] divide-y sm:divide-y-0 sm:divide-x divide-[var(--c-border)]">
              {COMMUTE_ROWS.map(([key, label, span]) => {
                const { best, worst } = commute[key] || {};
                return (
                  <div key={key} className="py-3 sm:px-5 sm:first:pl-0 flex flex-col gap-1">
                    <dt className="text-xs text-[var(--c-muted)]">{label} <span className="num">{span}</span></dt>
                    {best ? (
                      <>
                        <dd className="flex items-baseline justify-between gap-3 text-base font-semibold text-[var(--ok-text)]">
                          รถน้อยที่สุด <span className="num">{hourRange(best)}</span>
                        </dd>
                        {worst && worst.from !== best.from && (
                          <dd className="flex items-baseline justify-between gap-3 text-sm text-[var(--c-muted)]">
                            ควรเลี่ยง <span className="num">{hourRange(worst)}</span>
                          </dd>
                        )}
                      </>
                    ) : (
                      <dd className="text-sm text-[var(--c-muted)]">ข้อมูลยังไม่พอ</dd>
                    )}
                  </div>
                );
              })}
            </dl>
          ) : (
            <p className="text-sm text-[var(--c-muted)]">ข้อมูลยังไม่พอ ลองเลือกถนนอื่นหรือทั้งกรุงเทพฯ</p>
          )}

          <div>
            <div className="flex items-end gap-1" style={{ height: MAX_BAR_PX }}>
              {hours.map((h) => {
                const isNow = h.h === now;
                const label = `${String(h.h).padStart(2, '0')}:00 ${LEVEL_TH[h.level] || 'ไม่มีข้อมูล'}${isNow ? ' (ตอนนี้)' : ''}`;
                const has = typeof h.avg === 'number';
                return (
                  <div
                    key={h.h}
                    role="img"
                    aria-label={label}
                    title={label}
                    className={`flex-1 min-w-0 rounded-t-[4px] ${
                      has ? `${LEVEL_TONE[h.level] || 'tone-neutral'} ${isNow ? 'bg-[var(--t-ring)]' : QUIET_BAR}` : 'border border-dashed border-[var(--c-border-strong)]'
                    }`}
                    style={{ height: has ? Math.max(4, (h.avg / (max || 1)) * MAX_BAR_PX) : 8 }}
                  />
                );
              })}
            </div>
            <div className="mt-1 flex gap-1 border-t border-[var(--c-border)] pt-1">
              {hours.map((h) => (
                <span
                  key={h.h}
                  className={`num flex-1 min-w-0 text-center text-xs ${h.h === now ? 'font-semibold text-[var(--c-ink)]' : 'text-[var(--c-muted)]'} ${h.h % 2 && h.h !== now ? 'invisible sm:visible' : ''}`}
                >
                  {String(h.h).padStart(2, '0')}
                </span>
              ))}
            </div>
          </div>

          <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--c-muted)]">
            {Object.entries(LEVEL_TH).map(([level, text]) => (
              <span key={level} className={`${LEVEL_TONE[level]} inline-flex items-center gap-1.5`}>
                <span className={`w-2.5 h-2.5 rounded-sm ${QUIET_BAR}`} aria-hidden="true" />
                {text}
              </span>
            ))}
            {hours.some((h) => h.h === now) && <span>แท่งสว่าง = ชั่วโมงนี้</span>}
          </p>
        </>
      )}
    </Card>
  );
}
