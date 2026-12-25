import { useEffect, useState } from 'react';
import { fetchBestTime } from '../../lib/api.js';
import { hourRange, todayDayType } from '../../lib/bestTime.js';

const RETRY_MS = 30000;
const ROWS = [['morning', 'เช้า'], ['evening', 'เย็น']];

// ออกกี่โมงดี on the home page: the quietest and the busiest commute hour for all Bangkok. The details hold the full
// chart and the road picker (BestTimeCard.jsx).
export default function LeaveTime({ isActive }) {
  const [commute, setCommute] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!isActive) return undefined;
    let alive = true;
    let retry = null;
    const load = () => fetchBestTime('', todayDayType())
      .then((d) => { if (alive) { setCommute(d.commute || {}); setFailed(false); } })
      .catch(() => { if (alive) { setFailed(true); retry = setTimeout(load, RETRY_MS); } });
    load();
    return () => { alive = false; clearTimeout(retry); };
  }, [isActive]);
  const rows = ROWS.filter(([k]) => commute?.[k]?.best);

  return (
    <section aria-labelledby="leave-h">
      <h2 id="leave-h" className="text-2xl">ออกกี่โมงดี</h2>
      {rows.length === 0 ? (
        <p className="mt-3 text-sm text-[var(--c-muted)]">{failed ? 'โหลดข้อมูลไม่สำเร็จ' : commute ? 'ข้อมูลยังไม่พอ' : 'กำลังโหลดข้อมูล...'}</p>
      ) : (
        <dl className="mt-1">
          {rows.map(([k, label]) => {
            const { best, worst } = commute[k];
            return (
              <div key={k} className="flex flex-wrap items-baseline gap-x-4 py-4 border-b border-[var(--c-border)]">
                <dt className="w-10 text-base">{label}</dt>
                <dd className="num text-2xl font-bold">{hourRange(best)}</dd>
                {worst && worst.from !== best.from && <dd className="ml-auto text-sm text-[var(--c-muted)]">เลี่ยง <span className="num">{hourRange(worst)}</span></dd>}
              </div>
            );
          })}
        </dl>
      )}
    </section>
  );
}
