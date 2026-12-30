import * as THREE from 'three';

/**
 * Split view layout: a linear explosion along the model Z axis (the mold opening direction). Parts keep X and Y;
 * in order of height, each one rises above every lower part whose footprint it overlaps, with a gap, so a part
 * nested in another (an insert in its block, the parts in a case) comes out. The stack is centred on the assembly.
 * boxes: THREE.Box3 per part, model mm. Returns the THREE.Vector3 move of each part (x = y = 0).
 */
export function splitLayout(boxes) {
  const all = new THREE.Box3();
  boxes.forEach((b) => all.union(b));
  const size = all.getSize(new THREE.Vector3());
  const gap = 0.05 * Math.max(size.x, size.y, size.z);
  const order = boxes.map((_, i) => i).sort((a, b) => boxes[a].min.z + boxes[a].max.z - boxes[b].min.z - boxes[b].max.z);
  const bottom = []; // each part's new min z
  order.forEach((i, k) => {
    const b = boxes[i];
    bottom[i] = b.min.z;
    for (const j of order.slice(0, k)) {
      const o = boxes[j];
      const overlaps = b.min.x < o.max.x && o.min.x < b.max.x && b.min.y < o.max.y && o.min.y < b.max.y;
      if (overlaps) bottom[i] = Math.max(bottom[i], bottom[j] + o.max.z - o.min.z + gap);
    }
  });
  const lo = Math.min(...bottom);
  const hi = Math.max(...boxes.map((b, i) => bottom[i] + b.max.z - b.min.z));
  const shift = (all.min.z + all.max.z - lo - hi) / 2;
  return boxes.map((b, i) => new THREE.Vector3(0, 0, bottom[i] + shift - b.min.z));
}
