// The AI live picture's state from the server's stats: live, preview (first raw frame, no counts yet), offline, error or loading
export function nextFeedState(stats, prev) {
  if (stats.active) return 'live';
  if (stats.stream_error) return 'offline';
  if (stats.preview) return 'preview';
  if (prev === 'error') return 'error';
  return 'loading';
}
