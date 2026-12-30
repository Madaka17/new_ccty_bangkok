import { describe, it, expect, vi, afterEach } from 'vitest';
import { fetchAIStats, fetchJson, resetAIPassed, sendChat, setAIFps, setAINightMode, trimChat } from './api.js';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('fetchJson', () => {
  it('returns the parsed JSON of a 2xx answer', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ items: [1, 2] }) }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(fetchJson('/api/x', 'x')).resolves.toEqual({ items: [1, 2] });
    expect(fetchMock).toHaveBeenCalledWith('/api/x', undefined);
  });

  it('throws Error(tag) on a non-2xx answer', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 503, json: async () => ({}) })));
    await expect(fetchJson('/api/x', 'my_tag')).rejects.toThrow(new Error('my_tag'));
    await expect(fetchJson('/api/x', 'my_tag')).rejects.toThrow('my_tag');
  });

  it('passes init through to fetch', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }));
    vi.stubGlobal('fetch', fetchMock);
    const init = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"a":1}' };
    await fetchJson('/api/y', 'y', init);
    expect(fetchMock).toHaveBeenCalledWith('/api/y', init);
  });
});

describe('AI camera calls take the camera they act on', () => {
  const ok = () => ({ ok: true, status: 200, json: async () => ({}) });

  it('fetchAIStats without a camera asks for the main detector', async () => {
    const fetchMock = vi.fn(async () => ok());
    vi.stubGlobal('fetch', fetchMock);
    await fetchAIStats();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/ai/stats');
  });

  it('fetchAIStats with a camera asks for that camera', async () => {
    const fetchMock = vi.fn(async () => ok());
    vi.stubGlobal('fetch', fetchMock);
    await fetchAIStats('c 1');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/ai/stats?camid=c%201');
  });

  it('setAIFps, setAINightMode and resetAIPassed add the camera only when given', async () => {
    const fetchMock = vi.fn(async () => ok());
    vi.stubGlobal('fetch', fetchMock);
    await setAIFps(5);
    await setAIFps(5, 'c1');
    await setAINightMode(true, 'c1');
    await resetAIPassed('c1');
    await resetAIPassed();
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      '/api/ai/set_fps?fps=5',
      '/api/ai/set_fps?fps=5&camid=c1',
      '/api/ai/set_night_mode?enabled=true&camid=c1',
      '/api/ai/reset_passed?camid=c1',
      '/api/ai/reset_passed',
    ]);
  });
});

describe('trimChat', () => {
  const long = 'ฝนตกหนักมากในกรุงเทพฯ'.repeat(120);   // about 2,500 characters, 7,500 bytes
  const messages = Array.from({ length: 20 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `${i} ${long}` }));

  it('keeps the last 6 messages, cuts the older ones to 800 characters and sends the newest whole', () => {
    const out = trimChat(messages);
    expect(out).toHaveLength(6);
    expect(out.slice(0, 5).map((m) => m.content.length)).toEqual([800, 800, 800, 800, 800]);
    expect(out[5]).toEqual(messages[19]);
  });

  it('keeps a long conversation under the server body limit of 24000 bytes', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ reply: 'ok' }) }));
    vi.stubGlobal('fetch', fetchMock);
    await sendChat(messages);
    const body = fetchMock.mock.calls[0][1].body;
    expect(new TextEncoder().encode(body).length).toBeLessThan(24000);
    expect(JSON.parse(body).messages[5]).toEqual(messages[19]);
  });
});
