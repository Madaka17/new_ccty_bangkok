import { describe, expect, test } from 'vitest';
import { incidentCheck, waterCheck, waterReportCount, INCIDENTS_RED } from './cityChecks.js';
import { cityVerdict } from './cityVerdict.js';

const gauge = (province, level) => ({ province, level });
const zone = (name, watch, storm_at = null) => ({ name, watch, storm_at });
const noFlood = { counts: { flood: 0, slight: 0 } };

describe('waterCheck', () => {
  test('river overflow outside Bangkok makes the row yellow (watch), named as around Bangkok', () => {
    const w = { river: [gauge('นครปฐม', 'overflow'), gauge('สมุทรปราการ', 'overflow'), gauge('กรุงเทพมหานคร', 'high')], weather: [] };
    const c = waterCheck(w, noFlood);
    expect(c).toMatchObject({ tone: 'yellow', status: 'รอบ กทม. น้ำล้นตลิ่ง 2 จุด' });
  });

  test('Bangkok overflow still wins over the provinces around', () => {
    const w = { river: [gauge('นครปฐม', 'overflow'), gauge('กรุงเทพมหานคร', 'overflow')], weather: [] };
    expect(waterCheck(w, noFlood)).toMatchObject({ tone: 'yellow', status: 'น้ำล้นตลิ่ง 1 จุด' });
  });

  test('Bangkok overflow counts', () => {
    const c = waterCheck({ river: [gauge('กรุงเทพมหานคร', 'overflow')], weather: [] }, noFlood);
    expect(c).toMatchObject({ tone: 'yellow', status: 'น้ำล้นตลิ่ง 1 จุด' });
  });

  test('an orange rain watch is a watch, with the storm time', () => {
    const w = { river: [], weather: [zone('กทม. เหนือ', 'yellow'), zone('กทม. ชั้นใน', 'orange', 'พรุ่งนี้ 14:00')] };
    expect(waterCheck(w, noFlood)).toMatchObject({ tone: 'yellow', status: 'ฝนฟ้าคะนอง พรุ่งนี้ 14:00' });
  });

  test("Bangkok's own rain zones decide over the provinces around", () => {
    const w = { river: [], weather: [{ id: 'samut_prakan', name: 'สมุทรปราการ', watch: 'orange', storm_at: 'พรุ่งนี้ 13:00' },
      { id: 'bkk_inner', name: 'กทม. ชั้นใน', watch: 'orange', storm_at: 'พรุ่งนี้ 14:00' }] };
    expect(waterCheck(w, noFlood).status).toBe('ฝนฟ้าคะนอง พรุ่งนี้ 14:00');
  });

  test('flooded roads come first and are red', () => {
    const c = waterCheck({ river: [], weather: [zone('a', 'orange', 'x')] }, { counts: { flood: 2, slight: 1 } });
    expect(c).toMatchObject({ tone: 'red', status: 'ถนนน้ำท่วม 3 จุด', flooding: 3 });
  });

  test('heavy rain counts only at Bangkok stations', () => {
    const w = { river: [], weather: [], ntw: { rain: [{ province: 'นครปฐม', level: 'heavy' }, { province: 'กรุงเทพมหานคร', level: 'extreme' }] } };
    expect(waterCheck(w, noFlood)).toMatchObject({ tone: 'yellow', status: 'ฝนหนัก 1 จุด' });
  });

  test('a stale Bangkok river reading does not make the row red or yellow', () => {
    const w = { river: [gauge('กรุงเทพมหานคร', 'stale')], weather: [] };
    expect(waterCheck(w, noFlood)).toMatchObject({ tone: 'green', status: 'ปกติ', bkkOverflow: 0 });
  });

  test('no water data: dry sensors do not make the row green', () => {
    expect(waterCheck(null, { total: 5, counts: { flood: 0, slight: 0, normal: 5 } }))
      .toMatchObject({ tone: 'neutral', known: false });
  });

  test('no water data: a positive flooding count still shows as red', () => {
    expect(waterCheck(null, { total: 5, counts: { flood: 2, slight: 0 } }))
      .toMatchObject({ tone: 'red', status: 'ถนนน้ำท่วม 2 จุด', flooding: 2, known: true });
  });

  test('nothing loaded yet', () => {
    expect(waterCheck(null, null)).toMatchObject({ tone: 'neutral', known: false });
  });

  test('no live BMA sensor: ThaiWater road counts stand in', () => {
    const w = { river: [], weather: [], flood_roads: { flooding: 2, slight: 1, normal: 0 } };
    expect(waterCheck(w, { total: 0, counts: { flood: 0, slight: 0 } })).toMatchObject({ tone: 'red', status: 'ถนนน้ำท่วม 3 จุด', flooding: 3 });
  });

  test('neither road source has data: neutral, not "normal"', () => {
    const c = waterCheck({ river: [], weather: [], flood_roads: null }, { total: 0, counts: { flood: 0, slight: 0 } });
    expect(c).toMatchObject({ tone: 'neutral', status: 'ยังไม่มีข้อมูลถนนน้ำท่วม', flooding: null, known: false });
    const fine = ['traffic', 'incident', 'report', 'rain', 'air'].map((id) => ({ id, q: id, say: id, tone: 'green', known: true }));
    const v = cityVerdict({ items: [...fine, { id: 'water', q: 'ฝนและน้ำ', say: c.status, ...c }], trafficTone: 'green', flooding: c.flooding });
    expect(v).toMatchObject({ tone: 'neutral', label: 'ข้อมูลยังไม่ครบ' });
  });

  test('river overflow still shows when no road data exists', () => {
    const w = { river: [gauge('กรุงเทพมหานคร', 'overflow')], weather: [], flood_roads: null };
    expect(waterCheck(w, { total: 0, counts: { flood: 0, slight: 0 } })).toMatchObject({ tone: 'yellow', status: 'น้ำล้นตลิ่ง 1 จุด' });
  });
});

describe('incidentCheck', () => {
  const ev = (kind, title) => ({ kind, title });
  test('incidents outside Bangkok are not counted and are named as รอบ กทม.', () => {
    const c = incidentCheck({ longdo: [
      { kind: 'accident', title: 'อุบัติเหตุ ก', in_bkk: true },
      { kind: 'accident', title: 'อุบัติเหตุ ข', in_bkk: false },
      { kind: 'breakdown', title: 'รถเสีย ค' },
    ] });
    expect(c).toMatchObject({ total: 2, accidents: 1, breakdowns: 1, outside: 1, status: 'อุบัติเหตุ 1 · รถเสีย 1 · รอบ กทม. 1' });
  });

  test('only outside Bangkok: no Bangkok incident, the outside count still shows', () => {
    const c = incidentCheck({ longdo: [{ kind: 'accident', title: 'อุบัติเหตุ ก', in_bkk: false }] });
    expect(c).toMatchObject({ tone: 'green', total: 0, outside: 1, status: 'ไม่มีเหตุ · รอบ กทม. 1' });
  });

  test('accidents and breakdowns are counted apart', () => {
    const c = incidentCheck({ camera: [], longdo: [ev('accident', 'อุบัติเหตุ ก'), ev('accident', 'อุบัติเหตุ ข'), ev('breakdown', 'รถเสีย ค')] });
    expect(c).toMatchObject({ tone: 'yellow', status: 'อุบัติเหตุ 2 · รถเสีย 1', total: 3 });
  });

  test('a "คืบหน้า" item about a listed incident is not counted twice', () => {
    const c = incidentCheck({ longdo: [ev('breakdown', 'รถเสีย ถนนบรมราชชนนี'), ev('breakdown', 'คืบหน้ารถเสีย ถนนบรมราชชนนี')] });
    expect(c.total).toBe(1);
  });

  test(`red only from ${INCIDENTS_RED} incidents`, () => {
    const many = (n) => ({ longdo: Array.from({ length: n }, (_, i) => ev('accident', `อุบัติเหตุ ${i}`)) });
    expect(incidentCheck(many(INCIDENTS_RED - 1)).tone).toBe('yellow');
    expect(incidentCheck(many(INCIDENTS_RED)).tone).toBe('red');
    expect(incidentCheck({ longdo: [] })).toMatchObject({ tone: 'green', status: 'ไม่มีเหตุ' });
  });
});

describe('waterReportCount', () => {
  test('uses the server count of reports that say the water is there now', () => {
    expect(waterReportCount({ updated_at: 1, water_now: 15, items: new Array(45) })).toBe(15);
  });
  test('an older server: every report without a kind counts', () => {
    expect(waterReportCount({ updated_at: 1, items: [{}, { kind: 'aid' }, { kind: 'water' }] })).toBe(2);
  });
  test('no answer from Traffy yet: no count, never a wrong "none"', () => {
    expect(waterReportCount({})).toBe(null);
  });
});
