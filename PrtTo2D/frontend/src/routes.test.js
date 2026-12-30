import { expect, test } from 'bun:test';
import { pageOf } from './routes.js';

test('each route opens its own page, anything else the 3D to 2D page', () => {
  expect(pageOf('#/3d-to-2d')).toBe('drawing');
  expect(pageOf('#/drawing-to-excel')).toBe('excel');
  expect(pageOf('')).toBe('drawing');
  expect(pageOf('#/nope')).toBe('drawing');
});
