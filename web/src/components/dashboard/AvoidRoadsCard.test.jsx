import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import AvoidRoadsCard from './AvoidRoadsCard.jsx';

const render = (road) => renderToStaticMarkup(<AvoidRoadsCard summary={{ ready: true, congested: [road] }} />);
const text = (html) => html.replace(/<[^>]+>/g, '');

describe('AvoidRoadsCard', () => {
  it('puts only the jammed km on the plate, not the road length', () => {
    const html = render({ name: 'Rama 4', level: 'ติดขัด', jam_km: 3.2, red_km: 4.9, length_km: 8.5 });
    expect(html).toContain('km-plate');
    expect(text(html)).toContain('3.2 กม.');
    expect(text(html)).toContain('ติดมาก');
    expect(text(html)).not.toContain('8.5');
  });

  it('keeps the data-range fallback, without a plate, when there is no jam length', () => {
    const html = render({ name: 'Rama 4', level: 'ปานกลาง', jam_km: 0, length_km: 8.5 });
    expect(html).not.toContain('km-plate');
    expect(text(html)).toContain('ช่วงที่มีข้อมูล 8.5 กม.');
  });

  it.each([['clear', true], ['partial', true], ['confirmed', false], ['none', false]])('camera %s: one-side note %s', (state, shown) => {
    const html = renderToStaticMarkup(
      <AvoidRoadsCard summary={{ ready: true, congested: [{ name: 'Rama 4', level: 'ติดขัด', jam_km: 2.2, length_km: 5, camera: { state } }] }} />,
    );
    expect(html.includes('อาจติดฝั่งเดียว')).toBe(shown);
  });
});
