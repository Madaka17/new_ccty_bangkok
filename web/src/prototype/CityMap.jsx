// PROTOTYPE: the live traffic map behind variant b, with the numbered roads to avoid.
import { useEffect, useRef } from 'react';
import * as maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { mapStyle } from '../components/map/mapStyle.js';

maplibregl.setWorkerUrl(`${window.location.origin}/assets/maplibre-gl-worker.mjs`);
const KEEP = ['base', 'traffic-forward', 'traffic-reverse'];
const HOME = { center: [100.54, 13.75], zoom: 11.2 };

export default function CityMap({ roads, picked }) {
  const el = useRef(null);
  const map = useRef(null);
  const framed = useRef(false);
  useEffect(() => {
    const s = mapStyle();
    s.layers = s.layers.filter((l) => KEEP.includes(l.id));
    s.sources = { base: s.sources.base, traffic: s.sources.traffic };
    s.layers[0].paint = { 'raster-saturation': -1, 'raster-brightness-min': 0.35, 'raster-contrast': -0.15 };
    map.current = new maplibregl.Map({ container: el.current, style: s, ...HOME, attributionControl: { compact: true } });
    map.current.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    return () => map.current.remove();
  }, []);
  useEffect(() => {
    if (roads.length && !framed.current) {   // once: show every numbered road
      framed.current = true;
      const box = new maplibregl.LngLatBounds();
      roads.forEach((r) => box.extend([r.hotspots?.[0]?.lon ?? r.lng, r.hotspots?.[0]?.lat ?? r.lat]));
      map.current.fitBounds(box, { padding: 72, maxZoom: 12, animate: false });
    }
    const marks = roads.map((r, n) => {
      const dot = document.createElement('span');
      dot.className = 'vb-mark';
      dot.textContent = n + 1;
      const h = r.hotspots?.[0];
      return new maplibregl.Marker({ element: dot }).setLngLat([h?.lon ?? r.lng, h?.lat ?? r.lat]).addTo(map.current);
    });
    return () => marks.forEach((m) => m.remove());
  }, [roads]);
  useEffect(() => {
    const r = roads.find((x) => x.name === picked);
    const h = r?.hotspots?.[0];
    if (r) map.current.flyTo({ center: [h?.lon ?? r.lng, h?.lat ?? r.lat], zoom: 14.5 });
  }, [picked]);   // eslint-disable-line react-hooks/exhaustive-deps
  return <div ref={el} style={{ position: 'absolute', inset: 0 }} />;
}
