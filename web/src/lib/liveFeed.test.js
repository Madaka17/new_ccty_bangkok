import { describe, it, expect } from 'vitest';
import { nextFeedState, shouldReopen } from './liveFeed.js';

describe('nextFeedState', () => {
  it('is live when the picture is playing', () => {
    expect(nextFeedState({ active: true }, 'loading')).toBe('live');
  });

  it('is offline when the stream cannot be opened', () => {
    expect(nextFeedState({ stream_error: 'offline' }, 'loading')).toBe('offline');
  });

  it('is preview when only the first raw picture is on screen', () => {
    expect(nextFeedState({ preview: true }, 'loading')).toBe('preview');
  });

  it('stays error once it was error and nothing else is known', () => {
    expect(nextFeedState({}, 'error')).toBe('error');
  });

  it('is loading otherwise', () => {
    expect(nextFeedState({}, 'loading')).toBe('loading');
    expect(nextFeedState({}, 'live')).toBe('loading');
  });

  it('gives active priority over preview', () => {
    expect(nextFeedState({ active: true, preview: true }, 'preview')).toBe('live');
  });

  it('is error when the AI is switched off', () => {
    expect(nextFeedState({ stream_error: 'yolo_off' }, 'loading')).toBe('error');
  });

  it('gives active priority over yolo_off', () => {
    expect(nextFeedState({ active: true, stream_error: 'yolo_off' }, 'loading')).toBe('live');
  });

  it('gives stream_error priority over preview', () => {
    expect(nextFeedState({ stream_error: 'offline', preview: true }, 'preview')).toBe('offline');
  });

  it('is loading while no stream of the camera runs yet (the request is on its way)', () => {
    expect(nextFeedState({ open: false, active: false, preview: false, stream_error: '' }, 'live')).toBe('loading');
  });

  it('stays error while no stream runs and it was error', () => {
    expect(nextFeedState({ open: false }, 'error')).toBe('error');
  });
});

describe('shouldReopen', () => {
  const closed = { open: false };

  it('asks for the stream again when one that was showing is gone', () => {
    expect(shouldReopen('live', closed, 0)).toBe(true);
    expect(shouldReopen('preview', closed, 0)).toBe(true);
    expect(shouldReopen('offline', closed, 0)).toBe(true);
  });

  it('gives a request on its way 5 s, then asks again', () => {
    expect(shouldReopen('loading', closed, 4999)).toBe(false);
    expect(shouldReopen('loading', closed, 5000)).toBe(true);
  });

  it('waits while the GPU is full and asks as soon as there is room', () => {
    const full = { open: false, full: true };
    expect(nextFeedState(full, 'loading')).toBe('full');
    expect(nextFeedState(full, 'broken')).toBe('full');
    expect(shouldReopen('full', full, 60000)).toBe(false);
    expect(shouldReopen('broken', full, 60000)).toBe(false);
    expect(shouldReopen('full', { open: false, full: false }, 0)).toBe(true);
  });

  it('keeps a picture that failed to load marked and asks for it again, though the stream runs', () => {
    const live = { open: true, active: true };
    expect(nextFeedState(live, 'broken')).toBe('broken');
    expect(shouldReopen('broken', live, 4999)).toBe(false);
    expect(shouldReopen('broken', live, 5000)).toBe(true);
  });

  it('does not ask while the stream is open', () => {
    expect(shouldReopen('live', { open: true, active: true }, 60000)).toBe(false);
  });

  it('retries an error at most once per 5 s', () => {
    expect(shouldReopen('error', closed, 4999)).toBe(false);
    expect(shouldReopen('error', closed, 5000)).toBe(true);
  });

  it('does nothing for stats that do not say whether a stream is open (the main camera)', () => {
    expect(shouldReopen('live', {}, 0)).toBe(false);
  });
});
