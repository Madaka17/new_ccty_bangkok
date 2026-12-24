// การแจ้งน้ำท่วม: every flood report in the country in one list: Longdo Traffic in every province (relayed
// from iTIC / FM91: /api/flood/longdo?national=1), what people sent through Traffy Fondue in Bangkok in the
// last 6 h (/api/flood/reports) and through this site's report form (/api/flood/user-reports), flooded
// highways in every province from the Department of Highways HDMS (/api/flood/hdms?national=1) and JS100
// radio traffic news (/api/flood/js100), with the Qwen reading of the Traffy reports (TraffyAnalysisCard)
// below. Grouped by province and district, with search and province / district / state filters. Tab of the
// Water Forecast page.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { fetchFloodReports, fetchLongdoFloods, fetchHdmsFloods, fetchJs100Floods, fetchUserReports } from '../../lib/api.js';
import { Card, Badge, Button, SectionHeader, Skeleton, EmptyState } from '../dashboard/ui.jsx';
import { fmtNum } from '../dashboard/format.js';
import { leftOutNote, waterNow } from '../../lib/floodReports.js';
import TraffyAnalysisCard from '../dashboard/TraffyAnalysisCard.jsx';
import TraffyHistoryCard from './TraffyHistoryCard.jsx';

const POLL_MS = 60000;
const REPORTS_SHOWN = 3;   // per district, until the district is expanded
const NO_DISTRICT = 'ไม่ระบุเขต';
const SOURCES = {
  longdo: { label: 'ข่าวจราจร', tone: 'blue', hint: 'ข่าวน้ำท่วมจาก iTIC / FM91' },
  traffy: { label: 'คนแจ้ง (Traffy)', tone: 'neutral', hint: 'แจ้งผ่านแอป Traffy Fondue' },
  hdms: { label: 'กรมทางหลวง', tone: 'yellow', hint: 'เจ้าหน้าที่กรมทางหลวงแจ้ง' },
  js100: { label: 'จส.100', tone: 'blue', hint: 'ข่าวจราจรจากวิทยุ จส.100' },
  web: { label: 'แจ้งผ่านเว็บนี้', tone: 'neutral', hint: 'คนแจ้งผ่านหน้าแจ้งน้ำท่วมของเว็บนี้' },
};
const BKK = 'กรุงเทพมหานคร';
const NO_PROVINCE = 'ไม่ระบุจังหวัด';
// "จ.ปทุมธานี" / "จังหวัดปทุมธานี" in free text
const provinceInText = (text) => /(?:จ\.|จังหวัด)\s?([ก-๙]+)/.exec(text || '')?.[1] || '';
const STATE_TONE = { รอรับเรื่อง: 'red', กำลังดำเนินการ: 'yellow', 'ส่งต่อ(ใหม่)': 'yellow', เสร็จสิ้น: 'green', ยังมีน้ำท่วม: 'red', น้ำลดแล้ว: 'green' };
const SELECT = 'h-9 rounded-lg border border-slate-300 bg-white px-2 text-sm text-slate-700';
const agoTh = (ts) => {
  const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 1 ? 'เมื่อสักครู่' : m < 60 ? `${m} นาทีก่อน` : `${Math.floor(m / 60)} ชม. ${m % 60} นาทีก่อน`;
};

// The 50 Bangkok districts, to tell "เขตดอนเมือง" from "เขตทางหลวง" (highway zone) in free text
const BKK_DISTRICTS = ('พระนคร ป้อมปราบศัตรูพ่าย สัมพันธวงศ์ ดุสิต พญาไท ราชเทวี ดินแดง ห้วยขวาง วังทองหลาง ปทุมวัน บางรัก '
  + 'สาทร บางคอแหลม ยานนาวา คลองเตย วัฒนา พระโขนง บางนา สวนหลวง จตุจักร บางซื่อ ลาดพร้าว หลักสี่ ดอนเมือง สายไหม บางเขน '
  + 'บางกะปิ สะพานสูง บึงกุ่ม คันนายาว ลาดกระบัง ประเวศ มีนบุรี คลองสามวา หนองจอก ธนบุรี คลองสาน บางกอกใหญ่ บางกอกน้อย '
  + 'บางพลัด ตลิ่งชัน ทวีวัฒนา ภาษีเจริญ หนองแขม บางแค บางบอน บางขุนเทียน จอมทอง ราษฎร์บูรณะ ทุ่งครุ').split(' ');

// Group label for a report: "เขต<name>" for Bangkok, "อ.<name>" outside it. Longdo reports carry the
// place only inside the address text ("... แขวงสนามบิน เขตดอนเมือง ...", "... อ.ธัญบุรี จ.ปทุมธานี").
function districtOf(text) {
  const t = text || '';
  const bkk = BKK_DISTRICTS.find((d) => t.includes(`เขต${d}`) || t.includes(`เขต ${d}`));
  if (bkk) return `เขต${bkk}`;
  const m = /(?:อำเภอ|อ\.)\s?([^\s(),]+)/.exec(t);
  if (!m || m[1] === '-') return NO_DISTRICT;
  return BKK_DISTRICTS.includes(m[1]) ? `เขต${m[1]}` : `อ.${m[1]}`;   // Longdo also writes "อ.บางนา จ.กรุงเทพมหานคร"
}

// All feeds in one shape, newest first
function mergeReports(traffy, longdo, hdms, js100, web) {
  const rows = [];
  for (const f of longdo?.items || []) {
    if (f.contributor === 'DOH Admin') continue;   // the same tickets as the HDMS feed below
    rows.push({
      id: f.id, source: 'longdo', ts: f.ts, title: f.place || f.title, text: f.description,
      province: f.province || provinceInText(f.description) || NO_PROVINCE,
      district: districtOf(`${f.description || ''} ${f.place || ''}`), state: f.active ? 'ยังมีน้ำท่วม' : 'น้ำลดแล้ว',
      by: f.credit || null, url: f.lat && f.lng ? `https://www.google.com/maps?q=${f.lat},${f.lng}` : null, urlLabel: 'ดูแผนที่',
    });
  }
  for (const r of traffy?.items || []) {
    rows.push({
      id: r.id, source: 'traffy', ts: r.ts, title: null, text: r.text, province: BKK,
      district: r.district ? (BKK_DISTRICTS.includes(r.district) ? `เขต${r.district}` : `อ.${r.district}`) : NO_DISTRICT,
      depth: r.depth, state: r.state, photo: r.photo,
    });
  }
  for (const h of hdms?.items || []) {
    rows.push({
      id: h.id, source: 'hdms', ts: h.ts, title: h.place || h.title, province: h.province || NO_PROVINCE,
      text: [h.title, h.closure, h.lane_closure ? 'ปิดช่องจราจร' : null, h.relief].filter(Boolean).join(' · '),
      district: !h.amphoe ? NO_DISTRICT : h.province === 'กรุงเทพมหานคร' ? `เขต${h.amphoe}` : `อ.${h.amphoe}`,
      depth: h.depth_cm ? ` ${h.depth_cm} ซม.` : null, state: h.active ? 'ยังมีน้ำท่วม' : 'น้ำลดแล้ว',
      url: h.lat && h.lng ? `https://www.google.com/maps?q=${h.lat},${h.lng}` : null, urlLabel: 'ดูแผนที่',
      photo: h.photos?.[0]?.thumb, photoUrl: h.photos?.[0]?.url, photoCount: h.photos?.length || 0,
    });
  }
  for (const j of js100?.items || []) {
    rows.push({ id: j.id, source: 'js100', ts: j.ts, title: null, text: j.text, district: districtOf(j.text), province: provinceInText(j.text) || BKK });
  }
  for (const r of web?.items || []) {
    rows.push({
      id: `web-${r.id}`, source: 'web', ts: r.ts, title: r.note || 'คนแจ้งน้ำท่วม', text: r.ai_level_th ? `AI ดูรูปแล้ว: ${r.ai_level_th}` : '',
      district: r.district ? `${r.province === BKK ? 'เขต' : 'อ.'}${r.district}` : NO_DISTRICT, province: r.province || NO_PROVINCE, depth: r.depth_th, photo: r.photo,
      url: `https://www.google.com/maps?q=${r.lat},${r.lng}`, urlLabel: 'ดูแผนที่',
    });
  }
  return rows.sort((a, b) => (b.ts || 0) - (a.ts || 0));
}

// Filter the rows and group them by province / district, sorted by the chosen order (exported for tests)
export function groupReports(rows, { query, province, district, state, sort }) {
  const q = query.trim();
  const by = {};
  for (const r of rows) {
    if (province && r.province !== province) continue;
    if (district && r.district !== district) continue;
    if (state && r.state !== state) continue;
    if (q && !`${r.title || ''} ${r.text || ''}`.includes(q)) continue;
    (by[r.district === NO_DISTRICT ? r.province : `${r.province} · ${r.district}`] ||= []).push(r);
  }
  const out = Object.entries(by).map(([name, list]) => ({ name, list }));
  return sort === 'latest'
    ? out.sort((a, b) => (b.list[0].ts || 0) - (a.list[0].ts || 0))
    : out.sort((a, b) => b.list.length - a.list.length || b.list[0].ts - a.list[0].ts);
}

function ReportList({ rows, loading, updatedAt, traffyDown, traffyOldAt, leftOut }) {
  const [query, setQuery] = useState('');
  const [province, setProvince] = useState('');
  const [district, setDistrict] = useState('');
  const [state, setState] = useState('');
  const [sort, setSort] = useState('latest');   // latest: district with the newest report first; most: most reports first
  const [open, setOpen] = useState(null);

  const provinceCounts = useMemo(() => {
    const n = {};
    for (const r of rows) n[r.province] = (n[r.province] || 0) + 1;
    return Object.entries(n).sort((a, b) => b[1] - a[1]);
  }, [rows]);
  const districtNames = useMemo(
    () => [...new Set(rows.filter((r) => !province || r.province === province).map((r) => r.district))].sort((a, b) => a.localeCompare(b, 'th')),
    [rows, province],
  );
  const states = useMemo(() => [...new Set(rows.map((r) => r.state).filter(Boolean))], [rows]);

  const groups = useMemo(
    () => groupReports(rows, { query, province, district, state, sort }),
    [rows, query, province, district, state, sort],
  );
  const shown = groups.reduce((n, g) => n + g.list.length, 0);
  const filtered = query || province || district || state;

  return (
    <Card className="p-5">
      <SectionHeader
        id="flood-reports"
        title="เรื่องน้ำท่วมที่คนแจ้ง"
        description="ทั่วประเทศ จากข่าวจราจร (iTIC / FM91 / จส.100) กรมทางหลวง คนแจ้งผ่านเว็บนี้ และแอป Traffy Fondue (กรุงเทพฯ 6 ชม.) · ยังไม่ได้ตรวจสอบ"
      />
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <label htmlFor="report-q" className="sr-only">ค้นหาข้อความ</label>
        <input
          id="report-q"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="ค้นหา เช่น ชื่อถนน ซอย หมู่บ้าน"
          className="h-9 flex-1 min-w-[200px] rounded-lg border border-slate-300 bg-white px-3 text-sm"
        />
        <select aria-label="จังหวัด" value={province} onChange={(e) => { setProvince(e.target.value); setDistrict(''); }} className={SELECT}>
          <option value="">ทุกจังหวัด</option>
          {provinceCounts.map(([p, n]) => <option key={p} value={p}>{p} ({n})</option>)}
        </select>
        <select aria-label="เขตหรืออำเภอ" value={district} onChange={(e) => setDistrict(e.target.value)} className={SELECT}>
          <option value="">ทุกเขต/อำเภอ</option>
          {districtNames.map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
        <select aria-label="เรียงลำดับ" value={sort} onChange={(e) => setSort(e.target.value)} className={SELECT}>
          <option value="latest">ล่าสุดก่อน</option>
          <option value="most">แจ้งมากสุดก่อน</option>
        </select>
        <select aria-label="สถานะ" value={state} onChange={(e) => setState(e.target.value)} className={SELECT}>
          <option value="">ทุกสถานะ</option>
          {states.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        {filtered && <Button size="sm" onClick={() => { setQuery(''); setProvince(''); setDistrict(''); setState(''); }}>ล้าง</Button>}
      </div>
      <p className="text-xs text-slate-500 mt-2">
        แสดง {fmtNum(shown)} จาก {fmtNum(rows.length)} เรื่อง · {provinceCounts.length} จังหวัด · {groups.length} กลุ่ม{updatedAt ? ` · อัปเดต ${agoTh(updatedAt)}` : ''}
      </p>
      {!loading && traffyDown && rows.length > 0 && (
        <p role="status" className="mt-2 rounded-lg px-3 py-2 text-xs text-amber-800 bg-amber-50 border border-amber-200">
          ยังโหลดเรื่องจาก Traffy ไม่ได้ ระบบจะลองใหม่เอง ตอนนี้แสดงเฉพาะเรื่องจากแหล่งอื่น
        </p>
      )}
      {!loading && leftOut && <p className="mt-2 text-xs text-slate-500">{leftOut}</p>}
      {!loading && traffyOldAt && (
        <p role="status" className="mt-2 rounded-lg px-3 py-2 text-xs text-amber-800 bg-amber-50 border border-amber-200">
          อัปเดตเรื่องจาก Traffy รอบล่าสุดไม่สำเร็จ ที่เห็นเป็นเรื่องที่โหลดไว้ {agoTh(traffyOldAt)}
        </p>
      )}

      {loading ? (
        <div className="mt-3 space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14" />)}</div>
      ) : groups.length === 0 ? (
        <EmptyState
          title={rows.length ? 'ไม่พบเรื่องที่ค้นหา' : traffyDown ? 'ยังโหลดเรื่องจาก Traffy ไม่ได้' : 'ยังไม่มีคนแจ้งน้ำท่วม'}
          description={rows.length ? 'ลองเปลี่ยนคำค้นหรือเลือกทุกจังหวัด' : traffyDown ? 'ระบบจะลองใหม่เอง' : 'ช่วงนี้ยังไม่มีเรื่องน้ำท่วม'}
        />
      ) : (
        <div className="mt-3 grid grid-cols-1 lg:grid-cols-2 gap-3">
          {groups.map((g) => (
            <section key={g.name} className="min-w-0">
              <p className="text-xs font-semibold text-slate-700 mb-1">{g.name} · {g.list.length} เรื่อง</p>
              <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                {(open === g.name ? g.list : g.list.slice(0, REPORTS_SHOWN)).map((r) => (
                  <li key={r.id} className="p-2.5 flex gap-3">
                    {r.photo && (r.photoUrl ? (
                      <a href={r.photoUrl} target="_blank" rel="noopener noreferrer" className="relative shrink-0" aria-label={`ดูรูปเต็ม${r.photoCount > 1 ? ` (${r.photoCount} รูป)` : ''}`}>
                        <img src={r.photo} alt="" loading="lazy" referrerPolicy="no-referrer" className="w-16 h-16 rounded-md object-cover" />
                        {r.photoCount > 1 && <span className="absolute bottom-0.5 right-0.5 rounded bg-black/60 px-1 text-[10px] font-medium text-white">{r.photoCount}</span>}
                      </a>
                    ) : <img src={r.photo} alt="" loading="lazy" className="w-16 h-16 rounded-md object-cover shrink-0" />)}
                    <div className="min-w-0 flex-1">
                      {r.title && <p className="text-sm font-medium text-slate-900 leading-5">{r.title}</p>}
                      {r.text && <p className={`leading-5 line-clamp-2 ${r.title ? 'text-xs text-slate-600' : 'text-sm text-slate-900'}`}>{r.text}</p>}
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mt-1 text-xs text-slate-500">
                        <Badge tone={SOURCES[r.source].tone}>{SOURCES[r.source].label}</Badge>
                        {r.ts && <span>{agoTh(r.ts)}</span>}
                        {r.depth && <span>ระดับ{r.depth}</span>}
                        {r.state && <Badge tone={STATE_TONE[r.state] || 'neutral'}>{r.state}</Badge>}
                        {r.by && <span>โดย {r.by}</span>}
                        {r.url && <a href={r.url} target="_blank" rel="noopener noreferrer" className="text-blue-700 hover:underline">{r.urlLabel}</a>}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
              {g.list.length > REPORTS_SHOWN && (
                <button type="button" onClick={() => setOpen(open === g.name ? null : g.name)} className="cursor-pointer mt-1 text-xs text-blue-700 hover:underline">
                  {open === g.name ? 'แสดงน้อยลง' : `ดูอีก ${g.list.length - REPORTS_SHOWN} เรื่อง`}
                </button>
              )}
            </section>
          ))}
        </div>
      )}
    </Card>
  );
}

export default function CitizenReportsSection({ isActive }) {
  const [traffy, setTraffy] = useState(null);
  const [traffyFailed, setTraffyFailed] = useState(false);   // this page's last request for Traffy failed
  const [longdo, setLongdo] = useState(null);
  const [hdms, setHdms] = useState(null);
  const [js100, setJs100] = useState(null);
  const [web, setWeb] = useState(null);

  const load = useCallback(() => {
    // one feed failing must not hide the other: a failure counts as an empty list
    fetchFloodReports()
      .then((r) => {
        setTraffy(waterNow(r));
        setTraffyFailed(false);
      })
      .catch(() => {
        setTraffy((x) => x || { items: [] });
        setTraffyFailed(true);
      });
    fetchLongdoFloods({ national: true }).then(setLongdo).catch(() => setLongdo((x) => x || { items: [] }));
    fetchHdmsFloods({ national: true }).then(setHdms).catch(() => setHdms((x) => x || { items: [] }));
    fetchUserReports().then(setWeb).catch(() => setWeb((x) => x || { items: [] }));
    fetchJs100Floods().then(setJs100).catch(() => setJs100((x) => x || { items: [] }));
  }, []);

  useEffect(() => {
    if (!isActive) return;
    load();
    const id = setInterval(load, POLL_MS);
    return () => clearInterval(id);
  }, [isActive, load]);

  const rows = useMemo(() => mergeReports(traffy, longdo, hdms, js100, web), [traffy, longdo, hdms, js100, web]);
  const updatedAt = Math.max(traffy?.updated_at || 0, longdo?.updated_at || 0, hdms?.updated_at || 0, js100?.updated_at || 0) || null;
  // Traffy has never answered (server just started, or the API is down): its empty list is not "no reports"
  const traffyDown = traffy !== null && !traffy.updated_at;
  // Traffy answered before but the latest update failed (on the server, or this page's request): old reports on show
  const traffyOldAt = traffy?.updated_at && (traffy.error || traffyFailed) ? traffy.updated_at : null;

  return (
    <div className="flex flex-col gap-4">
      <ReportList rows={rows} loading={traffy === null || longdo === null || hdms === null || js100 === null} updatedAt={updatedAt} traffyDown={traffyDown} traffyOldAt={traffyOldAt} leftOut={leftOutNote(traffy)} />
      <TraffyAnalysisCard isActive={isActive} />
      <TraffyHistoryCard isActive={isActive} />
    </div>
  );
}
