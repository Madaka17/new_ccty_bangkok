import { describe, expect, test } from 'vitest';
import { findRoads, riskCount } from './roadAir.js';

const road = (over) => ({ id: 1, name: 'ถนนสุขุมวิท', section: 'ช่วงอโศก', district: 'วัฒนา', now: 30, chance: 60, ...over });

describe('findRoads', () => {
  test('sorts by now from high to low and puts null last, without changing the input', () => {
    const roads = [road({ id: 1, now: 20 }), road({ id: 2, now: null }), road({ id: 3, now: 45 })];
    const before = roads.map((r) => r.id);
    expect(findRoads(roads, '').map((r) => r.id)).toEqual([3, 1, 2]);
    expect(roads.map((r) => r.id)).toEqual(before);
  });

  test('matches name, section or district, ignoring outer spaces and letter case', () => {
    const roads = [
      road({ id: 1, name: 'Rama IV Road', section: 'ช่วงสาทร', district: 'ปทุมวัน' }),
      road({ id: 2, name: 'ถนนพระราม 4', section: 'ช่วงสีลม', district: 'บางรัก' }),
    ];
    expect(findRoads(roads, '  rama iv ').map((r) => r.id)).toEqual([1]);
    expect(findRoads(roads, 'สาทร').map((r) => r.id)).toEqual([1]);
    expect(findRoads(roads, 'บางรัก').map((r) => r.id)).toEqual([2]);
    expect(findRoads(roads, 'ไม่มี')).toEqual([]);
  });
});

describe('riskCount', () => {
  test('counts roads whose chance is 50 or more, and null does not count', () => {
    const roads = [road({ chance: 50 }), road({ chance: 49 }), road({ chance: null }), road({ chance: 90 })];
    expect(riskCount(roads)).toBe(2);
    expect(riskCount([])).toBe(0);
  });
});
