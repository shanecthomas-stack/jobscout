"""Draw the JobScout icon (gradient tile + magnifier) with the standard library only. Writes assets/jobscout.ico."""
import math, struct, zlib
from pathlib import Path

def png(size: int) -> bytes:
    a, b = (124, 92, 255), (34, 211, 238)
    rows = []
    r_out, c = size * 0.30, size * 0.44
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            # rounded square mask
            rad, m = size * 0.22, 0
            dx, dy = max(rad - x, x - (size - 1 - rad), 0), max(rad - y, y - (size - 1 - rad), 0)
            inside = dx * dx + dy * dy <= rad * rad
            t = (x + y) / (2 * size)
            col = [int(a[i] + (b[i] - a[i]) * t) for i in range(3)]
            alpha = 255 if inside else 0
            d = math.hypot(x - c, y - c)
            ring = abs(d - r_out * 0.72) < size * 0.06
            # handle from 45° outward
            hx, hy = x - c, y - c
            along = (hx + hy) / math.sqrt(2)
            across = abs(hx - hy) / math.sqrt(2)
            handle = r_out * 0.78 < along < r_out * 1.45 and across < size * 0.065
            if inside and (ring or handle):
                col = [255, 255, 255]
            row += bytes(col + [alpha])
        rows.append(bytes(row))
    raw = b"".join(rows)
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))

sizes = [16, 32, 48, 256]
imgs = [png(s) for s in sizes]
out = struct.pack("<HHH", 0, 1, len(sizes))
off = 6 + 16 * len(sizes)
for s, im in zip(sizes, imgs):
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(im), off)
    off += len(im)
dest = Path(__file__).resolve().parents[1] / "assets" / "jobscout.ico"
dest.write_bytes(out + b"".join(imgs))
(dest.with_suffix(".png")).write_bytes(imgs[-1])
print(dest)
