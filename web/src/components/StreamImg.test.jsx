import { describe, it, expect, vi } from 'vitest';
import { playStream } from './StreamImg.jsx';

describe('playStream', () => {
  it('loads the stream and drops src when it stops, so the browser ends the request', () => {
    const el = { src: '', removeAttribute: vi.fn() };
    const stop = playStream(el, '/api/bma/stream/1');
    expect(el.src).toBe('/api/bma/stream/1');
    expect(el.removeAttribute).not.toHaveBeenCalled();
    stop();
    expect(el.removeAttribute).toHaveBeenCalledWith('src');
  });
});
