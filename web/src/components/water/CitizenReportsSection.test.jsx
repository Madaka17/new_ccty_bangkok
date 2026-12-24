import { describe, it, expect } from 'vitest';
import { groupReports } from './CitizenReportsSection.jsx';

const rows = [
  { id: 1, source: 'longdo', ts: 100, title: 'a', text: '', province: 'ปทุมธานี', district: 'อ.ธัญบุรี', state: 'ยังมีน้ำท่วม' },
  { id: 2, source: 'longdo', ts: 200, title: 'b', text: '', province: 'นนทบุรี', district: 'อ.บางบัวทอง', state: 'ยังมีน้ำท่วม' },
];
const none = { query: '', province: '', district: '', state: '', sort: 'latest' };

describe('groupReports', () => {
  it('filters by province alone', () => {
    const groups = groupReports(rows, { ...none, province: 'ปทุมธานี' });
    expect(groups.map((g) => g.name)).toEqual(['ปทุมธานี · อ.ธัญบุรี']);
    expect(groups[0].list.map((r) => r.id)).toEqual([1]);
  });
});
