import { describe, expect, test } from 'vitest';
import { popupHtml } from './cameraPin.js';

const cam = (over = {}) => ({
  camid: 'c1', title: 'Cam A', short_title: 'Cam A', organization: 'Org', imgurl: 'https://a/1.jpg', floodRisk: null, ...over,
});

describe('popupHtml', () => {
  test('shows the newest flood risk numbers of the camera it is given', () => {
    const risk = (storagePct, distanceKm) => ({ badgeText: 'น้ำท่วม', isOverflow: true, storagePct, stationName: 'สถานี', distanceKm });
    const before = popupHtml(cam({ floodRisk: risk(90, 1.2) }), false);
    const after = popupHtml(cam({ floodRisk: risk(104, 0.8) }), false);
    expect(before).toContain('น้ำเต็ม 90%');
    expect(after).toContain('น้ำเต็ม 104%');
    expect(after).toContain('ห่าง 0.8 กม.');
    expect(after).not.toContain('น้ำเต็ม 90%');
  });

  test('the open and close buttons follow whether the camera is open in the viewer', () => {
    expect(popupHtml(cam(), true)).toContain('ปิดกล้องนี้');
    expect(popupHtml(cam(), false)).toContain('เปิดดูกล้องนี้');
  });

  test('camera text is escaped', () => {
    expect(popupHtml(cam({ short_title: '<b>x</b>' }), false)).not.toContain('<b>x</b>');
  });
});
