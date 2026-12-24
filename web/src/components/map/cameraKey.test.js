import { describe, expect, test } from 'vitest';
import { cameraMarkerKey } from './cameraKey.js';

const cam = (over = {}) => ({
  camid: 'c1', province: 'กรุงเทพมหานคร', latitude: 13.7, longitude: 100.5,
  floodRisk: null, short_title: 'Old title', imgurl: 'https://a/1.jpg', hls_url: 'https://a/1.m3u8', ...over,
});

describe('cameraMarkerKey', () => {
  test('the same camera keeps its key when only its picture or title changes', () => {
    const before = cameraMarkerKey(cam(), false, false);
    expect(cameraMarkerKey(cam({ short_title: 'New', imgurl: 'https://a/2.jpg', hls_url: 'https://b/x.m3u8' }), false, false)).toBe(before);
    expect(cameraMarkerKey(cam({ floodRisk: null }), false, false)).toBe(before);
  });

  test('a changed id, place, risk level or active state gives a new key', () => {
    const before = cameraMarkerKey(cam(), false, false);
    expect(cameraMarkerKey(cam({ camid: 'c2' }), false, false)).not.toBe(before);
    expect(cameraMarkerKey(cam({ latitude: 13.8 }), false, false)).not.toBe(before);
    expect(cameraMarkerKey(cam({ province: 'นนทบุรี' }), false, false)).not.toBe(before);
    expect(cameraMarkerKey(cam({ floodRisk: { level: 'high' } }), false, false)).not.toBe(before);
    expect(cameraMarkerKey(cam({ floodRisk: { level: 'overflow' } }), false, false)).not.toBe(cameraMarkerKey(cam({ floodRisk: { level: 'high' } }), false, false));
    expect(cameraMarkerKey(cam(), true, false)).not.toBe(before);
    expect(cameraMarkerKey(cam(), false, true)).not.toBe(before);
  });
});
