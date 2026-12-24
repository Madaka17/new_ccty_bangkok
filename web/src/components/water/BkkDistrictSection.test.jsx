import { describe, it, expect } from 'vitest';
import { mmText } from './BkkDistrictSection.jsx';

describe('mmText', () => {
  it('shows no figure, not 0, when the forecast is missing', () => {
    expect(mmText(null)).toBe('ยังไม่มีข้อมูล');
    expect(mmText(undefined)).toBe('ยังไม่มีข้อมูล');
  });
  it('shows a real forecast, zero included', () => {
    expect(mmText(0)).toBe('0 มม.');
    expect(mmText(12.4)).toBe('12 มม.');
  });
});
