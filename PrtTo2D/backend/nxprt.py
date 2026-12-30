"""Siemens NX .prt container, without NX: sections, Parasolid streams and the face colours of the displayed bodies."""
import re, struct, zlib
import xt

class NotNX(ValueError): pass
MAX_STREAM = 400_000_000

def sections(d):
    """{name: (offset, size)} from the file's directory."""
    if d[:8] != b"SPLMSSTR": raise NotNX("not a Siemens NX part (or saved by an NX version older than this reader knows)")
    p, out = d.find(b"/Root/", 0, 400) - 4, {}
    while p > 0 and p + 4 < len(d):
        n = struct.unpack_from("<I", d, p)[0]; name = d[p+4:p+4+n]
        if n > 200 or not name.startswith(b"/Root/") or p + 20 + n > len(d): break
        off, size = struct.unpack_from("<QQ", d, p + 4 + n); p += n + 20
        if size and off + size <= len(d): out[name.decode("latin1")] = (off, size)
    return out

def streams(b):
    """The Parasolid streams in b: [(offset, bytes)], roll-back deltas left out."""
    out, end = [], 0
    for m in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", b):
        if m.start() < end: continue
        z = zlib.decompressobj()
        try: head = z.decompress(b[m.start():m.start()+4096], 200)
        except zlib.error: continue
        if head[:4] != b"PS\0\0": continue
        z = zlib.decompressobj(); x = z.decompress(b[m.start():], MAX_STREAM)
        if not z.eof: raise NotNX("a geometry stream is damaged or too large")
        end = len(b) - len(z.unused_data)
        if b"(deltas)" not in x[:100]: out.append((m.start(), x))
    return out

def _num(b, p):
    """NX's packed number: one byte v+1, two bytes 0x80|hi lo, or three/five with a longer prefix. -> (value, next)."""
    c = b[p]
    if c < 0x80: return c - 1, p + 1
    if c < 0xA0: return (c & 0x1F) << 8 | b[p+1], p + 2
    if c < 0xC0: return (c & 0x1F) << 16 | b[p+1] << 8 | b[p+2], p + 3
    return None, p + 5
def _pack(n): return bytes([n + 1]) if n < 127 else bytes([0x80 | n >> 8, n & 255])

def colour_tables(b, counts):
    """Displayed bodies' face colours: {face count: [NX colour numbers in face node-id order, ...]}, each table once, for the face counts given.
    Layout: count, face ids, 0 0 0, 1, count, colours, 1, count, one flag per face."""
    out = {}
    for n in set(counts):
        key = _pack(n); p = -1
        while (p := b.find(b"\0\0\0\x01" + key, p + 1)) >= 0:
            q, col = p + 4 + len(key), []
            try:
                while len(col) < n:
                    v, q = _num(b, q)
                    if v is None or not 0 <= v <= 216: break
                    col.append(v)
                if len(col) == n and b[q:q+1+len(key)] == b"\x01" + key and col not in out.setdefault(n, []): out[n].append(col)
            except IndexError: pass
    return {n: t for n, t in out.items() if t}
