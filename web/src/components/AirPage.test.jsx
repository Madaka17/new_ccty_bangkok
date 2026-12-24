import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import AirPage, { NowCard, ProvinceCard } from './AirPage.jsx';

// Local 14:05 on 26 Nov 2026 as a unix time, so the page's HH:MM is 14:05 in any zone the tests run in
const T_1H = new Date(2026, 10, 26, 14, 5).getTime() / 1000;
const AVG = { pm25: 20, level: 'good', label: 'ดี', color: '#4CC74A' };

describe('AirPage now card with the latest hour', () => {
  const html = renderToStaticMarkup(<NowCard avg={AVG} hourly={{ pm25: 33.3, points: 4, ts: T_1H }} />);

  it('titles the card as now and shows the latest hour with its time and station count', () => {
    expect(html).toContain('ตอนนี้ใน กทม.');
    expect(html).toContain('ชั่วโมงล่าสุด (14:05 น.)');
    expect(html).toContain('33.3');
    expect(html).toContain('จาก 4 จุดวัด');
  });

  it('shows the 24 h mean with its level pill beside the hour', () => {
    expect(html).toContain('เฉลี่ย 24 ชม.');
    expect(html).toContain('>ดี<');
    expect(html).toContain('>20<');
  });
});

describe('AirPage now card without the latest hour', () => {
  for (const hourly of [null, undefined]) {
    it(`shows only the 24 h figure when hourly is ${hourly}`, () => {
      const html = renderToStaticMarkup(<NowCard avg={AVG} hourly={hourly} />);
      expect(html).toContain('ฝุ่นใน กทม.');
      expect(html).not.toContain('ตอนนี้ใน กทม.');
      expect(html).not.toContain('ชั่วโมงล่าสุด');
      expect(html).toContain('เฉลี่ย 24 ชม.');
      expect(html).toContain('>20<');
    });
  }
});

describe('AirPage district ranking', () => {
  it('says the district figures are 24 h means', () => {
    const html = renderToStaticMarkup(<AirPage isActive={false} onNavigate={() => {}} />);
    expect(html).toContain('เขตที่ฝุ่นมากที่สุด');
    expect(html).toContain('ค่าเฉลี่ย 24 ชม.');
  });
});

describe('AirPage now card layout', () => {
  const html = renderToStaticMarkup(<NowCard avg={AVG} hourly={{ pm25: 33.3, points: 4, ts: T_1H }} />);

  it('shows the latest hour and the 24 h mean as numbers of the same size on one line each', () => {
    expect(html).toMatch(/class="text-2xl[^"]*"[^>]*>33\.3</);
    expect(html).toMatch(/class="text-2xl[^"]*"[^>]*>20</);
  });

  it('keeps each label on one line', () => {
    expect(html).toMatch(/whitespace-nowrap">ชั่วโมงล่าสุด/);
    expect(html).toMatch(/whitespace-nowrap">เฉลี่ย 24 ชม\./);
  });
});

describe('AirPage province card', () => {
  const PROVINCES = Array.from({ length: 12 }, (_, i) => ({
    province: `จังหวัด${i}`, region: 'ภาคกลาง', pm25: 50 - i, points: 2,
    level: 'unhealthy', label: 'เริ่มมีผลต่อสุขภาพ', color: '#FF8C00',
  }));

  it('is hidden when the nationwide request has not arrived or failed', () => {
    expect(renderToStaticMarkup(<ProvinceCard national={null} />)).toBe('');
    expect(renderToStaticMarkup(<ProvinceCard national={undefined} />)).toBe('');
  });

  it('lists the top 10 provinces with a show-all button and the station count in each title', () => {
    const html = renderToStaticMarkup(<ProvinceCard national={{ provinces: PROVINCES }} />);
    expect(html).toContain('จังหวัดที่ฝุ่นมากที่สุด');
    expect(html).toContain('ค่าเฉลี่ย 24 ชม. ทั่วประเทศ');
    expect(html).toContain('>จังหวัด9<');
    expect(html).not.toContain('>จังหวัด10<');
    expect(html).toContain('ดูทุกจังหวัด');
    expect(html).toContain('title="จังหวัด0 · 2 จุดวัด"');
    expect(html).toContain('หลายจังหวัดมีจุดวัดเดียว ค่าอาจไม่แทนทั้งจังหวัด');
  });
});
