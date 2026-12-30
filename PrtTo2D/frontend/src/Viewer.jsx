import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { Stack } from '@astryxdesign/core/Stack';
import { splitLayout } from './split.js';

const decode = (b64, Ctor) => {
  const raw = atob(b64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
  return new Ctor(bytes.buffer);
};

const SURFACE = new THREE.MeshLambertMaterial({
  vertexColors: true,
  side: THREE.DoubleSide,
});

const GHOST = new THREE.MeshLambertMaterial({
  vertexColors: true,
  side: THREE.DoubleSide,
  transparent: true,
  opacity: 0.08,
  depthWrite: false,
});

const MARKER = new THREE.MeshBasicMaterial({ color: 0xe5484d, depthTest: false });
const MARK_LINE = new THREE.LineBasicMaterial({ color: 0xe5484d, depthTest: false });
const SNAP_PX = 12; // a pick this close to a mesh vertex (a corner or edge point) snaps to it
const VIEW = new THREE.Vector3(0.8, -0.8, 0.6).normalize(); // fit's camera direction from the target (camera up stays +Y)
const RIGHT = new THREE.Vector3(0, 1, 0).cross(VIEW).normalize(); // screen axes of that view, for the fit
const UP = VIEW.clone().cross(RIGHT);
const FROM_VIEW = new THREE.Matrix4().makeBasis(RIGHT, UP, VIEW); // (screen right, screen up, toward the camera) → model
const TO_VIEW = FROM_VIEW.clone().transpose();

/**
 * Renders one mesh per component on demand (no idle render loop).
 * Click a part to select it; the other parts fade to a ghost.
 * picking: clicks on the selected part go to onPick([x, y, z]) in model mm instead of changing the selection.
 * onFace: painting, a click on the selected part gives onFace(face index) instead.
 * paint: per component, {face index: [r, g, b]} shown over the file's own colours.
 * marker: [x, y, z] of the datum, drawn as a dot on top of everything, or null.
 * snap: picks near a mesh vertex land on it (measuring; the datum pick snaps on the server).
 * marks: [{a, b}] measured point pairs and pending: the first point of the next one, drawn like the marker.
 * exploded: split view, a linear explosion, every part slides along Z out of the stack (split.js); picks and marks stay in model mm.
 */
export default function Viewer({ components, selected, isolated = false, onSelect, apiRef, picking = false, onPick, onFace = null, paint = null, marker = null, snap = false, marks = [], pending = null, exploded = false }) {
  const hostRef = useRef(null);
  const world = useRef(null);
  const selectRef = useRef(onSelect);
  selectRef.current = onSelect;
  const pickRef = useRef(null);
  pickRef.current = { picking, onPick, onFace, selected, snap };

  useEffect(() => {
    const host = hostRef.current;
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
    renderer.setClearColor(0x000000, 0);
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const cam = new THREE.PerspectiveCamera(40, 1, 0.1, 1e5);
    const controls = new OrbitControls(cam, renderer.domElement);
    controls.enableDamping = false;
    scene.add(new THREE.HemisphereLight(0xffffff, 0x555555, 2.2));
    const key = new THREE.DirectionalLight(0xffffff, 1.3);
    key.position.set(1, -2, 3);
    scene.add(key);

    let dirty = true;
    const draw = () => {
      if (!dirty) return;
      dirty = false;
      renderer.render(scene, cam);
    };
    const need = () => {
      if (!dirty) {
        dirty = true;
        requestAnimationFrame(draw);
      }
    };
    controls.addEventListener('change', need);

    const resize = () => {
      const w = host.clientWidth;
      const h = host.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      cam.aspect = w / h;
      cam.updateProjectionMatrix();
      need();
    };
    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(host);
    resize();

    const fit = (only = -1) => {
      const targets = only >= 0 ? [world.current?.meshes[only]].filter(Boolean) : world.current?.meshes || [];
      if (!targets.length) return;
      const box = new THREE.Box3(); // in view axes, so the fit is tight for any layout seen from VIEW
      targets.forEach((m) => box.union(m.geometry.boundingBox.clone().translate(m.userData.goal).applyMatrix4(TO_VIEW)));
      if (box.isEmpty()) return;
      const half = box.getSize(new THREE.Vector3()).multiplyScalar(0.5);
      const radius = Math.max(half.length(), 1e-3);
      const vFov = THREE.MathUtils.degToRad(cam.fov);
      const hFov = 2 * Math.atan(Math.tan(vFov / 2) * Math.max(cam.aspect, 0.1));
      const dist = half.z + 1.15 * Math.max(half.y / Math.tan(vFov / 2), half.x / Math.tan(hFov / 2), 1e-3);
      const centre = box.getCenter(new THREE.Vector3()).applyMatrix4(FROM_VIEW);
      controls.target.copy(centre);
      cam.position.copy(centre).addScaledVector(VIEW, dist);
      cam.near = Math.max(radius / 1000, 0.01);
      cam.far = dist + radius * 20;
      cam.updateProjectionMatrix();
      controls.update();
      dirty = true;
      draw();
    };

    world.current = { scene, cam, controls, renderer, need, fit, meshes: [] };
    if (apiRef) apiRef.current = { fit: () => fit() };
    need();

    const ray = new THREE.Raycaster();
    let down = null;
    const onDown = (e) => {
      down = [e.clientX, e.clientY];
    };
    const onUp = (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) return;
      const rect = renderer.domElement.getBoundingClientRect();
      ray.setFromCamera(
        new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1),
        cam,
      );
      const p = pickRef.current;
      if (p.picking) {   // only the selected part can take the datum
        const part = world.current.meshes[p.selected];
        const hit = part ? ray.intersectObject(part, false)[0] : null;
        if (!hit) return;
        if (p.onFace) {
          const { nodes } = part.userData; // vertices per face, one face after the other
          let face = 0;
          for (let end = nodes[0]; hit.face.a >= end; end += nodes[face]) face += 1;
          p.onFace(face);
          return;
        }
        let best = part.worldToLocal(hit.point.clone()); // model mm, also when the part is split out
        let bestPx = p.snap ? SNAP_PX : 0;
        for (const k of [hit.face.a, hit.face.b, hit.face.c]) {
          const v = new THREE.Vector3().fromBufferAttribute(part.geometry.attributes.position, k);
          const s = part.localToWorld(v.clone()).project(cam);
          const d = Math.hypot(((s.x + 1) / 2) * rect.width + rect.left - e.clientX, ((1 - s.y) / 2) * rect.height + rect.top - e.clientY);
          if (d < bestPx) {
            bestPx = d;
            best = v;
          }
        }
        p.onPick?.(best.toArray());
        return;
      }
      const hit = ray.intersectObjects(world.current.meshes, false).find((h) => h.object.visible);
      selectRef.current(hit ? hit.object.userData.i : -1);
    };
    renderer.domElement.addEventListener('pointerdown', onDown);
    renderer.domElement.addEventListener('pointerup', onUp);

    return () => {
      resizeObserver.disconnect();
      renderer.domElement.removeEventListener('pointerdown', onDown);
      renderer.domElement.removeEventListener('pointerup', onUp);
      controls.dispose();
      world.current?.meshes.forEach((m) => {
        m.geometry.dispose();
      });
      renderer.dispose();
      renderer.domElement.remove();
      world.current = null;
    };
  }, [apiRef]);

  useEffect(() => {
    const w = world.current;
    if (!w) return;
    w.meshes.forEach((m) => {
      w.scene.remove(m);
      m.geometry.dispose();
    });
    w.meshes = [];
    if (components?.length) {
      for (let i = 0; i < components.length; i += 1) {
        const c = components[i];
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.BufferAttribute(decode(c.pos, Float32Array), 3));
        g.setAttribute('color', new THREE.BufferAttribute(decode(c.col, Uint8Array), 3, true));
        g.setIndex(new THREE.BufferAttribute(decode(c.idx, Uint32Array), 1));
        g.computeVertexNormals();
        g.computeBoundingBox();
        const mesh = new THREE.Mesh(g, SURFACE);
        mesh.userData.i = i;
        mesh.userData.nodes = c.nodes;
        mesh.userData.own = g.attributes.color.array.slice(); // the file's colours
        mesh.userData.goal = new THREE.Vector3();
        w.scene.add(mesh);
        w.meshes.push(mesh);
      }
      w.fit();
    }
    w.need();
  }, [components]);

  useEffect(() => {
    const w = world.current;
    if (!w) return;
    w.meshes.forEach((m, i) => {
      const { own, nodes } = m.userData;
      const colour = m.geometry.attributes.color;
      colour.array.set(own);
      const on = paint?.[i] || {};
      let at = 0;
      nodes.forEach((n, f) => {
        if (on[f]) for (let v = at; v < at + n; v += 1) colour.array.set(on[f], v * 3);
        at += n;
      });
      colour.needsUpdate = true;
    });
    w.need();
  }, [paint, components]);

  useEffect(() => {
    const w = world.current;
    if (!w) return;
    w.meshes.forEach((m, i) => {
      const ghost = selected >= 0 && i !== selected;
      m.visible = !(isolated && ghost);
      m.material = ghost ? GHOST : SURFACE;
      m.renderOrder = ghost ? 1 : 0;
    });
    if (selected >= 0) w.fit(selected);
    else if (isolated) w.fit();
    w.need();
  }, [selected, components, isolated]);

  useEffect(() => {
    const w = world.current;
    if (!w?.meshes.length) return undefined;
    const from = w.meshes.map((m) => m.position.clone());
    const moves = exploded && splitLayout(w.meshes.map((m) => m.geometry.boundingBox));
    w.meshes.forEach((m, i) => (moves ? m.userData.goal.copy(moves[i]) : m.userData.goal.set(0, 0, 0)));
    if (w.meshes.every((m, i) => from[i].equals(m.userData.goal))) return undefined;
    w.fit(pickRef.current.selected);
    const t0 = performance.now();
    let raf = 0;
    const step = (now) => {
      const t = Math.min((now - t0) / 400, 1);
      w.meshes.forEach((m, i) => m.position.lerpVectors(from[i], m.userData.goal, t * (2 - t)));
      w.need();
      if (t < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [exploded, components]);

  useEffect(() => {
    const w = world.current;
    if (w) w.renderer.domElement.style.cursor = picking ? 'crosshair' : '';
  }, [picking]);

  useEffect(() => {
    const w = world.current;
    const part = w?.meshes[selected];
    if (!w || !marker || !part) return undefined;
    const sphere = new THREE.Sphere();
    part.geometry.boundingBox.getBoundingSphere(sphere);
    const dot = new THREE.Mesh(new THREE.SphereGeometry(Math.max(sphere.radius * 0.04, 0.05), 16, 12), MARKER);
    dot.position.fromArray(marker);
    dot.renderOrder = 2;
    part.add(dot); // a child of the part, so it moves with it in the split view
    w.need();
    return () => {
      part.remove(dot);
      dot.geometry.dispose();
      w.need();
    };
  }, [marker, selected, components]);

  useEffect(() => {
    const w = world.current;
    const part = w?.meshes[selected];
    if (!w || !part) return undefined;
    const sphere = new THREE.Sphere();
    part.geometry.boundingBox.getBoundingSphere(sphere);
    const r = Math.max(sphere.radius * 0.015, 0.03);
    const group = new THREE.Group();
    const dot = (p) => {
      const m = new THREE.Mesh(new THREE.SphereGeometry(r, 12, 8), MARKER);
      m.position.fromArray(p);
      m.renderOrder = 2;
      group.add(m);
    };
    marks.forEach(({ a, b }) => {
      dot(a);
      dot(b);
      const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...a), new THREE.Vector3(...b)]), MARK_LINE);
      l.renderOrder = 2;
      group.add(l);
    });
    if (pending) dot(pending);
    part.add(group);
    w.need();
    return () => {
      part.remove(group);
      group.children.forEach((o) => o.geometry.dispose());
      w.need();
    };
  }, [marks, pending, selected, components]);

  return <Stack ref={hostRef} className="viewer" width="100%" height="100%" />;
}
