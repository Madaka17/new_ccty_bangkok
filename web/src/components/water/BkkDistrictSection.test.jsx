import { describe, it, expect } from 'vitest';
import { mmText, roadsText } from './BkkDistrictSection.jsx';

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

describe('roadsText', () => {
  it('says no sensor data when the road sensors are not live, not 0 wet roads', () => {
    expect(roadsText(null)).toBe('ยังไม่มีข้อมูลเครื่องวัดบนถนน');
  });
  it('says no sensor finds water when they are live and dry', () => {
    expect(roadsText([])).toBe('ไม่มีเครื่องวัดที่เจอน้ำ');
  });
  it('lists the wet roads', () => {
    expect(roadsText([{ name: 'ซ.1', cm: 12 }])).toBe('ซ.1 12 ซม.');
  });
});
