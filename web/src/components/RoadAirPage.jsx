// PM2.5 by road: how dusty each road is now, and whether the 24 h outlook passes the threshold.
import { useEffect, useRef, useState } from 'react';
import { fetchRoadAir } from '../lib/api.js';
import { airAdvice, band } from '../lib/air.js';
import { findRoads, riskLine } from '../lib/roadAir.js';
import { Card, ErrorState, FOCUS, Skeleton } from './dashboard/ui.jsx';
import { PageHeader } from './dashboard/primitives.jsx';
import { fmtDateTime, fmtTime } from './dashboard/format.js';
import { LevelPill, OutlookChart } from './AirPage.jsx';

const POLL_MS = 600000;
const RETRY_MS = 15000;   // while there is no answer yet

export default function RoadAirPage({ isActive }) {
  const [data, setData] = useState(null);       // /api/air/roads, null until the first ready answer
  const [status, setStatus] = useState('loading'); // loading | calc | ok | error
  const [query, setQuery] = useState('');
  const [openId, setOpenId] = useState(null);
  const haveData = useRef(false);

  useEffect(() => {
    if (!isActive) return;
    let alive = true;
    let timer;
    const tick = () => {
      fetchRoadAir()
        .then((d) => {
          if (!alive) return;
          if (d) { haveData.current = true; setData(d); setStatus('ok'); } else setStatus((s) => (s === 'ok' ? 'ok' : 'calc'));
        })
        // A failed poll keeps the last good answer
        .catch(() => alive && setStatus((s) => (s === 'ok' ? 'ok' : 'error')))
        // One timer at a time: the next ask is set only after this one has settled
        .finally(() => { if (alive) timer = setTimeout(tick, haveData.current ? POLL_MS : RETRY_MS); });
    };
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [isActive]);

  const roads = data?.roads || [];
  const shown = findRoads(roads, query);

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="ฝุ่นรายถนน"
        description={data ? `ข้อมูลรอบ ${fmtDateTime(data.data_ts)} จาก ${data.stations} สถานี` : status === 'loading' ? 'กำลังโหลดข้อมูล' : undefined}
      />

      {!data && status === 'error' && <ErrorState message="โหลดข้อมูลฝุ่นรายถนนไม่สำเร็จ ระบบจะลองใหม่เอง" />}
      {!data && status === 'calc' && <Card role="status" className="p-4 text-sm text-slate-700">กำลังคำนวณ รอสักครู่</Card>}
      {!data && status === 'loading' && <Skeleton className="h-40" />}

      {data && (
        <>
          <Card className="p-4">
            <p className="text-[15px] font-semibold text-slate-900">
              {riskLine(roads)}
            </p>
            <p className="text-xs text-slate-500 mt-1">เกณฑ์คือค่าเฉลี่ย 24 ชม. เกิน 37.5 ไมโครกรัมต่อลูกบาศก์เมตร</p>
          </Card>

          <div>
            <label htmlFor="road-search" className="sr-only">ค้นหาถนนหรือเขต</label>
            <input
              id="road-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="ค้นหาถนนหรือเขต"
              className={`h-11 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 placeholder:text-slate-500 ${FOCUS}`}
            />
          </div>

          {shown.length === 0 && <p role="status" className="text-sm text-slate-700">ไม่พบถนนที่ค้นหา</p>}

          <ul className="flex flex-col gap-2">
            {shown.map((r) => {
              const open = openId === r.id;
              // District, then the section unless the road name already has it
              const where = [r.district && `เขต${r.district}`, r.section && !(r.name || '').includes(r.section) && r.section].filter(Boolean).join(' · ');
              const now = r.now != null ? band(r.now) : null;
              const worst = Math.max(...[r.now, r.avg24].filter((v) => v != null), -Infinity);
              const hours = (r.hours || []).filter((h) => typeof h.pm25 === 'number');
              return (
                <li key={r.id} className="rounded-xl border border-slate-200 bg-white overflow-hidden">
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => setOpenId(open ? null : r.id)}
                    className={`cursor-pointer w-full min-h-14 px-4 py-3 text-left flex items-center justify-between gap-3 hover:bg-slate-50 ${FOCUS}`}
                  >
                    <span className="min-w-0">
                      <span className="block text-sm font-semibold text-slate-900">{r.name}</span>
                      {where && <span className="block text-xs text-slate-600">{where}</span>}
                      <span className="block text-xs text-slate-600">เฉลี่ย 24 ชม. {r.avg24 ?? '—'}</span>
                      <span className="block text-xs text-slate-600">
                        {r.chance != null ? `โอกาสเกินเกณฑ์ ${r.chance}%` : 'ยังบอกโอกาสไม่ได้'}
                      </span>
                    </span>
                    <span className="shrink-0 flex flex-col items-end gap-1">
                      {now && <LevelPill color={now.color} level={now.level}>{now.label}</LevelPill>}
                      <span className="text-xs text-slate-600" title="ไมโครกรัมต่อลูกบาศก์เมตร">
                        ตอนนี้ <span className="text-lg font-semibold tabular-nums text-slate-900">{r.now ?? '—'}</span>
                      </span>
                    </span>
                  </button>

                  {open && (
                    <div className="border-t border-slate-200 px-4 py-3 flex flex-col gap-3">
                      {worst > -Infinity && <p className="text-sm text-slate-700">{airAdvice(band(worst).level)}</p>}
                      {hours.length >= 2 && (
                        <div>
                          <p className="text-xs text-slate-600 mb-1">ย้อนหลัง 24 ชม. และคาดการณ์ 48 ชม. (ค่าเฉลี่ย 24 ชม.)</p>
                          <OutlookChart hours={hours} now={data.data_ts} label={`กราฟฝุ่นเฉลี่ย 24 ชม. ของ${r.name}`} />
                        </div>
                      )}
                      {r.peak?.pm25 != null && (
                        <p className="text-sm text-slate-700">สูงสุดใน 24 ชม. ข้างหน้า {r.peak.pm25} เวลา {fmtTime(r.peak.t)} น.</p>
                      )}
                      {r.yesterday != null && <p className="text-sm text-slate-700">เมื่อวานเวลานี้ {r.yesterday}</p>}
                      {r.nearest?.length > 0 && (
                        <div>
                          <p className="text-xs text-slate-600">สถานีใกล้เคียง (ค่าเฉลี่ย 24 ชม.)</p>
                          <ul className="mt-1 flex flex-col gap-1 text-sm">
                            {r.nearest.map((s, i) => (
                              <li key={`${s.name}-${i}`} className="flex justify-between gap-3">
                                <span className="min-w-0 text-slate-800">{s.name}</span>
                                <span className="shrink-0 tabular-nums text-slate-600">{s.km ?? '—'} กม. · {s.pm25 ?? '—'}</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>

          <p className="text-xs text-slate-500">
            {`ค่าบนถนนคำนวณจากสถานีใกล้เคียง ไม่ได้วัดบนถนนโดยตรง${data.mae != null ? ` คลาดเคลื่อนเฉลี่ย ±${data.mae}` : ''} · ข้อมูล: กรมควบคุมมลพิษ, กทม., Open-Meteo · แนวถนน © OpenStreetMap`}
          </p>
        </>
      )}
    </div>
  );
}
