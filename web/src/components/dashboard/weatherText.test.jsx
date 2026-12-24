import { describe, it, expect } from 'vitest';
import { weatherText } from './CityStatusStrip.jsx';

describe('weatherText', () => {
  it('says no data after a failed request, not the last reading', () => {
    expect(weatherText(null, true)).toBe('ยังไม่มีข้อมูล');
  });
  it('says loading before the first answer', () => {
    expect(weatherText(null, false)).toBe('กำลังโหลด');
  });
  it('shows the reading when there is one', () => {
    expect(weatherText({ temp: 31.4, text: 'ฝนเล็กน้อย' }, false)).toBe('31°C ฝนเล็กน้อย');
  });
});
