import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import BmaComparison from './BmaComparison.jsx';

const data = {
  title: 'เทียบ', curr_label: 'วันนี้', prev_label: 'เมื่อวาน ถึงเวลาเดียวกัน', current_key: '2026-12-24',
  metrics: { current_total: null, previous_total: 1200, diff: null, diff_pct: null, current_cars: null, current_motos: null,
             current_trucks: null, prev_cars: null, prev_motos: null, prev_trucks: null },
  chart_data: [], road_comparisons: [{ road: 'Road A', current_volume: null, previous_volume: 50, diff: null, diff_pct: null,
                                       cars: null, motorcycles: null, trucks: null, avg_per_scan: null }],
};

describe('BmaComparison with no current cycle', () => {
  const html = renderToStaticMarkup(<BmaComparison data={data} period="day" onPeriod={() => {}} cycle={null} loading={false} />);

  it('shows the big figure as no data yet, not as a count', () => {
    expect(html).toContain('>ยังไม่มีข้อมูล<');
    expect(html).not.toMatch(/>[–0]\s*คัน</);
  });

  it('shows dashes, not NaN, for vehicle types with no current data', () => {
    expect(html).not.toContain('NaN');
    expect(html).toContain('>–<');
  });
});
