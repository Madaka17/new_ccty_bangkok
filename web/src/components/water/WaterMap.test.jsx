import { describe, it, expect } from 'vitest';
import { sensorNote } from './WaterMap.jsx';

describe('sensorNote', () => {
  it('says there is no sensor data when no BMA road sensor is among the points', () => {
    expect(sensorNote([{ kind: 'report', status: 'report' }])).toMatch(/ไม่มีข้อมูล/);
    expect(sensorNote([])).toMatch(/ไม่มีข้อมูล/);
  });
  it('says nothing when a sensor reports', () => {
    expect(sensorNote([{ kind: 'sensor', status: 'normal' }])).toBeNull();
  });
});
