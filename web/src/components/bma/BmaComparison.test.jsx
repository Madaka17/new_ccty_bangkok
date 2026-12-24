import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import BmaComparison from './BmaComparison.jsx';

const data = {
  title: 'เทียบ', curr_label: 'วันนี้', prev_label: 'เมื่อวาน ถึงเวลาเดียวกัน', current_key: '2026-12-24',
  metrics: { current_total: null, previous_total: 1200, diff: null, diff_pct: null, current_cars: 0, current_motos: 0,
             current_trucks: 0, prev_cars: null, prev_motos: null, prev_trucks: null },
  chart_data: [], road_comparisons: [{ road: 'Road A', current_volume: null, previous_volume: 50, diff: null, diff_pct: null,
                                       cars: 0, motorcycles: 0, trucks: 0, avg_per_scan: 0 }],
};

describe('BmaComparison with no current cycle', () => {
  const html = renderToStaticMarkup(<BmaComparison data={data} period="day" onPeriod={() => {}} cycle={null} loading={false} />);

  it('shows the big figure as no data yet, not as a count', () => {
    expect(html).toContain('>ยังไม่มีข้อมูล<');
    expect(html).not.toMatch(/>[–0]\s*คัน</);
  });
});
