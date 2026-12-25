import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { StatTile } from './dashboard/primitives.jsx';
import StreamImg from './StreamImg.jsx';
import { aiStreamUrl, fetchAIStats, fetchCameraHealth, setAIConf, setAIFps, setAINightMode } from '../lib/api.js';
import AccuracyPanel from './yolo/AccuracyPanel.jsx';
import { PROVINCE_TONE } from '../lib/store.js';
import { nextFeedState, shouldReopen } from '../lib/liveFeed.js';

const EMPTY = { cars: 0, motorcycles: 0, trucks: 0, total: 0, level: 'free', traffic_level: '', latency_ms: 0, fps: 0, active: false };

// Level comes from the backend, which looks at both how many vehicles are visible and whether they move
const LEVEL_TONE = {
  free: { text: 'ถนนโล่งสบาย', cls: 'bg-sage-100 text-sage-700', hint: 'ไปได้เลย ทางสะดวก' },
  moderate: { text: 'รถพอประมาณ', cls: 'bg-gold-100 text-gold-700', hint: 'เผื่อเวลาอีกนิดนะ' },
  heavy: { text: 'รถค่อนข้างเยอะ', cls: 'bg-apricot-100 text-apricot-700', hint: 'ลองเลี่ยงเส้นนี้ก่อนดีไหม' },
};
const levelTone = (level) => LEVEL_TONE[level] || LEVEL_TONE.free;

export default function YoloPage({ active, cameras, favorites, camid, incidents, onPickCamera, onToast, onAsk }) {
  const [stats, setStats] = useState(EMPTY);
  const [streamSrc, setStreamSrc] = useState('');
  const [feedState, setFeedState] = useState('loading'); // loading | preview | live | offline | full | broken | error
  const feedRef = useRef('loading');
  const setFeed = (state) => {
    feedRef.current = state;
    setFeedState(state);
  };
  const requestedAt = useRef(0);      // when the stream was last asked for
  const pickedRef = useRef(camid);    // the camera on the page: an answer for another one is dropped
  const [health, setHealth] = useState({});
  const [model, setModel] = useState('AI');
  const [showOptions, setShowOptions] = useState(false);
  const [fps, setFps] = useState(10);
  const [conf, setConf] = useState(20);
  const [nightMode, setNightMode] = useState(false);
  const imgRef = useRef(null);
  const cam = cameras.find((c) => c.camid === camid);
  const shownId = camid;
  const shownCam = cam;
  const shownTitle = shownCam?.short_title || '';

  useEffect(() => {
    if (!active || cam || !cameras.length) return;
    let cancelled = false;
    // Opening the page starts no extra stream: the camera the main detector already shows, when it is in the list
    (async () => {
      let mainId = '';
      try {
        mainId = (await fetchAIStats()).camid;
      } catch {
        // no answer: the default camera below
      }
      if (cancelled) return;
      const fallback = cameras.find((c) => c.camid === 'ITICM_BMAMI0188') || cameras[0];
      onPickCamera(cameras.some((c) => c.camid === mainId) ? mainId : fallback.camid);
    })();
    return () => {
      cancelled = true;
    };
  }, [active, cam, cameras, onPickCamera]);

  useEffect(() => {
    if (!active || !cam) return;
    setFeed('loading');
    setStats(EMPTY);
    setStreamSrc(aiStreamUrl(cam.camid));
    requestedAt.current = Date.now();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- cam is a new object on each camera list reload; only camid should restart the stream
  }, [active, cam?.camid]);

  // The server ends a stream after 30 minutes (AI_STREAM_MAX_SECONDS): ask for a new one before the picture freezes
  useEffect(() => {
    if (!active || !camid) return;
    const id = setInterval(() => {
      requestedAt.current = Date.now();
      setStreamSrc(aiStreamUrl(camid));
    }, 25 * 60 * 1000);
    return () => clearInterval(id);
  }, [active, camid]);

  useEffect(() => {
    if (!active || !camid) return;
    pickedRef.current = camid;
    const id = setInterval(async () => {
      try {
        const s = await fetchAIStats(camid);
        if (s.model) setModel(s.model);
        if (typeof s.night_mode === 'boolean') setNightMode(s.night_mode);
        // The answer may come after the pick changed: only this camera's answer is shown
        if (s.camid !== pickedRef.current) return;
        setStats(s);
        const prev = feedRef.current;
        if (shouldReopen(prev, s, Date.now() - requestedAt.current)) {
          requestedAt.current = Date.now();
          setStreamSrc(aiStreamUrl(camid));
          setFeed('loading');
        } else {
          setFeed(nextFeedState(s, prev));
        }
      } catch {
        setFeed('error');
      }
    }, 1000);
    return () => clearInterval(id);
  }, [active, camid]);

  useEffect(() => {
    if (!active) return;
    let gone = false;
    // Can take ~15 s and is only for the labels: the page does not wait for it
    fetchCameraHealth()
      .then((h) => {
        if (!gone) setHealth(h.items || {});
      })
      .catch(() => {});
    return () => {
      gone = true;
    };
  }, [active]);

  useEffect(() => {
    if (!active) {
      setStreamSrc('');
      setShowOptions(false);
    }
  }, [active]);

  const pickMainCamera = () => fetchAIStats().then((s) => s.camid && onPickCamera(s.camid)).catch(() => {});

  const toggleNightMode = async () => {
    const next = !nightMode;
    setNightMode(next);
    try {
      await setAINightMode(next, camid);
      onToast?.(next ? '🌙 ทำภาพให้สว่างขึ้นแล้ว' : '☀️ กลับเป็นภาพปกติ');
    } catch {}
  };

  const applyFps = (v) => {
    setFps(v);
    setAIFps(v, camid).catch(() => {});
  };
  const applyConf = (v) => {
    setConf(v);
    setAIConf(v / 100).catch(() => {});
  };

  const captureView = () => {
    const img = imgRef.current;
    if (feedState !== 'live' || !img || !img.naturalWidth) {   // a preview has no counts to print yet
      onToast('ยังไม่มีภาพให้บันทึก รอสักครู่นะ');
      return;
    }
    const w = img.naturalWidth;
    const h = img.naturalHeight;
    const pad = 40;
    const footer = 150;
    const canvas = document.createElement('canvas');
    canvas.width = w + pad * 2;
    canvas.height = h + pad + footer;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#f8fafc';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(pad, pad, w, h, 12);
    ctx.clip();
    ctx.drawImage(img, pad, pad, w, h);
    ctx.restore();
    const level = levelTone(stats.level);
    const y = pad + h + 44;
    ctx.fillStyle = '#0f172a';
    ctx.font = '600 26px "IBM Plex Sans Thai Looped", sans-serif';
    ctx.fillText('BKK StreetSmart', pad, y);
    ctx.font = '400 18px "IBM Plex Sans Thai Looped", sans-serif';
    ctx.fillStyle = '#475569';
    ctx.fillText(shownTitle, pad, y + 30);
    ctx.fillText(`รถยนต์ ${stats.cars || 0}  ·  มอเตอร์ไซค์ ${stats.motorcycles || 0}  ·  รถบรรทุก ${stats.trucks || 0}  ·  ${level.text}  ·  ${new Date().toLocaleString('th-TH')}`, pad, y + 60);
    const a = document.createElement('a');
    a.href = canvas.toDataURL('image/jpeg', 0.92);
    a.download = `${model.toLowerCase()}-${shownId || 'view'}-${Date.now()}.jpg`;
    a.click();
    onToast('บันทึกภาพวิวของคุณเรียบร้อย');
  };

  const level = levelTone(stats.level);
  const incident = (incidents?.camera || []).find((i) => i.camid === shownId);
  const tone = shownCam ? PROVINCE_TONE[shownCam.province] || 'bg-cream-200 text-ink-600' : '';
  const favList = cameras.filter((c) => favorites.has(c.camid));

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_320px] gap-4">
      <section className="glass rounded-xl p-5 sm:p-6" aria-label="AI นับรถสด">
        <div className="min-w-0">
          <h2 className="text-[17px] font-semibold text-slate-900 leading-6">AI นับรถสด</h2>
          <p className="text-[13px] text-slate-600 mt-0.5">AI นับรถยนต์ มอเตอร์ไซค์ และรถบรรทุก จากภาพสดของกล้องที่เลือก</p>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <label htmlFor="yolo-cam" className="text-sm text-ink-600">กล้อง</label>
          <select id="yolo-cam" value={shownId || ''} onChange={(e) => onPickCamera(e.target.value)} className="flex-1 min-w-[220px] rounded-lg bg-white border border-cream-200 px-4 py-2.5 text-sm text-ink-900 focus:border-lavender-400 outline-none cursor-pointer">
            {cameras.map((c) => (
              <option key={c.camid} value={c.camid}>
                [{c.province}] {c.short_title}
                {health[c.camid] === 'offline' ? ' (ไม่มีสัญญาณ)' : ''}
              </option>
            ))}
          </select>
          {shownCam && <span className={`rounded-lg px-3 py-1 text-xs font-medium ${tone}`}>{shownCam.province}</span>}
        </div>

        <div className="mt-4 relative rounded-lg overflow-hidden bg-cream-100 aspect-video">
          {streamSrc && (
            <StreamImg
              imgRef={imgRef}
              src={streamSrc}
              alt="ภาพสดจากกล้อง พร้อมกรอบรถที่ AI เห็น"
              onError={() => setFeed('broken')}
              style={nightMode ? { filter: 'brightness(1.16) contrast(1.08)' } : undefined}
              className={`w-full h-full object-contain bg-cream-100 transition-all duration-300 ${feedState === 'live' || feedState === 'preview' ? 'opacity-100' : 'opacity-0'}`}
            />
          )}
          {feedState !== 'live' && feedState !== 'preview' && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 text-sm text-ink-600 bg-slate-50">
              {feedState === 'loading' ? (
                <>
                  <span className="w-9 h-9 rounded-full border-4 border-slate-200 border-t-blue-600 animate-spin" />
                  AI กำลังดูถนนให้คุณ...
                </>
              ) : feedState === 'offline' ? (
                <>
                  <p className="font-medium text-ink-900">กล้องนี้ไม่มีสัญญาณตอนนี้</p>
                  <p className="text-xs text-center px-6">ระบบจะลองต่อใหม่เอง หรือเลือกกล้องอื่นก่อน</p>
                </>
              ) : feedState === 'full' ? (
                <>
                  <p className="font-medium text-ink-900">ตอนนี้มีคนเปิดกล้อง AI เต็มแล้ว</p>
                  <p className="text-xs text-center px-6">รอสักครู่ ระบบจะเปิดกล้องนี้ให้เองเมื่อว่าง</p>
                  <button type="button" onClick={pickMainCamera} className="cursor-pointer rounded-lg bg-blue-600 text-white px-4 py-2 text-xs font-medium hover:bg-blue-700">ดูกล้องที่เปิดอยู่</button>
                </>
              ) : (
                <>
                  <p className="font-medium text-ink-900">AI ยังไม่พร้อม</p>
                  <p className="text-xs">ลองใหม่อีกครั้งในอีกสักครู่</p>
                </>
              )}
            </div>
          )}
          {feedState === 'preview' && (
            <span className="absolute bottom-3 left-3 flex items-center gap-2 rounded-lg bg-white/90 px-3 py-1 text-xs font-medium text-ink-900">
              <span className="w-3 h-3 rounded-full border-2 border-slate-200 border-t-blue-600 animate-spin" />
              AI กำลังเริ่มนับรถ...
            </span>
          )}
          {feedState === 'live' && <span className={`absolute bottom-3 left-3 rounded-lg px-3 py-1 text-xs font-medium  ${level.cls}`}>{level.text}</span>}
          {incident && (
            <div role="alert" className="absolute top-3 left-3 right-3 rounded-lg bg-red-600 text-white px-4 py-2.5 flex items-start gap-3">
              <div className="min-w-0">
                <p className="font-semibold text-sm">{incident.kind === 'breakdown' ? 'รถเสียขวางถนน' : 'อุบัติเหตุ'} · AI เห็น</p>
                <p className="text-xs opacity-90 line-clamp-2">{incident.description || `มีรถจอดนิ่งนาน ${incident.stopped_s} วินาที ขณะคันอื่นยังวิ่ง`}</p>
              </div>
            </div>
          )}
        </div>

        <div className="mt-5 flex flex-wrap items-center gap-3">
          <motion.button type="button" whileTap={{ scale: 0.97 }} onClick={captureView} className="cursor-pointer inline-flex items-center gap-2 rounded-lg bg-blue-600 text-white px-5 py-2.5 text-sm font-semibold hover:bg-blue-700 transition-colors duration-200">
            บันทึกวิวของฉัน
          </motion.button>
          <button
            type="button"
            onClick={toggleNightMode}
            className={`cursor-pointer inline-flex items-center gap-2 rounded-lg px-4 py-2.5 text-sm font-medium transition-all duration-200 ${
              nightMode
                ? 'bg-amber-500 hover:bg-amber-600 text-white shadow-md shadow-amber-500/20'
                : 'bg-white text-slate-700 border border-slate-300 hover:bg-slate-50'
            }`}
            title="ทำภาพให้สว่างขึ้น ช่วยให้เห็นรถในที่มืดตอนกลางคืน"
          >
            <span>{nightMode ? '🌙 ภาพสว่างขึ้น: เปิดอยู่' : '🌙 ทำภาพให้สว่างขึ้น (กลางคืน)'}</span>
          </button>
          <button type="button" onClick={() => onAsk(shownTitle)} className="cursor-pointer inline-flex items-center gap-2 rounded-lg bg-white text-slate-800 border border-slate-300 px-4 py-2.5 text-sm hover:bg-slate-50 transition-colors duration-200">
            ถาม AI เรื่องถนนนี้
          </button>
          <div className="relative">
            <button type="button" onClick={() => setShowOptions((v) => !v)} aria-expanded={showOptions} className="cursor-pointer inline-flex items-center gap-2 rounded-lg bg-white border border-slate-300 px-4 py-2.5 text-sm text-slate-700 hover:bg-slate-50 transition-colors duration-200">
              ตัวเลือกเพิ่มเติม
            </button>
            <AnimatePresence>
              {showOptions && (
                <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 6 }} className="absolute left-0 bottom-full mb-2 z-10 glass-strong rounded-xl p-4 w-80">
                  <p className="text-xs text-ink-600 mb-2">AI ดูภาพกี่ภาพต่อวินาที</p>
                  <div className="flex gap-1.5">
                    {[5, 10, 15, 20].map((v) => (
                      <button key={v} type="button" onClick={() => applyFps(v)} aria-pressed={fps === v} className={`cursor-pointer flex-1 rounded-lg py-1.5 text-sm font-medium transition-colors duration-200 ${fps === v ? 'bg-lavender-600 text-white ' : 'bg-lavender-50 text-lavender-700 hover:bg-lavender-100'}`}>
                        {v} ภาพ
                      </button>
                    ))}
                  </div>
                  <label htmlFor="yolo-conf" className="block text-xs text-ink-600 mt-4 mb-1">
                    นับเฉพาะรถที่ AI มั่นใจอย่างน้อย <span className="text-ink-900">{conf}%</span>
                  </label>
                  <input id="yolo-conf" type="range" min="10" max="90" step="5" value={conf} onChange={(e) => applyConf(Number(e.target.value))} className="w-full accent-lavender-600" />
                  
                  <div className="pt-3 mt-3 border-t border-slate-200 flex items-center justify-between">
                    <div>
                      <p className="text-xs font-medium text-slate-800">ทำภาพให้สว่างขึ้นตอนกลางคืน</p>
                      <p className="text-[11px] text-slate-500">ช่วยให้เห็นรถในที่มืดชัดขึ้น</p>
                    </div>
                    <button
                      type="button"
                      onClick={toggleNightMode}
                      className={`cursor-pointer relative inline-flex h-6 w-11 items-center rounded-full transition-colors duration-200 ${nightMode ? 'bg-amber-500' : 'bg-slate-300'}`}
                      aria-pressed={nightMode}
                    >
                      <span className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform duration-200 ${nightMode ? 'translate-x-6' : 'translate-x-1'}`} />
                    </button>
                  </div>

                  <p className="text-[11px] text-ink-400 mt-3">
                    ภาพช้ากว่าจริง {stats.latency_ms || 0} มิลลิวินาที · ดูได้ {stats.fps || 0} ภาพต่อวินาที
                  </p>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      </section>

      <aside className="flex flex-col gap-3">
        <div className="grid grid-cols-3 lg:grid-cols-1 gap-3">
          <StatTile label="รถยนต์" value={stats.cars || 0} />
          <StatTile label="มอเตอร์ไซค์" value={stats.motorcycles || 0} />
          <StatTile label="รถบรรทุก" value={stats.trucks || 0} />
        </div>
        <div className={`rounded-xl px-5 py-4 ${level.cls}`}>
          <p className="text-xs opacity-80">หน้ากล้องตอนนี้</p>
          <p className="text-lg font-semibold">{incident ? (incident.kind === 'breakdown' ? 'มีรถเสียขวางถนน' : 'เกิดอุบัติเหตุ') : feedState === 'live' ? level.text : feedState === 'offline' ? 'กล้องไม่มีสัญญาณ' : feedState === 'full' ? 'กล้อง AI เต็ม' : feedState === 'error' ? 'AI ยังไม่พร้อม' : 'กำลังดูถนนให้อยู่...'}</p>
          {feedState === 'live' && <p className="text-sm mt-0.5">{level.hint}</p>}
        </div>
        {favList.length > 0 && (
          <div className="glass rounded-xl p-4">
            <p className="text-xs text-ink-600 mb-2">กล้องโปรดของคุณ</p>
            <div className="flex flex-col gap-1.5 max-h-56 overflow-y-auto scroll-soft">
              {favList.map((c) => (
                <button key={c.camid} type="button" onClick={() => onPickCamera(c.camid)} aria-pressed={c.camid === shownId} className={`text-left rounded-lg px-3 py-2 text-sm transition-colors duration-200 cursor-pointer ${c.camid === shownId ? 'bg-lavender-100 text-lavender-700' : 'hover:bg-lavender-50 text-ink-900'}`}>
                  <span className="line-clamp-1">{c.short_title}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </aside>

      {/* Count-by-eye vs AI accuracy check: full width under the stream */}
      <div className="lg:col-span-2">
        <AccuracyPanel active={active} stats={stats} camTitle={shownTitle} onToast={onToast} />
      </div>
    </div>
  );
}
