import { ROAD_LEVEL } from './format.js';

// The five most jammed roads now (Longdo, /api/traffic/summary "congested"): the km of jam on a distance plate, the
// road and how bad it is. The list counts only continuous red stretches of at least 0.5 km. A road whose nearby
// BMA cameras count few cars stays, with a note: the camera may face the free side.
const LEVEL = {
  red: { label: 'ติดมาก', tone: 'tone-red' },
  yellow: { label: 'ติดปานกลาง', tone: 'tone-yellow' },
  green: { label: 'โล่ง', tone: 'tone-green' },
  neutral: { label: 'ไม่มีข้อมูล', tone: 'tone-neutral' },
};

export default function AvoidRoadsCard({ summary, onNavigate }) {
  const rows = (summary?.congested || []).slice(0, 5);
  return (
    <section aria-labelledby="avoid-h" className="min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="avoid-h" className="text-2xl">ถนนที่ควรเลี่ยงตอนนี้</h2>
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
        <ol className="mt-1">
          {rows.map((r) => {
            const lv = LEVEL[ROAD_LEVEL[r.level] || 'neutral'];
            return (
              <li key={r.name} className={`${lv.tone} flex items-center gap-4 min-h-16 py-2 border-b border-[var(--c-border)]`}>
                {r.jam_km > 0 && <span className="km-plate num shrink-0 text-xl font-bold">{r.jam_km}<span className="text-sm font-medium"> กม.</span></span>}
                <span className="flex-1 min-w-0">
                  <span className="block truncate text-base font-semibold" title={r.name}>{r.name}</span>
                  {!r.jam_km && <span className="block text-sm text-[var(--c-muted)]">ช่วงที่มีข้อมูล {r.length_km} กม.</span>}
                  {['clear', 'partial'].includes(r.camera?.state) && <span className="block text-sm text-[var(--c-muted)]">กล้องบางจุดเห็นรถโล่ง อาจติดฝั่งเดียว</span>}
                </span>
                <span className="shrink-0 text-base font-semibold text-[var(--t-text)]">{lv.label}</span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
