import { ROAD_LEVEL } from './format.js';

// The five most jammed roads now (Longdo, /api/traffic/summary "congested"), each with how long the jam is,
// and a level pill. The list counts only continuous red stretches of at least 0.5 km. A road
// whose nearby BMA cameras count few cars stays, with a note: the camera may face the free side.
const LEVEL = {
  red: { label: 'ติดมาก', tone: 'tone-red' },
  yellow: { label: 'ติดปานกลาง', tone: 'tone-yellow' },
  green: { label: 'โล่ง', tone: 'tone-green' },
  neutral: { label: 'ไม่มีข้อมูล', tone: 'tone-neutral' },
};

export default function AvoidRoadsCard({ summary, onNavigate }) {
  const rows = (summary?.congested || []).slice(0, 5);
  return (
    <section aria-labelledby="avoid-h" className="h-full min-w-0 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-5 sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="avoid-h" className="text-lg font-bold">ถนนที่ควรเลี่ยงตอนนี้</h2>
        {onNavigate && (
          <button type="button" onClick={() => onNavigate('map')} className="cursor-pointer min-h-11 text-[15px] font-semibold text-[var(--c-primary)] hover:underline underline-offset-4">
            ดูทุกสาย
          </button>
        )}
      </div>
      {!summary?.ready ? (
        <p className="mt-4 text-sm text-[var(--c-muted)]">กำลังโหลดข้อมูลรถติด...</p>
      ) : rows.length === 0 ? (
        <p className="mt-4 text-sm text-[var(--c-muted)]">ตอนนี้ไม่มีถนนที่รถติดมาก</p>
      ) : (
        <ol className="mt-2">
          {rows.map((r, i) => {
            const lv = LEVEL[ROAD_LEVEL[r.level] || 'neutral'];
            return (
              <li key={r.name} className={`${lv.tone} flex items-center gap-3 py-3 border-t border-[var(--c-border)] first:border-t-0`}>
                <span className="num w-7 shrink-0 text-[15px] font-semibold text-[var(--c-muted)] text-right">{i + 1}</span>
                <span className="flex-1 min-w-0">
                  <span className="block truncate text-base font-semibold" title={r.name}>{r.name}</span>
                  <span className="block text-sm text-[var(--c-muted)]">{r.jam_km ? `ติด ${r.jam_km} กม.` : `ช่วงที่มีข้อมูล ${r.length_km} กม.`}</span>
                  {['clear', 'partial'].includes(r.camera?.state) && <span className="block text-sm text-[var(--c-muted)]">กล้องบางจุดเห็นรถโล่ง อาจติดฝั่งเดียว</span>}
                </span>
                <span className="inline-flex shrink-0 items-center gap-2 rounded-full px-3 py-1 text-sm font-semibold bg-[var(--t-tint)] text-[var(--t-text)]">
                  <span aria-hidden="true" className="w-2 h-2 rounded-full bg-[var(--t-ring)]" />
                  {lv.label}
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
