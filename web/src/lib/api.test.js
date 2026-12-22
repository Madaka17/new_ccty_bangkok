import { describe, it, expect, vi, afterEach } from 'vitest';
import { fetchJson, switchAICamera } from './api.js';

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

describe('switchAICamera', () => {
  const cam = { camid: 'c1', hls_url: 'https://cams.example/c1.m3u8', short_title: 'T', province: 'P' };

  it('returns true when the camera was switched', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200 })));
    await expect(switchAICamera(cam)).resolves.toBe(true);
  });

  it('returns false on 403 (only the operator may switch)', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 403 })));
    await expect(switchAICamera(cam)).resolves.toBe(false);
  });

  it('throws on any other error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404 })));
    await expect(switchAICamera(cam)).rejects.toThrow(new Error('switch_camera'));
  });
});
