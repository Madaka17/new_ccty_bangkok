import { describe, expect, it } from 'vitest';
import { enrichCamerasWithFloodRisk } from './floodRisk.js';

const station = (over) => ({ name: 'สถานี', district: 'บางเขน', level: 'high', storage_pct: 85.4, lat: 13.75, lng: 100.5, ...over });
const riskOf = (cam, water) => enrichCamerasWithFloodRisk([{ camid: 'c1', title: 'x', ...cam }], water)[0].floodRisk;
const near = { latitude: 13.751, longitude: 100.501 };

describe('enrichCamerasWithFloodRisk', () => {
  it('prefers an overflowing canal over a closer high river', () => {
    const water = { river: [station()], canals: [station({ name: 'คลอง', level: 'overflow', storage_pct: 104.6, lat: 13.76 })] };
    expect(riskOf(near, water)).toMatchObject({ level: 'overflow', isOverflow: true, stationName: 'คลอง', storagePct: 105, distanceKm: 1 });
  });

  it('gives no risk for a far camera, or one without coordinates', () => {
    expect(riskOf({ latitude: 14.5, longitude: 100.5 }, { river: [station()] })).toBeNull();
    expect(riskOf({}, { river: [station()] })).toBeNull();
  });

  it('leaves the cameras alone without water data or stations at risk', () => {
    const cams = [{ camid: 'c1', ...near }];
    expect(enrichCamerasWithFloodRisk(cams, null)).toBe(cams);
    expect(enrichCamerasWithFloodRisk(cams, { river: [station({ level: 'normal' })], canals: [station({ lat: null })] })).toBe(cams);
  });
});
