"""Decoded Parasolid XT body (xt.read) -> OpenCascade solid in mm, with each face's XT node."""
import ocpcompat  # noqa
import math
import numpy as np
from OCP.gp import gp_Pnt, gp_Dir, gp_Vec, gp_Ax2, gp_Ax3, gp_Pnt2d
from OCP.Geom import (Geom_Line, Geom_Circle, Geom_Ellipse, Geom_BSplineCurve, Geom_Plane, Geom_CylindricalSurface, Geom_ConicalSurface,
    Geom_SphericalSurface, Geom_ToroidalSurface, Geom_BSplineSurface, Geom_SurfaceOfLinearExtrusion, Geom_SurfaceOfRevolution, Geom_OffsetSurface)
from OCP.GeomAPI import GeomAPI_Interpolate, GeomAPI_ProjectPointOnCurve, GeomAPI_PointsToBSplineSurface, GeomAPI_ProjectPointOnSurf
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Vertex, TopoDS_Wire, TopoDS_Face, TopoDS_Shell, TopoDS_Solid
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.ShapeFix import ShapeFix_Shape
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
from arrays import HPnt, Pnt1, Pnt2, Real1, Real2, Int1

MM = 1000.0
class Unsupported(ValueError): pass

def P(v): return gp_Pnt(*(c * MM for c in v))
def D(v): return gp_Dir(*v)
def arr(p): return np.array((p.X(), p.Y(), p.Z()))

def _fill(a, vals):
    for i, v in enumerate(vals, 1): a.SetValue(i, v)
    return a

def _out(fn, n):
    """The n numbers a method returns; OCP 7 wants placeholders for them."""
    try: return fn()
    except TypeError: return fn(*[0.] * n)

def interpolate(pts, closed=False):
    """C2 cubic through the points (mm)."""
    keep = [pts[0]]
    for q in pts[1:]:
        if np.linalg.norm(q - keep[-1]) > 1e-6: keep.append(q)
    if closed: keep = keep[:-1] if np.linalg.norm(keep[0] - keep[-1]) < 1e-5 else keep
    h = HPnt(1, len(keep))
    for i, q in enumerate(keep, 1): h.SetValue(i, gp_Pnt(*map(float, q)))
    ip = GeomAPI_Interpolate(h, closed, 1e-7); ip.Perform()
    if not ip.IsDone(): raise Unsupported("a curve could not be interpolated")
    return ip.Curve()

def nurbs2d(n):
    """2D B-curve of an SP curve -> evaluator t -> (u, v)."""
    dim, k = n.vertex_dim, n.degree
    c = np.array(n.bspline_vertices.vertices).reshape(-1, dim)
    kn = np.repeat(n.knots.knots, n.knot_mult.mult)
    def f(t):
        i = min(max(int(np.searchsorted(kn, t, "right")) - 1, k), len(c) - 1)
        d = [c[j + i - k].copy() for j in range(k + 1)]
        for r in range(1, k + 1):
            for j in range(k, r - 1, -1):
                a0, a1 = kn[j + i - k], kn[j + 1 + i - r]; a = 0 if a1 == a0 else (t - a0) / (a1 - a0)
                d[j] = (1 - a) * d[j - 1] + a * d[j]
        q = d[k]; return q[:2] / q[2] if dim == 3 else q
    return f

class Builder:
    def __init__(self):
        self.curves, self.surfs, self.edges, self.verts, self.ranges, self.notes, self.b = {}, {}, {}, {}, {}, [], BRep_Builder()

    # -- curves: OCC curve in the natural direction --
    def curve(self, c):
        if c.index not in self.curves: self.curves[c.index] = self._curve(c)
        return self.curves[c.index]
    def _curve(self, c):
        k = c.kind
        if k == "LINE": return Geom_Line(P(c.pvec), D(c.direction))
        if k == "CIRCLE": return Geom_Circle(gp_Ax2(P(c.centre), D(c.normal), D(c.x_axis)), c.radius * MM)
        if k == "ELLIPSE": return Geom_Ellipse(gp_Ax2(P(c.centre), D(c.normal), D(c.x_axis)), c.major_radius * MM, c.minor_radius * MM)
        if k == "B_CURVE":
            n = c.nurbs; dim = n.vertex_dim; v = np.array(n.bspline_vertices.vertices).reshape(-1, dim)
            w = v[:, 3] if dim == 4 else np.ones(len(v)); xyz = v[:, :3] / w[:, None]
            a = (_fill(Pnt1(1, len(v)), [P(q) for q in xyz]), _fill(Real1(1, len(v)), map(float, w)),
                 _fill(Real1(1, n.n_knots), n.knots.knots[:n.n_knots]), _fill(Int1(1, n.n_knots), n.knot_mult.mult[:n.n_knots]))
            return Geom_BSplineCurve(*a, n.degree, False)
        if k == "INTERSECTION":
            pts = [np.array(h) * MM for h in c.chart.hvec]
            if c.start and c.start.type == "T": pts.insert(0, np.array(c.start.hvec[0]) * MM)
            if c.end and c.end.type == "T": pts.append(np.array(c.end.hvec[0]) * MM)
            closed = np.linalg.norm(pts[0] - pts[-1]) < 1e-5 and len(pts) > 3
            return interpolate(self.refine(c, pts), closed)
        raise Unsupported(f"curve type {k}")

    # -- true intersection curves: the file holds only a coarse chart of points --
    def on_curve(self, c, p, state):
        """The curve's point nearest to p, by Newton from the last one."""
        g = self.curve(c); t = state.get("t")
        if t is None: t = self.param(g, gp_Pnt(*map(float, p)))
        lo, hi = (-math.inf, math.inf) if g.IsPeriodic() or isinstance(g, Geom_Line) else (g.FirstParameter(), g.LastParameter())
        q, d1, d2 = gp_Pnt(), gp_Vec(), gp_Vec()
        for _ in range(20):
            g.D2(float(t), q, d1, d2); r = arr(q) - p; a = arr(d1); h = a @ a + r @ arr(d2); st = (r @ a) / (h if h > 0 else a @ a)
            t2 = min(max(t - st, lo), hi)
            if abs(t2 - t) < 1e-12 * (1 + abs(t)): break
            t = t2
        state["t"] = t; return arr(g.Value(float(t)))

    def foot(self, s, p, state):
        """(nearest point of surface s, its natural unit normal)."""
        k = s.kind
        if k == "PLANE": n = np.array(s.normal); o = np.array(s.pvec) * MM; return p - n * ((p - o) @ n), n
        if k == "SPHERE": o = np.array(s.centre) * MM; n = (p - o) / np.linalg.norm(p - o); return o + n * s.radius * MM, n
        if k in ("CYLINDER", "CONE", "TORUS"):
            o = np.array(s.centre if k == "TORUS" else s.pvec) * MM; A = np.array(s.axis); h = (p - o) @ A; e = p - o - h * A; rho = np.linalg.norm(e); e = e / rho
            if k == "CYLINDER": return o + h * A + e * s.radius * MM, e
            if k == "TORUS": c = o + e * s.major_radius * MM; n = (p - c) / np.linalg.norm(p - c); return c + n * s.minor_radius * MM, n
            n = e * s.cos_half_angle - A * s.sin_half_angle; return p - n * ((rho - s.radius * MM) * s.cos_half_angle - h * s.sin_half_angle), n
        if k == "OFFSET_SURF":
            q, n = self.foot(s.surface, p, state); d = s.offset * MM * (1 if s.surface.sense == "+" else -1); return q + n * d, n
        if k == "BLENDED_EDGE":
            r = abs(s.range[0]) * MM
            if r < 1e-6: raise Unsupported("a point on a zero blend")
            c = self.on_curve(s.spine, p, state); n = (p - c) / np.linalg.norm(p - c); return c + n * r, n
        g = self.surface(s); uv = state.get("uv")
        if uv is None:
            pr = GeomAPI_ProjectPointOnSurf(gp_Pnt(*map(float, p)), g)
            if not pr.NbPoints(): raise Unsupported("a point could not be placed on its surface")
            uv = np.array(_out(pr.LowerDistanceParameters, 2))
        q, du, dv = gp_Pnt(), gp_Vec(), gp_Vec(); b = np.array(_out(g.Bounds, 4)); lo, hi = b[[0, 2]], b[[1, 3]]
        for _ in range(30):
            g.D1(float(uv[0]), float(uv[1]), q, du, dv); J = np.column_stack((arr(du), arr(dv))); st = np.linalg.lstsq(J, p - arr(q), rcond=None)[0]
            new = np.clip(uv + st, lo, hi)
            if np.abs(J @ (new - uv)).max() < 1e-10: break
            uv = new
        state["uv"] = uv; n = np.cross(arr(du), arr(dv)); return arr(q), n / np.linalg.norm(n)

    def refine(self, c, pts):
        """Chart points -> enough true points of the surfaces' intersection for a cubic to follow it (about 1e-6 mm)."""
        a, b = c.surface; bound = next((s for s in (a, b) if s.kind == "BLEND_BOUND"), None); sa, sb = {}, {}
        if bound is not None:   # where the ball touches its support: the foot of the ball's centre
            bl = bound.blend; sup = bl.surface[1 - bound.boundary]
            if abs(bl.range[0]) * MM < 1e-6: return pts
            def solve(p, m, d):
                for _ in range(25):
                    q, _n = self.foot(sup, self.on_curve(bl.spine, p, sa), sb); e = (q - m) @ d
                    if abs(e) < 1e-9: return q
                    p = q - d * e
                return q
        else:
            def solve(p, m, d):
                for _ in range(25):
                    qa, na = self.foot(a, p, sa); qb, nb = self.foot(b, p, sb)
                    st = np.linalg.lstsq(np.array((na, nb, d)), np.array(((qa - p) @ na, (qb - p) @ nb, (m - p) @ d)), rcond=1e-9)[0]; p = p + st
                    if np.abs(st).max() < 1e-9: return p
                return p
        out = [pts[0]]
        try:
            for p, q in zip(pts, pts[1:]):
                L = np.linalg.norm(q - p)
                if L < 1e-6: continue
                if L < .02: out.append(q); continue   # the short step to a terminator
                d = (q - p) / L; sa.clear(); sb.clear(); m = (p + q) / 2; x = solve(m, m, d); sag = np.linalg.norm(x - m)
                if sag > L: raise Unsupported("the refined curve left its chart")
                k = min(48, max(2, 2 * math.ceil(math.sqrt(sag / 1e-3)))); sa.clear(); sb.clear()
                for i in range(1, k):
                    w = i / k; m = p + (q - p) * w; x = solve(m + (x - m) * 0, m, d); out.append(x)
                out.append(q)
        except (Unsupported, np.linalg.LinAlgError, RuntimeError) as e:
            self.notes.append(f"curve {c.index} ({a.kind}/{b.kind}): drawn through its {len(pts)} stored points only ({e})"); return pts
        return out

    def blend_sp(self, c, t0, t1, ends):
        """Points of an SP curve on a rolling-ball blend: v runs 0..1 between the contacts with the two supports. Which end is 0, and
        the sign of u, depend on the spine's sense; the curve's stored end points tell."""
        s = c.surface; f = nurbs2d(c.b_curve.nurbs); r = abs(s.range[0]) * MM; g = self.curve(s.spine)
        if s.spine.kind not in ("CIRCLE", "ELLIPSE") or ends is None: raise Unsupported("a curve in the parameters of a blend")
        def run(way, sup, ts):
            st, out = ({}, {}), []
            for t in ts:
                u, v = f(t); C = arr(g.Value(float(way * u))); d = []
                for x, z in zip(sup, st):
                    q = self.on_curve(x.spine, C, z) if x.kind == "BLENDED_EDGE" and abs(x.range[0]) < 1e-9 else self.foot(x, C, z)[0]
                    d.append((q - C) / np.linalg.norm(q - C))
                w = math.acos(np.clip(d[0] @ d[1], -1, 1)); out.append(C + r * (math.sin((1 - v) * w) * d[0] + math.sin(v * w) * d[1]) / math.sin(w))
            return out
        off, way, sup = min(((max(np.linalg.norm(p - e) for p, e in zip(run(w, x, (t0, t1)), ends)), w, x) for w in (1, -1) for x in (s.surface, s.surface[::-1])), key=lambda o: o[0])
        if off > .02: raise Unsupported(f"a curve on a blend (its ends are {off:.3f} mm off)")
        return run(way, sup, np.linspace(t0, t1, 33))

    def sp(self, c, t0=None, t1=None, ends=None):
        n = c.b_curve.nurbs; f = nurbs2d(n); kn = n.knots.knots
        if t0 is None: t0, t1 = kn[0], kn[-1]
        if c.surface.kind == "BLENDED_EDGE": return self.blend_sp(c, t0, t1, ends)
        s = self.surface(c.surface); m = self.uv(c.surface); lo, hi = min(t0, t1), max(t0, t1)
        br = [lo] + [k for k in kn if lo < k < hi] + [hi]; per = max(4, math.ceil(64 / (len(br) - 1)))
        if c.surface.kind == "PLANE" and n.degree == 1: per = 1   # straight pieces
        ts = [a + (b - a) * i / per for a, b in zip(br, br[1:]) for i in range(per)] + [hi]
        if t1 < t0: ts.reverse()
        return [arr(s.Value(*map(float, m(*f(t))))) for t in ts]

    # -- surfaces --
    def surface(self, s):
        if s.index not in self.surfs: self.surfs[s.index] = self._surface(s)
        return self.surfs[s.index]
    def uv(self, s):
        """XT surface parameters (m) -> OCC parameters (mm)."""
        k = s.kind
        if k == "PLANE": return lambda u, v: (u * MM, v * MM)
        if k == "CYLINDER": return lambda u, v: (u, v * MM)
        if k == "CONE": return lambda u, v: (u, v * MM / s.cos_half_angle)
        if k in ("SPHERE", "TORUS", "B_SURFACE"): return lambda u, v: (u, v)
        if k == "OFFSET_SURF": return self.uv(s.surface)
        if k == "SWEPT_SURF" and s.section.kind != "LINE": return lambda u, v: (u, v * MM)
        raise Unsupported(f"a curve in the parameters of {k}")
    def _surface(self, s):
        k = s.kind
        if k == "PLANE": return Geom_Plane(gp_Ax3(P(s.pvec), D(s.normal), D(s.x_axis)))
        if k == "CYLINDER": return Geom_CylindricalSurface(gp_Ax3(P(s.pvec), D(s.axis), D(s.x_axis)), s.radius * MM)
        if k == "CONE": return Geom_ConicalSurface(gp_Ax3(P(s.pvec), D(s.axis), D(s.x_axis)), math.atan2(s.sin_half_angle, s.cos_half_angle), s.radius * MM)
        if k == "SPHERE": return Geom_SphericalSurface(gp_Ax3(P(s.centre), D(s.axis), D(s.x_axis)), s.radius * MM)
        if k == "TORUS":
            if s.major_radius <= 0: raise Unsupported("a lemon-shaped torus")
            return Geom_ToroidalSurface(gp_Ax3(P(s.centre), D(s.axis), D(s.x_axis)), s.major_radius * MM, s.minor_radius * MM)
        if k == "SWEPT_SURF": return Geom_SurfaceOfLinearExtrusion(self.curve(s.section), D(s.sweep))
        if k == "OFFSET_SURF": return Geom_OffsetSurface(self.surface(s.surface), s.offset * MM * (1 if s.surface.sense == "+" else -1))
        if k == "B_SURFACE":
            n = s.nurbs; dim, nu, nv = n.vertex_dim, n.n_u_vertices, n.n_v_vertices
            v = np.array(n.bspline_vertices.vertices).reshape(nu, nv, dim); poles, ws = Pnt2(1, nu, 1, nv), Real2(1, nu, 1, nv)
            for i in range(nu):
                for j in range(nv):
                    w = float(v[i, j, 3]) if dim == 4 else 1.0
                    poles.SetValue(i + 1, j + 1, P(v[i, j, :3] / w)); ws.SetValue(i + 1, j + 1, w)
            r = lambda kn, m: (_fill(Real1(1, m), kn.knots[:m]))
            q = lambda mu, m: (_fill(Int1(1, m), mu.mult[:m]))
            return Geom_BSplineSurface(poles, ws, r(n.u_knots, n.n_u_knots), r(n.v_knots, n.n_v_knots), q(n.u_knot_mult, n.n_u_knots), q(n.v_knot_mult, n.n_v_knots), n.u_degree, n.v_degree, False, False)
        raise Unsupported(f"surface type {k}")
    def spun(self, s):   # u = angle, v = profile: the natural normal is opposite to XT's
        from OCP.gp import gp_Ax1
        return Geom_SurfaceOfRevolution(self.curve(s.profile), gp_Ax1(P(s.base), D(s.axis)))

    # -- topology --
    def vertex(self, v):
        if v.index not in self.verts:
            t = TopoDS_Vertex(); tol = v.tolerance * MM if v.tolerance > 0 else 1e-5
            self.b.MakeVertex(t, P(v.point.pvec), tol); self.verts[v.index] = t
        return self.verts[v.index]

    def _oriented(self, c):
        """Curve of an edge, running along the edge."""
        if c.kind == "TRIMMED_CURVE": c = c.basis_curve
        g = self.curve(c)
        return g.Reversed() if c.sense == "-" else g

    def edge(self, e):
        if e.index in self.edges: return self.edges[e.index]
        f = e.fin; back = f.backward.vertex; v0, v1 = (back, f.vertex) if f.sense == "+" else (f.vertex, back)
        if f.vertex is None: v0 = v1 = None
        if e.curve is not None: g = self._oriented(e.curve)
        else: g = self._tolerant(e, v0, v1)
        t0, t1 = g.FirstParameter(), g.LastParameter(); tol = max(1e-5, e.tolerance * MM if e.tolerance > 0 else 0)
        if v0 is not None:
            a, b = P(v0.point.pvec), P(v1.point.pvec); per = g.Period() if g.IsPeriodic() else 0
            ta, tb = self.param(g, a), self.param(g, b)
            closed = getattr(g, "IsClosed")() if not isinstance(g, Geom_Line) else False
            if per:
                while tb <= ta + 1e-9: tb += per
                while tb > ta + per + 1e-9: tb -= per
                if v0 is not v1 and tb - ta > per - 1e-7: self.notes.append(f"edge {e.index}: almost a full turn")
            elif closed:
                if v0 is v1: ta, tb = t0, t1
                elif tb <= ta: ta, tb = (t0, tb) if a.Distance(g.Value(t0)) < 1e-3 else (ta, t1)
            if tb <= ta:
                self.notes.append(f"edge {e.index} ({e.curve.kind if e.curve else 'tolerant'}) runs backwards"); g = g.Reversed(); ta, tb = self.param(g, a), self.param(g, b)
            da, db = g.Value(ta).Distance(a), g.Value(tb).Distance(b); t0, t1 = ta, tb
            V0, V1 = self.vertex(v0), self.vertex(v1)
            self.b.UpdateVertex(V0, max(BRep_Tool.Tolerance_s(V0), da * 1.01 + 1e-7)); self.b.UpdateVertex(V1, max(BRep_Tool.Tolerance_s(V1), db * 1.01 + 1e-7))
            if max(da, db) > .01 and e.tolerance <= 0: self.notes.append(f"edge {e.index} ({e.curve.kind}) misses its vertex by {max(da, db):.4f} mm")
        else:
            V0 = V1 = TopoDS_Vertex(); self.b.MakeVertex(V0, g.Value(t0), 1e-5)
        t = TopoDS_Edge(); self.b.MakeEdge(t, g, tol); self.b.Add(t, V0.Oriented(TopAbs_FORWARD)); self.b.Add(t, V1.Oriented(TopAbs_REVERSED)); self.b.Range(t, t0, t1)
        self.edges[e.index] = t; self.ranges[e.index] = (g, t0, t1)
        return t

    def param(self, g, p):
        pr = GeomAPI_ProjectPointOnCurve(p, g); best = None
        if pr.NbPoints(): best = (pr.LowerDistance(), pr.LowerDistanceParameter())
        if not g.IsPeriodic() and not isinstance(g, Geom_Line):   # an end can be nearer than any foot of a perpendicular
            for t in (g.FirstParameter(), g.LastParameter()):
                d = g.Value(t).Distance(p)
                if best is None or d < best[0] - 1e-9: best = (d, t)
        if best is None: raise Unsupported("a point could not be placed on its curve")
        return best[1]

    def _tolerant(self, e, v0, v1):
        """A tolerant edge holds no curve of its own: take the SP curve of the fin on the simplest surface."""
        fins, f = [], e.fin
        while True:
            if f.curve is not None: fins.append(f)
            f = f.other
            if f is None or f is e.fin: break
        rank = {"PLANE": 0, "CYLINDER": 1, "CONE": 2, "SPHERE": 2, "TORUS": 2, "B_SURFACE": 3, "SWEPT_SURF": 3, "OFFSET_SURF": 4}
        def key(c):
            s = (c.basis_curve if c.kind == "TRIMMED_CURVE" else c).surface
            return rank.get(s.kind, 9 if s.kind == "BLENDED_EDGE" and s.spine.kind in ("CIRCLE", "ELLIPSE") else 10)
        c = min((f.curve for f in fins), key=key)
        pts = self.sp(c.basis_curve, c.parm_1, c.parm_2, [np.array(c.point_1) * MM, np.array(c.point_2) * MM]) if c.kind == "TRIMMED_CURVE" else self.sp(c)
        if v0 is not None:
            a, b = (np.array(v.point.pvec) * MM for v in (v0, v1))
            if v0 is not v1 and np.linalg.norm(pts[0] - a) + np.linalg.norm(pts[-1] - b) > np.linalg.norm(pts[0] - b) + np.linalg.norm(pts[-1] - a): pts.reverse()
        if len(pts) == 2: d = pts[1] - pts[0]; return Geom_Line(gp_Pnt(*map(float, pts[0])), gp_Dir(*map(float, d)))
        return interpolate(pts)

    @staticmethod
    def loops(face):
        l = face.loop
        while l is not None:
            fins, f = [], l.fin
            while True:
                fins.append(f); f = f.forward
                if f is None or f is l.fin: break
            yield fins
            l = l.next

    def fin_points(self, f, n=9):
        self.edge(f.edge); g, t0, t1 = self.ranges[f.edge.index]
        ts = np.linspace(t0, t1, n); q = [arr(g.Value(float(t))) for t in ts]
        return q if f.sense == "+" else q[::-1]

    def blend(self, s, loops):
        """Rolling-ball blend: circles of the ball's radius square to the spine, over the arc the face's boundary covers.
        Returns (surface, True when the face normal is the surface's own): the loops run with the face on their left."""
        r = max(map(abs, s.range)) * MM; sp = self.curve(s.spine)
        if r < 1e-6: raise Unsupported("a blend of zero radius")
        rows = []
        for fins in loops:
            row = [q for f in fins for q in self.fin_points(f)[:-1]]
            rows.append([(self.param(sp, gp_Pnt(*map(float, q))), q) for q in row])
        us = [u for row in rows for u, _ in row]; lo, hi = min(us), max(us)
        if sp.IsPeriodic():   # take the part of the spine without the widest gap
            per = sp.Period(); su = sorted(us); gaps = [(b - a, b) for a, b in zip(su, su[1:] + [su[0] + per])]; g, st = max(gaps)
            if g > 1e-3: lo = st; rows = [[(lo + (u - lo) % per, q) for u, q in row] for row in rows]; hi = max(u for row in rows for u, _ in row)
        def frame(u):
            p, t = gp_Pnt(), gp_Vec(); sp.D1(float(u), p, t); t = arr(t); return arr(p), t / np.linalg.norm(t)
        m = (hi - lo) * .02 + 1e-9
        if not sp.IsPeriodic() and not isinstance(sp, Geom_Line): lo, hi = max(sp.FirstParameter(), lo - m), min(sp.LastParameter(), hi + m)
        else: lo, hi = lo - m, hi + m
        N = 60 if not isinstance(sp, Geom_Line) else 4
        grid = np.linspace(lo, hi, N); cs, ts, xs = [], [], []
        first = next(q for row in rows for _, q in row)
        for u in grid:   # a frame that does not twist
            c, t = frame(u); x = xs[-1] if xs else (first - c); x = x - t * (x @ t); xs.append(x / np.linalg.norm(x)); cs.append(c); ts.append(t)
        def angle(u, q):
            i = int(np.clip(np.searchsorted(grid, u), 1, N - 1)); w = (u - grid[i - 1]) / (grid[i] - grid[i - 1]); x = xs[i - 1] * (1 - w) + xs[i] * w
            c, t = frame(u); x = x - t * (x @ t); y = np.cross(t, x); d = q - c; return math.atan2(d @ y, d @ x)
        area, al = 0, []
        for row in rows:
            a = np.unwrap([angle(u, q) for u, q in row]); al.append(a)
        base = al[0].mean(); al = [a - 2 * math.pi * round((a.mean() - base) / (2 * math.pi)) for a in al]
        for row, a in zip(rows, al):
            u = np.array([x[0] for x in row]); area += .5 * float(np.sum(u * np.roll(a, -1) - np.roll(u, -1) * a))
        a0, a1 = min(a.min() for a in al), max(a.max() for a in al); pad = min(.1, (2 * math.pi - (a1 - a0)) / 3); a0 -= pad; a1 += pad
        M = max(8, math.ceil((a1 - a0) / math.radians(6))); an = np.linspace(a0, a1, M); g = Pnt2(1, N, 1, M)
        for i in range(N):
            y = np.cross(ts[i], xs[i])
            for j, a in enumerate(an): g.SetValue(i + 1, j + 1, gp_Pnt(*map(float, cs[i] + r * (math.cos(a) * xs[i] + math.sin(a) * y))))
        ip = GeomAPI_PointsToBSplineSurface(); ip.Interpolate(g)
        off = max(abs(np.linalg.norm(q - frame(u)[0]) - r) for row in rows for u, q in row)
        if off > .005: self.notes.append(f"blend {s.index}: its boundary is {off:.4f} mm off the ball")
        return ip.Surface(), area > 0   # natural normal = du x dv: positive area = the loops run counter-clockwise about it

    def face(self, f):
        s = f.surface; loops = list(self.loops(f)); same = (f.sense == "+") == (s.sense == "+")
        if s.kind == "BLENDED_EDGE": g, same = self.blend(s, loops)
        elif s.kind == "SPUN_SURF": g = self.spun(s); same = not same
        else: g = self.surface(s)
        t = TopoDS_Face(); self.b.MakeFace(t, g, 1e-5)
        for fins in loops:
            w = TopoDS_Wire(); self.b.MakeWire(w)
            if fins[0].edge is None: continue   # an isolated vertex, e.g. a cone's tip
            for fin in fins:
                self.b.Add(w, self.edge(fin.edge).Oriented(TopAbs_FORWARD if fin.sense == "+" else TopAbs_REVERSED))
            self.b.Add(t, w if same else w.Reversed())
        return t if same else t.Reversed()

def shells(body):
    """The face lists of the body's solid regions."""
    r = body.region
    while r is not None:
        if r.type == "S":
            sh = r.shell
            while sh is not None:
                fs, f = [], sh.face
                while f is not None: fs.append(f); f = f.next
                if fs: yield fs
                sh = sh.next
        r = r.next

def solid(body):
    """-> (TopoDS_Solid, [(face, XT FACE node)], notes)."""
    B = Builder(); so = TopoDS_Solid(); B.b.MakeSolid(so); made = []
    for fs in shells(body):
        sh = TopoDS_Shell(); B.b.MakeShell(sh)
        for f in fs: t = B.face(f); B.b.Add(sh, t); made.append((t, f))
        sh.Closed(True); B.b.Add(so, sh)
    fix = ShapeFix_Shape(so); fix.SetPrecision(1e-5); fix.SetMaxTolerance(.05); fix.Perform(); out = fix.Shape(); ctx = fix.Context()
    faces = [(ctx.Apply(t), f) for t, f in made]
    return out, faces, B.notes
