// PROTOTYPE, throwaway. Question: what should the home page look like? Three directions with live data, ?variant=a|b|c:
//   a  ป้ายทางด่วน   the answer is a road sign, warnings are Thai yellow diamond signs
//   b  แผนที่นำ      the live map fills the screen, the answer sits in one panel beside it
//   c  ท้องฟ้าวันนี้   one sentence under the sky of the hour, with a slider to pick when to leave
import { lazy, Suspense, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../index.css';
import './prototype.css';
import useCity from './useCity.js';
import { hourRange, LEVEL_TH } from '../lib/bestTime.js';
import { fmtTime } from '../components/dashboard/format.js';

const CityMap = lazy(() => import('./CityMap.jsx'));
const NAV = [['ภาพรวม', '/prototype.html'], ['แผนที่', '/#/map'], ['น้ำท่วม', '/#/water'], ['กล้องสด', '/#/cameras'], ['แจ้งเตือน', '/#/alerts'], ['ถาม AI', '/#/ai']];
const ICON = {
  traffic: 'M5 16v-4l2-5h10l2 5v4M4 16h16M6 16v2M18 16v2M8 13h.01M16 13h.01',
  incident: 'M12 4v9M12 17.5v.01',
  water: 'M3 9c2 0 2 1.5 4.5 1.5S10 9 12 9s2 1.5 4.5 1.5S19 9 21 9M3 15c2 0 2 1.5 4.5 1.5S10 15 12 15s2 1.5 4.5 1.5S19 15 21 15',
  report: 'M5 5h14v10H11l-4 4v-4H5z',
  weather: 'M7 17a4 4 0 0 1 .5-8 5 5 0 0 1 9.5 1.5A3.3 3.3 0 0 1 17 17z',
  air: 'M4 9h10a2.5 2.5 0 1 0-2.5-2.5M4 13h14a2.5 2.5 0 1 1-2.5 2.5M4 17h6',
};
const Icon = ({ id, size = 24 }) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICON[id]} /></svg>
);
const TONE_TH = { green: 'ปกติ', yellow: 'ระวัง', red: 'ระวังมาก', neutral: 'รอข้อมูล' };
const bkkHour = () => (new Date().getUTCHours() + 7) % 24;

/* ---------------------------------------------------------------- a: road signs */
function VariantA({ city }) {
  const { verdict, items, roads, best } = city;
  const care = verdict.care;
  const calm = items.filter((i) => !care.includes(i));
  return (
    <div className="va">
      <header className="va-top">
        <a className="va-brand" href="/prototype.html">BKK StreetSmart</a>
        <nav>{NAV.slice(1).map(([t, h]) => <a key={t} href={h}>{t}</a>)}</nav>
        <a className="va-sos" href="tel:1669">ฉุกเฉิน 1669</a>
      </header>

      <section className={`va-sign tone-${verdict.tone}`}>
        <div className="va-face">
          <p>ตอนนี้ออกไปได้ไหม</p>
          <h1>{verdict.label}</h1>
          <p className="va-head">{verdict.headline.replace(/^ระวัง: /, '')}</p>
          <p className="va-time">ข้อมูล {fmtTime(city.updatedAt)} น.</p>
        </div>
      </section>

      <section className="va-mid">
        {care.length > 0 && (
          <ul className="va-warn">
            {care.map((i) => (
              <li key={i.id}>
                <a href={i.href}>
                  <span className="va-diamond"><span><Icon id={i.id} size={44} /></span></span>
                  <b>{i.a}</b>
                  <small>{i.q} · {i.ago}</small>
                </a>
              </li>
            ))}
          </ul>
        )}
        <ul className="va-calm">
          {calm.map((i) => (
            <li key={i.id}><a href={i.href}><Icon id={i.id} /><span>{i.q}</span><b>{i.a}</b></a></li>
          ))}
        </ul>
      </section>

      <section className="va-two">
        <div>
          <h2>ถนนที่ควรเลี่ยง</h2>
          <ol className="va-roads">
            {roads.map((r) => (
              <li key={r.name}><span className="va-plate">{r.red_km}<small>กม.</small></span><span>{r.name}</span><em>{r.level === 'ติดขัด' ? 'ติดมาก' : 'ติดบางช่วง'}</em></li>
            ))}
          </ol>
        </div>
        <div>
          <h2>ออกกี่โมงดี</h2>
          {[['morning', 'เช้า'], ['evening', 'เย็น']].map(([k, t]) => best?.commute?.[k]?.best && (
            <p key={k} className="va-when"><span>{t}</span><b>{hourRange(best.commute[k].best)}</b><small>เลี่ยง {hourRange(best.commute[k].worst)}</small></p>
          ))}
          <a className="va-ask" href="/#/ai">ถาม AI เรื่องถนนที่จะไป</a>
        </div>
      </section>
    </div>
  );
}

/* ---------------------------------------------------------------- b: the map leads */
function VariantB({ city }) {
  const { verdict, items, roads } = city;
  const [picked, setPicked] = useState(null);
  return (
    <div className="vb">
      <div className="vb-map">
        <Suspense fallback={<p className="vb-wait">กำลังโหลดแผนที่...</p>}><CityMap roads={roads} picked={picked} /></Suspense>
        <p className="vb-key"><i style={{ background: '#1e9e53' }} />คล่อง <i style={{ background: '#f0a500' }} />ชะลอ <i style={{ background: '#d92d20' }} />ติด</p>
      </div>
      <aside className="vb-panel">
        <header><a href="/prototype.html">BKK StreetSmart</a><a className="vb-sos" href="tel:1669">ฉุกเฉิน</a></header>
        <section className={`vb-answer tone-${verdict.tone}`}>
          <h1>{verdict.label}</h1>
          <p>{verdict.headline.replace(/^ระวัง: /, '')}</p>
        </section>
        <ul className="vb-checks">
          {items.map((i) => (
            <li key={i.id} className={`tone-${i.tone}`}><a href={i.href}><small>{i.short}</small><b>{i.a}</b></a></li>
          ))}
        </ul>
        <section>
          <h2>ถนนที่ควรเลี่ยง <small>แตะเพื่อดูบนแผนที่</small></h2>
          <ol className="vb-roads">
            {roads.map((r, n) => (
              <li key={r.name}>
                <button type="button" aria-pressed={picked === r.name} onClick={() => { setPicked(r.name); window.scrollTo({ top: 0, behavior: 'smooth' }); }}><i>{n + 1}</i><span>{r.name}</span><b>{r.red_km} กม.</b></button>
              </li>
            ))}
          </ol>
        </section>
        <nav>{NAV.slice(1).map(([t, h]) => <a key={t} href={h}>{t}</a>)}</nav>
      </aside>
    </div>
  );
}

/* ---------------------------------------------------------------- c: the sky of the hour */
const NIGHT = ['#0d1836', '#ffffff'];
const SKY = { 5: ['#2c3a66', '#ffffff'], 6: ['#f6c9a3', '#1d2440'], 7: ['#dcebf7', '#14264a'], 16: ['#fbe3b4', '#33270d'], 17: ['#f5b27c', '#2c1708'], 18: ['#6d5487', '#ffffff'], 19: ['#26335f', '#ffffff'] };
const skyOf = (h) => SKY[h] || (h >= 8 && h <= 15 ? ['#cfe6f9', '#10264d'] : NIGHT);

function VariantC({ city }) {
  const { verdict, items, roads, best } = city;
  const now = bkkHour();
  const hours = best?.hours || [];
  const [at, setAt] = useState(null);   // null = now
  const hour = at ?? now;
  const [bg, ink] = skyOf(hour);
  const pick = hours.find((h) => h.h === hour);
  const max = Math.max(...hours.map((h) => h.avg || 0), 1);
  const X = (h) => ((h - 6) / 16) * 1000;
  const Y = (v) => 190 - (v / max) * 160;
  const line = hours.map((h) => `${X(h.h)},${Y(h.avg || 0)}`).join(' ');
  return (
    <div className="vc" style={{ '--sky': bg, '--on': ink }}>
      <header><a href="/prototype.html">BKK StreetSmart</a><nav>{NAV.slice(1).map(([t, h]) => <a key={t} href={h}>{t}</a>)}</nav></header>
      <section className="vc-say">
        {at == null ? (
          <><p>ตอนนี้ {fmtTime(Date.now() / 1000)} น.</p><h1>{verdict.label}</h1><p className="vc-sub">{verdict.headline.replace(/^ระวัง: /, '')}</p></>
        ) : (
          <><p>ถ้าออก {String(at).padStart(2, '0')}:00 น.</p><h1>รถมัก{LEVEL_TH[pick?.level] || 'ไม่มีข้อมูล'}</h1>
            <p className="vc-sub">จากกล้อง กทม. ย้อนหลัง {best?.days_of_data} วัน <button type="button" onClick={() => setAt(null)}>กลับมาตอนนี้</button></p></>
        )}
      </section>
      {hours.length > 0 && (
        <section className="vc-day">
          <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
            <polygon points={`0,200 ${line} 1000,200`} fill="var(--on)" opacity="0.12" />
            <polyline points={line} fill="none" stroke="var(--on)" strokeWidth="2.5" vectorEffect="non-scaling-stroke" />
            {pick && <line x1={X(hour)} x2={X(hour)} y1="0" y2="200" stroke="var(--on)" strokeWidth="1.5" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
          </svg>
          <input type="range" className={pick ? '' : 'idle'} min="6" max="22" step="1" value={Math.min(22, Math.max(6, hour))} onChange={(e) => setAt(Number(e.target.value))} aria-label="เลือกเวลาที่จะออก" />
          <p className="vc-ticks">{[6, 10, 14, 18, 22].map((h) => <span key={h}>{String(h).padStart(2, '0')}:00</span>)}</p>
          <p className="vc-hint">เลื่อนเพื่อดูว่าออกกี่โมงรถน้อย</p>
        </section>
      )}
      <dl className="vc-list">
        {items.map((i) => <a key={i.id} href={i.href}><dt>{i.q}</dt><dd>{i.a}{i.tone !== 'green' && <small>{TONE_TH[i.tone]}</small>}</dd></a>)}
      </dl>
      {roads.length > 0 && <p className="vc-avoid">ถ้าขับรถ เลี่ยง{roads.slice(0, 3).map((r) => r.name.replace(/^ถนน/, '')).join(' ')}</p>}
    </div>
  );
}

const VARIANTS = { a: ['ป้ายทางด่วน', VariantA], b: ['แผนที่นำ', VariantB], c: ['ท้องฟ้าวันนี้', VariantC] };

function Prototype() {
  const city = useCity();
  const [v, setV] = useState(() => { const q = new URLSearchParams(location.search).get('variant'); return VARIANTS[q] ? q : 'a'; });
  const go = (k) => { history.replaceState(null, '', `?variant=${k}`); setV(k); window.scrollTo(0, 0); };
  useEffect(() => {
    document.documentElement.classList.remove('dark');
    const keys = Object.keys(VARIANTS);
    const on = (e) => {
      if (e.target.tagName === 'INPUT') return;
      const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (step) go(keys[(keys.indexOf(v) + step + keys.length) % keys.length]);
    };
    window.addEventListener('keydown', on);
    return () => window.removeEventListener('keydown', on);
  }, [v]);
  const View = VARIANTS[v][1];
  return (
    <>
      <View city={city} />
      <div className="proto-bar" role="group" aria-label="เลือกดีไซน์">
        {Object.entries(VARIANTS).map(([k, [name]]) => <button key={k} type="button" aria-pressed={k === v} onClick={() => go(k)}>{k.toUpperCase()} {name}</button>)}
      </div>
    </>
  );
}

createRoot(document.getElementById('root')).render(<Prototype />);
