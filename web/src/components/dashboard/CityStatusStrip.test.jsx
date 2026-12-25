import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import CityStatusStrip from './CityStatusStrip.jsx';

const render = (props = {}) =>
  renderToStaticMarkup(<CityStatusStrip isActive={false} onNavigate={() => {}} onIncidents={() => {}} {...props} />);
const now = Math.floor(Date.now() / 1000);
const incidents = (n) => ({ camera: [], longdo: Array.from({ length: n }, (_, i) => ({ title: `ชน ${i}`, kind: 'accident' })), longdo_updated: now });

describe('CityStatusStrip answer', () => {
  it('is the only h1, on the sign, and shows at once without a reveal', () => {
    const html = render();
    expect(html.match(/<h1[\s>]/g)).toHaveLength(1);
    expect(html).toMatch(/<section aria-labelledby="city-verdict" class="road-sign tone-/);
    expect(html).not.toContain('class="rv');
  });

  it('is grey while the data is not in, never an all-clear', () => {
    const html = render();
    expect(html).toContain('road-sign tone-neutral');
    expect(html).not.toContain('tone-green');
  });

  it('turns red when the traffic is jammed', () => {
    expect(render({ bkkFlow: 20, trafficAt: now })).toContain('road-sign tone-red');
  });
});

describe('CityStatusStrip checks', () => {
  it('keeps every check in the list, with no warning sign, while nothing is known', () => {
    const html = render();
    expect(html).not.toContain('warn-sign');
    expect(html.match(/<li /g)).toHaveLength(6);
  });

  it('moves a check that needs care from the list to a warning sign and names its state in words', () => {
    const html = render({ bkkFlow: 90, trafficAt: now, incidents: incidents(2) });
    expect(html.match(/class="warn-sign"/g)).toHaveLength(1);
    expect(html).toContain('<span class="sr-only">ระวัง: </span>');
    expect(html).toContain('อุบัติเหตุ 2');
    expect(html.match(/<li /g)).toHaveLength(6);
  });

  it('calls a serious one ระวังมาก', () => {
    const html = render({ bkkFlow: 90, trafficAt: now, incidents: incidents(9) });
    expect(html).toContain('<li class="tone-red">');
    expect(html).toContain('<span class="sr-only">ระวังมาก: </span>');
  });

  it('says when a check is old', () => {
    expect(render({ bkkFlow: 90, trafficAt: now - 7200 })).toContain('ข้อมูลเก่า');
  });
});
