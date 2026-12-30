"""Parasolid XT neutral-binary reader (published 'Parasolid XT Format Reference'): bytes -> {index: Node}."""
import struct

NULL = -3.14158e13
_C = "node_id:d attributes:p owner:p next:p previous:p geometric_owner:p sense:c "
BASE = {k: [tuple(f.split(":")) for f in v.split()] for k, v in {
 10: "highest_node_id:d attributes:p attribute_chains:p list:p surface:p curve:p point:p key:p res_size:f res_linear:f ref_instance:p next:p previous:p state:u owner:p type:u sub_instance:p",
 11: "node_id:d attributes:p type:u part:p transform:p assembly:p next_in_part:p prev_in_part:p next_of_part:p prev_of_part:p",
 12: "highest_node_id:d attributes:p attribute_chains:p surface:p curve:p point:p key:p res_size:f res_linear:f ref_instance:p next:p previous:p state:u owner:p body_type:u nom_geom_state:u shell:p boundary_surface:p boundary_curve:p boundary_point:p region:p edge:p vertex:p",
 13: "node_id:d attributes:p body:p next:p face:p edge:p vertex:p region:p front_face:p",
 14: "node_id:d attributes:p tolerance:f next:p previous:p loop:p shell:p surface:p sense:c next_on_surface:p previous_on_surface:p next_front:p previous_front:p front_shell:p",
 15: "node_id:d attributes:p fin:p face:p next:p",
 16: "node_id:d attributes:p tolerance:f fin:p previous:p next:p curve:p next_on_curve:p previous_on_curve:p owner:p",
 17: "attributes:p loop:p forward:p backward:p vertex:p other:p edge:p curve:p next_at_vx:p sense:c",
 18: "node_id:d attributes:p fin:p previous:p next:p point:p tolerance:f owner:p",
 19: "node_id:d attributes:p body:p next:p previous:p shell:p type:c",
 29: "node_id:d attributes:p owner:p next:p previous:p pvec:v",
 30: _C + "pvec:v direction:v", 31: _C + "centre:v normal:v x_axis:v radius:f",
 32: _C + "centre:v normal:v x_axis:v major_radius:f minor_radius:f",
 38: _C + "surface:p2 chart:p start:p end:p",
 40: "base_parameter:f base_scale:f chart_count:d chordal_error:f angular_error:f parameter_error:f2 hvec:h*",
 41: "type:c hvec:h*", 45: "vertices:f*",
 50: _C + "pvec:v normal:v x_axis:v", 51: _C + "pvec:v axis:v radius:f x_axis:v",
 52: _C + "pvec:v axis:v radius:f sin_half_angle:f cos_half_angle:f x_axis:v",
 53: _C + "centre:v radius:f axis:v x_axis:v", 54: _C + "centre:v axis:v major_radius:f minor_radius:f x_axis:v",
 56: _C + "blend_type:c surface:p2 spine:p range:f2 thumb_weight:f2 boundary:p2 start:p end:p",
 59: _C + "boundary:n blend:p", 60: _C + "check:c true_offset:l surface:p offset:f scale:f",
 67: _C + "section:p sweep:v scale:f",
 68: _C + "profile:p base:v axis:v start:v end:v start_param:f end_param:f x_axis:v scale:f",
 70: "node_id:d owner:p next:p previous:p list_type:d list_length:d block_length:d size_of_entry:d list_block:p",
 74: "n_entries:d next_block:p entries:p*", 79: "string:c*",
 80: "next:p identifier:p type_id:d actions:u8 field_names:p legal_owners:l14 fields:u*",
 81: "node_id:d definition:p owner:p next:p previous:p next_of_type:p previous_of_type:p fields:p*",
 82: "values:d*", 83: "values:f*", 84: "values:c*", 85: "values:v*", 86: "values:v*", 87: "values:v*", 88: "values:t*", 89: "values:v*", 98: "values:w*",
 90: "node_id:d attributes:p owner:p next:p previous:p type:u first_member:p",
 91: "dummy_node_id:d owning_group:p owner:p next:p previous:p next_member:p previous_member:p",
 99: "names:p*",
 100: "node_id:d owner:p next:p previous:p rotation_matrix:f9 translation_vector:v scale:f flag:d perspective_vector:v",
 101: "assembly:p attribute:p body:p transform:p surface:p curve:p point:p alive:l attrib_def:p highest_id:d current_id:d",
 102: "string:c*", 120: _C + "type:c data:p tf:p internal_geom:p*",
 121: "geom_type:d real_array:p int_array:p", 122: "key:p real_array:p int_array:p",
 124: _C + "nurbs:p data:p",
 125: "original_uint:i original_vint:i extended_uint:i extended_vint:i self_int:u original_u_start:c original_u_end:c original_v_start:c original_v_end:c extended_u_start:c extended_u_end:c extended_v_start:c extended_v_end:c analytic_form_type:c swept_form_type:c spun_form_type:c blend_form_type:c analytic_form:p swept_form:p spun_form:p blend_form:p",
 126: "u_periodic:l v_periodic:l u_degree:n v_degree:n n_u_vertices:d n_v_vertices:d u_knot_type:u v_knot_type:u n_u_knots:d n_v_knots:d rational:l u_closed:l v_closed:l surface_form:u vertex_dim:n bspline_vertices:p u_knot_mult:p v_knot_mult:p u_knots:p v_knots:p",
 127: "mult:n*", 128: "knots:f*", 130: _C + "type:c data:p tf:p internal_geom:p*",
 133: _C + "basis_curve:p point_1:v point_2:v parm_1:f parm_2:f", 134: _C + "nurbs:p data:p",
 135: "self_int:u analytic_form:p",
 136: "degree:n n_vertices:d vertex_dim:n n_knots:d knot_type:u periodic:l closed:l rational:l curve_form:u bspline_vertices:p knot_mult:p knots:p",
 137: _C + "surface:p b_curve:p original:p tolerance_to_original:f",
 141: "owner:p next:p previous:p shared_geometry:p",
}.items()}
NAMES = {10:"ASSEMBLY",11:"INSTANCE",12:"BODY",13:"SHELL",14:"FACE",15:"LOOP",16:"EDGE",17:"FIN",18:"VERTEX",19:"REGION",29:"POINT",30:"LINE",31:"CIRCLE",32:"ELLIPSE",38:"INTERSECTION",40:"CHART",41:"LIMIT",50:"PLANE",51:"CYLINDER",52:"CONE",53:"SPHERE",54:"TORUS",56:"BLENDED_EDGE",59:"BLEND_BOUND",60:"OFFSET_SURF",67:"SWEPT_SURF",68:"SPUN_SURF",100:"TRANSFORM",101:"WORLD",120:"PE_SURF",124:"B_SURFACE",130:"PE_CURVE",133:"TRIMMED_CURVE",134:"B_CURVE",137:"SP_CURVE"}
_FMT = dict(u="B", c="c", l="B", n="h", w="h", d="i", t="i", f="d", i="dd", v="ddd", h="ddd", b="dddddd")

class XTError(ValueError): pass

class Node:
    def __init__(self, t, i): self.t, self.index = t, i
    @property
    def kind(self): return NAMES.get(self.t, str(self.t))
    def __repr__(self): return f"<{self.kind} #{self.index}>"

def _spec(s):   # "f2" -> ("f", 2); "f*" -> ("f", 1): variable; "f" -> ("f", 0)
    return (s[0], 1 if s[1:] == "*" else int(s[1:] or 0))

def read(d, trace=False):
    """One XT stream -> (root node, nodes). Pointers become Nodes (None when null or not in the file)."""
    if d[:4] != b"PS\0\0": raise XTError("not neutral binary")
    p = 4
    def take(f):
        nonlocal p
        s = struct.Struct(">" + f); v = s.unpack_from(d, p); p += s.size; return v
    def posint():
        r, = take("h")
        if r >= 0: return r - 1
        q, = take("h"); return q * 32767 - r - 1
    def sstr():
        nonlocal p
        n = d[p]; s = d[p+1:p+1+n].decode("latin1"); p += n + 1; return s
    n, = take("H"); version = d[p:p+n].decode(); p += n
    n, = take("I"); schema = d[p:p+n].decode(); p += n
    embedded = schema.count("_") == 3
    if embedded: ntypes, = take("H")
    user, = take("I")
    if user: raise XTError("user fields are not supported")
    def field():
        name = sstr(); cls, = take("H"); n = posint(); t = "p" if cls else sstr()
        x = d[p] if n == 1 else 1
        if n == 1: take("B")
        return (name, t, n, x)
    schemas, nodes = {}, {}
    while True:
        at = p; t, = take("H")
        if t == 1: break
        if t not in schemas:
            base = [(k, *_spec(s), 1) for k, s in BASE.get(t, [])]
            if not embedded: cur = base
            elif t not in BASE:
                n = d[p]; p += 1; sstr(); sstr(); cur = [field() for _ in range(n)]
            elif d[p] == 255: p += 1; cur = base
            else:
                n = d[p]; p += 1; cur, b, ops = [], 0, ""
                while True:
                    o = chr(d[p]); p += 1; ops += o
                    if o == "Z": break
                    if o == "C":
                        if b >= len(base): raise XTError(f"type {t}: base layout too short ({ops})")
                        cur.append(base[b]); b += 1
                    elif o == "D": b += 1
                    elif o in "IA": cur.append(field())
                    else: raise XTError(f"type {t}: bad schema edit {o!r} after {ops} at {p}")
                if len(cur) != n or b != len(base): raise XTError(f"type {t}: {len(cur)} fields of {n}, base {b} of {len(base)} ({ops}) {[c[0] for c in cur]}")
            schemas[t] = cur
        cur = schemas[t]; var = any(n == 1 for _, _, n, _ in cur)
        ln = take("I")[0] if var else 0
        if ln > len(d): raise XTError(f"type {t} at {at}: length {ln}")
        i = posint(); nd = Node(t, i); a = nd.__dict__
        for name, ty, n, x in cur:
            if not x: continue
            c = ln if n == 1 else (n or 1)
            if ty == "p": v = [("@", posint()) for _ in range(c)]
            elif ty == "c": v = d[p:p+c].decode("latin1"); p += c; a[name] = v; continue
            else:
                k = _FMT[ty]; v = take(k * c)
                if len(k) > 1: v = [v[j:j+len(k)] for j in range(0, len(v), len(k))]
            a[name] = list(v) if n else v[0]
        if trace: print(at, nd, {k: v for k, v in a.items() if k not in ("t", "index")})
        nodes[i] = nd
    if posint() != 0: raise XTError("bad terminator")
    for nd in nodes.values():
        for k, v in nd.__dict__.items():
            if type(v) is tuple and v and v[0] == "@": nd.__dict__[k] = nodes.get(v[1])
            elif type(v) is list and v and type(v[0]) is tuple and v[0] and v[0][0] == "@": nd.__dict__[k] = [nodes.get(x[1]) for x in v]
    return nodes.get(1), nodes, len(d) - p
