import { expect, test } from 'bun:test';
import * as THREE from 'three';
import { splitLayout } from './split.js';

const box = (min, max) => new THREE.Box3(new THREE.Vector3(...min), new THREE.Vector3(...max));

test('split moves the parts out of their case along Z only, in stack order', () => {
  const parts = [
    box([0, 0, 0], [100, 60, 40]), // case
    box([40, 20, 10], [60, 40, 30]), // insert inside it
    box([45, 25, 35], [55, 35, 140]), // long pin through the case top
    box([0, 0, -10], [100, 60, 0]), // plate under the case
  ];
  const moves = splitLayout(parts);
  const moved = parts.map((b, i) => b.clone().translate(moves[i]));
  moves.forEach((m) => expect([m.x, m.y]).toEqual([0, 0]));
  for (let i = 0; i < moved.length; i += 1) {
    for (let j = i + 1; j < moved.length; j += 1) expect(moved[i].intersectsBox(moved[j])).toBe(false);
  }
  const z = moved.map((b) => b.min.z);
  expect(z[3] < z[0] && z[0] < z[1] && z[1] < z[2]).toBe(true); // plate, case, insert, pin
});
