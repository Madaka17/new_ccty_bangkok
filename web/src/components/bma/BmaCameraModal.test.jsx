import { describe, it, expect, vi, afterEach } from 'vitest';
import { scheduleStreamFallback, STREAM_FALLBACK_MS } from './BmaCameraModal.jsx';

describe('BmaCameraModal stream fallback', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('switches to the snapshot at 29 minutes, a minute before the server ends the stream', () => {
    vi.useFakeTimers();
    expect(STREAM_FALLBACK_MS).toBe(29 * 60 * 1000);
    const onFallback = vi.fn();
    scheduleStreamFallback(onFallback);
    vi.advanceTimersByTime(STREAM_FALLBACK_MS - 1);
    expect(onFallback).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(onFallback).toHaveBeenCalledTimes(1);
  });

  it('a timer cleared on close never fires', () => {
    vi.useFakeTimers();
    const onFallback = vi.fn();
    const cancel = scheduleStreamFallback(onFallback);
    cancel();
    vi.advanceTimersByTime(STREAM_FALLBACK_MS * 2);
    expect(onFallback).not.toHaveBeenCalled();
  });
});
