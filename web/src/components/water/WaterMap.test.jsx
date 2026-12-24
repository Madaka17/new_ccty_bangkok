import { describe, it, expect } from 'vitest';
import { sensorNote } from './WaterMap.jsx';

describe('sensorNote', () => {
  it('says there is no sensor data when no BMA road sensor is among the points', () => {
    expect(sensorNote([{ kind: 'report', status: 'report' }], true)).toMatch(/ไม่มีข้อมูล/);
    expect(sensorNote([], true)).toMatch(/ไม่มีข้อมูล/);
  });
  it('says nothing while the map is still loading', () => {
    expect(sensorNote([], false)).toBeNull();
  });
  it('says nothing when a sensor reports', () => {
    expect(sensorNote([{ kind: 'sensor', status: 'normal' }], true)).toBeNull();
  });
});
