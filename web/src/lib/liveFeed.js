// The AI live picture's state from the server's stats: live, preview (first raw frame, no counts yet), offline, error or loading.
// open: false means no stream of the camera runs yet: its request is on its way (loading), it failed (error stays), or the
// GPU has no room (full). broken: the picture itself failed to load, whatever the stats say, until it is asked for again.
// stream_error 'yolo_off' means the AI is switched off (error: AI not ready); any other stream error is offline
export function nextFeedState(stats, prev) {
  if (stats.open === false && stats.full) return 'full';
  if (prev === 'broken') return 'broken';
  if (stats.open === false) return prev === 'error' ? 'error' : 'loading';
  if (stats.active) return 'live';
  if (stats.stream_error === 'yolo_off') return 'error';
  if (stats.stream_error) return 'offline';
  if (stats.preview) return 'preview';
  if (prev === 'error') return 'error';
  return 'loading';
}

// Request the camera's stream again? When one that was showing is gone, or a full GPU has room again: at once. While a
// request is on its way, or after a failure: at most once per 5 s. msSinceRequest: since the last request.
export function shouldReopen(prev, stats, msSinceRequest) {
  if (prev === 'broken') return !(stats.open === false && stats.full) && msSinceRequest >= 5000;
  if (stats.open !== false || stats.full) return false;
  if (prev === 'loading' || prev === 'error') return msSinceRequest >= 5000;
  return true;
}
