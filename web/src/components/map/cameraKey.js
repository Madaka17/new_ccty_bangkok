// What a camera's marker is drawn from. The marker is rebuilt only when this changes, so an open popup stays open
// while the 60 s refresh brings new data for the same camera.
export function cameraMarkerKey(c, active, floodcam) {
  return [c.camid, c.province, c.latitude, c.longitude, c.floodRisk?.level ?? '', active, floodcam].join('|');
}
