import { describe, it, expect, beforeEach } from 'vitest';
import { readList } from './store.js';

describe('readList', () => {
  beforeEach(() => {
    const mem = new Map();
    globalThis.localStorage = {
      getItem: (k) => (mem.has(k) ? mem.get(k) : null),
      setItem: (k, v) => mem.set(k, String(v)),
    };
  });

  it('returns the stored array', () => {
    localStorage.setItem('k', '["a","b"]');
    expect(readList('k')).toEqual(['a', 'b']);
  });

  it('returns [] when nothing is stored', () => {
    expect(readList('k')).toEqual([]);
  });

  it('returns [] when the stored value is not an array', () => {
    for (const v of ['null', '{"a":1}', '"text"', '5']) {
      localStorage.setItem('k', v);
      expect(readList('k')).toEqual([]);
    }
  });

  it('returns [] when the stored value is not JSON', () => {
    localStorage.setItem('k', '{bad');
    expect(readList('k')).toEqual([]);
  });
});
