// Ranked PM2.5 rows (bar + value): the district card and the province card share this list look
export function RankList({ rows, max }) {
  return (
    <ul className="mt-3 flex flex-col gap-2">
      {rows.map((r) => (
        <li key={r.name} className="grid grid-cols-[minmax(0,6rem)_1fr_auto] items-center gap-2 text-sm">
          <span className="truncate text-slate-800" title={r.title ?? r.name}>{r.name}</span>
          <span className="h-2 rounded-full bg-slate-100 overflow-hidden">
            <span className="block h-full rounded-full" style={{ width: `${(r.pm25 / max) * 100}%`, backgroundColor: r.color }} />
          </span>
          <span className="text-xs text-slate-700 whitespace-nowrap" title="ไมโครกรัมต่อลูกบาศก์เมตร">
            <span className="font-semibold tabular-nums text-slate-900">{r.pm25}</span> {r.label}
          </span>
        </li>
      ))}
    </ul>
  );
}
