import { distanceKm } from './geo.js';

// River and canal stations at overflow (>100%) or high alert (80%+)
function getRiskWaterStations(waterSummary) {
  return [...(waterSummary?.river || []), ...(waterSummary?.canals || [])]
    .filter((s) => (s.level === 'overflow' || s.level === 'high') && s.lat && s.lng)
    .map((s) => ({ name: s.name, district: s.district, storagePct: s.storage_pct, level: s.level, lat: s.lat, lng: s.lng }));
}

// Match camera to nearest high-risk water station or critical flood hotspot
function matchCameraFloodRisk(cam, riskStations) {
  if (!riskStations || !riskStations.length) return null;

  const lat = cam.latitude || cam.lat;
  const lng = cam.longitude || cam.lng;
  const text = `${cam.short_title || ''} ${cam.title || ''} ${cam.district || ''} ${cam.road || ''}`.toLowerCase();

  let closest = null;
  let minDistance = 999;

  for (const st of riskStations) {
    if (!st.lat || !st.lng) continue;
    // A camera without coordinates is 999 km from every station
    const d = !lat || !lng ? 999 : distanceKm(lat, lng, st.lat, st.lng);
    const maxRange = st.level === 'overflow' ? 3.6 : 2.4;

    if (d <= maxRange) {
      // Prioritize overflow station, or closer distance
      if (
        !closest ||
        (st.level === 'overflow' && closest.level !== 'overflow') ||
        (st.level === closest.level && d < minDistance)
      ) {
        closest = st;
        minDistance = d;
      }
    }
  }

  // Keyword-based fallback for critical known Google Flood Hub / telemetry hotspots
  if (!closest) {
    if (text.includes('บางบัว') || text.includes('คลองลาดพร้าว') || text.includes('เกษตร') || text.includes('งามวงศ์วาน')) {
      const bLatPhrao = riskStations.find((s) => s.name.includes('ลาดพร้าว') || s.district?.includes('บางเขน'));
      if (bLatPhrao) {
        closest = bLatPhrao;
        minDistance = 2.0;
      }
    } else if (text.includes('พระประแดง') || text.includes('บางกระเจ้า') || text.includes('ลัดบางยอ')) {
      const bPhraPradaeng = riskStations.find((s) => s.district?.includes('พระประแดง'));
      if (bPhraPradaeng) {
        closest = bPhraPradaeng;
        minDistance = 1.5;
      }
    } else if (text.includes('บางนา-ตราด') || text.includes('บางนาตราด') || text.includes('อุดมสุข')) {
      const bBangna = riskStations.find((s) => s.district?.includes('บางนา'));
      if (bBangna) {
        closest = bBangna;
        minDistance = 1.5;
      }
    } else if (text.includes('มหาสวัสดิ์') || text.includes('บางกรวย') || text.includes('สวนผัก')) {
      const bMaha = riskStations.find((s) => s.name.includes('มหาสวัสดิ์') || s.district?.includes('ตลิ่งชัน'));
      if (bMaha) {
        closest = bMaha;
        minDistance = 2.0;
      }
    }
  }

  if (!closest) return null;

  const isOverflow = closest.level === 'overflow';
  return {
    level: closest.level, // 'overflow' | 'high'
    isOverflow,
    stationName: closest.name,
    storagePct: Math.round(closest.storagePct || 0),
    distanceKm: Math.round(minDistance * 10) / 10,
    badgeText: isOverflow ? '🌊 น้ำล้นตลิ่ง' : '⚠️ น้ำสูง เฝ้าระวัง',
  };
}

// Augment camera list with flood risk data
export function enrichCamerasWithFloodRisk(cameras, waterSummary) {
  if (!cameras || !cameras.length) return [];
  const riskStations = getRiskWaterStations(waterSummary);
  if (!riskStations.length) return cameras;

  return cameras.map((cam) => {
    const floodRisk = matchCameraFloodRisk(cam, riskStations);
    return {
      ...cam,
      floodRisk,
    };
  });
}
