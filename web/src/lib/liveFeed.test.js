import { describe, it, expect } from 'vitest';
import { nextFeedState } from './liveFeed.js';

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

  it('gives stream_error priority over preview', () => {
    expect(nextFeedState({ stream_error: 'offline', preview: true }, 'preview')).toBe('offline');
  });
});
