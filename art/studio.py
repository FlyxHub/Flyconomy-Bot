"""Renders the website's pictures with Blender 5, all under the same light:
a violet dusk with one gold lamp, which is the light over the site's city.

    blender -b -P art/studio.py -- src/flyconomy/data/site [--quick] [names...]

Leave the names out to render all of them, which takes about half an hour on a
GPU. Every scene in CLIPS makes two files: ``name.webp``, a still, and
``name.mp4``, about a second of it moving from that still, a pause, and the same
backwards, so the page can play it, hold it, and turn it round at any point. Both are
saved again in smaller sizes, and the page takes the one that fits. The cut-outs the games play
with are stills only. ``--quick`` renders small, rough and every sixth frame,
to look at a change; it writes a strip of frames and no clip. Needs ffmpeg.

A new game needs a scene in SCENES here and its name in SITE_CLIPS in
cogs/api.py. Lengths are arbitrary units on a floor at z=0; each scene returns
where the camera stands, what it looks at, its lens, and its f-stop (0 for all
in focus). Movement is a function of time from 0 to 1, given to move().
"""

import bmesh, bpy, math, os, random, shutil, subprocess, sys, tempfile
import numpy as np
from mathutils import Matrix, Vector

args = sys.argv[sys.argv.index("--") + 1 :]
QUICK = "--quick" in args
OUT, *ONLY = [a for a in args if not a.startswith("--")]
W, H, CUT, SAMPLES = (600, 375, 210, 40) if QUICK else (1200, 750, 420, 256)
CLIP_W, CLIP_H, CLIP_SAMPLES, FPS = 960, 600, 64, 60
# How long a clip waits before it goes back. HOLD in app.js is the same.
HOLD = 0.5
D, TAU = math.radians, math.tau
FONTS = "C:/Windows/Fonts/"
BRAND, SERIF, SYMBOL, SANS = (
    FONTS + f for f in ("seguibl.ttf", "georgiab.ttf", "seguisym.ttf", "arialbd.ttf")
)


# ------------------------------------------------------------------ materials
def rgb(color):
    return [((int(color[i : i + 2], 16) / 255) ** 2.2) for i in (1, 3, 5)] + [1]


def mat(name, color, metal=0, rough=0.4, coat=0, bump=0, scale=60, trans=0, emit=0, mix=None,
        stretch=(1, 1, 1), spun=0, cut=False):  # fmt: skip
    """A surface. ``spun`` brushes the metal in circles round Z, the way a lathe
    leaves it; ``cut`` takes the roughness of each point from the mesh."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    p = n["Principled BSDF"]
    for key, value in {
        "Base Color": rgb(color),
        "Metallic": metal,
        "Roughness": rough,
        "Coat Weight": coat,
        "Coat Roughness": 0.05,
        "Transmission Weight": trans,
        "IOR": 1.5,
        "Emission Color": rgb(color),
        "Emission Strength": emit,
        "Anisotropic": spun,
    }.items():
        p.inputs[key].default_value = value
    if spun:
        t = n.new("ShaderNodeTangent")
        t.direction_type, t.axis = "RADIAL", "Z"
        l.new(t.outputs[0], p.inputs["Tangent"])
    if cut:
        a = n.new("ShaderNodeAttribute")
        a.attribute_name = "polish"
        l.new(a.outputs["Fac"], p.inputs["Roughness"])
    if bump or mix:
        co, mp, t = (n.new("ShaderNode" + k) for k in ("TexCoord", "Mapping", "TexNoise"))
        mp.inputs["Scale"].default_value = stretch
        t.inputs["Scale"].default_value = scale
        t.inputs["Detail"].default_value = 6
        l.new(co.outputs["Object"], mp.inputs[0])
        l.new(mp.outputs[0], t.inputs["Vector"])
        if bump:
            b = n.new("ShaderNodeBump")
            b.inputs["Strength"].default_value = bump
            b.inputs["Distance"].default_value = 0.02
            l.new(t.outputs[0], b.inputs["Height"])
            l.new(b.outputs[0], p.inputs["Normal"])
        if mix:
            x = n.new("ShaderNodeValToRGB")
            for e, at, c in zip(x.color_ramp.elements, (0.36, 0.66), (color, mix)):
                e.position, e.color = at, rgb(c)
            l.new(t.outputs[0], x.inputs[0])
            l.new(x.outputs[0], p.inputs["Base Color"])
    return m


steel = lambda: mat("steel", "#b4b9c4", 1, 0.23)
brushed = lambda: mat("brushed", "#aeb3bf", 1, 0.3, bump=0.05, scale=30, stretch=(0.6, 30, 30))
spun = lambda: mat("spun", "#a9aebb", 1, 0.3, spun=0.75)
dark = lambda: mat("dark", "#2b2d36", 1, 0.34)
chrome = lambda: mat("chrome", "#dfe3ea", 1, 0.07)
gold = lambda: mat("gold", "#f2c65c", 1, 0.18)
engraved = lambda: mat("engraved", "#f0c95e", 1, cut=True)
mirror = lambda: mat("mirror", "#f4cf66", 1, 0.045)
black = lambda: mat("black", "#0a090e", 0, 0.16, coat=1)
violet = lambda: mat("violet", "#641c9c", 0, 0.24, coat=1)
ivory = lambda: mat("ivory", "#ece4d3", 0, 0.28, coat=0.6)
red = lambda: mat("red", "#a10f1c", 0, 0.24, coat=1)
paper = lambda: mat("paper", "#f1eee7", 0, 0.5)
ink = lambda: mat("ink", "#0b0a10", 0, 0.4)
crimson = lambda: mat("crimson", "#b30f1c", 0, 0.38)
wood = lambda: mat("wood", "#3a1a0c", 0, 0.2, coat=1, mix="#5b2c14", scale=2.4, stretch=(1, 1, 5))
ash = lambda: mat("ash", "#b98249", 0, 0.42, coat=0.3, bump=0.1, mix="#8a5628", scale=3, stretch=(9, 0.7, 9))  # fmt: skip
green = lambda: mat("green", "#0c5a37", 0, 0.3, coat=0.6)
stone = lambda: mat("stone", "#5d5a68", 0, 0.8, bump=0.7, scale=9, mix="#3c3a46")


# --------------------------------------------------------------------- shapes
def link(name, data, at=(0, 0, 0), rot=(0, 0, 0)):
    o = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(o)
    o.location, o.rotation_euler = at, rot
    return o


def done(o, m, bevel=0, seg=4, crease=35):
    """Give an object its surface, soften its edges, and shade it smooth
    everywhere but across a real corner."""
    if m:
        o.data.materials.clear()
        o.data.materials.append(m)
    o.data.shade_smooth()
    o.data.set_sharp_from_angle(angle=D(crease))
    if bevel:
        b = o.modifiers.new("b", "BEVEL")
        b.width, b.segments, b.limit_method, b.angle_limit = bevel, seg, "ANGLE", D(35)
        w = o.modifiers.new("w", "WEIGHTED_NORMAL")
        w.keep_sharp = True
        for e in o.data.edges:
            e.use_edge_sharp = False
    return o


def shape(name, verts, faces, m, at=(0, 0, 0), rot=(0, 0, 0), bevel=0, crease=35):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    me.update()
    return done(link(name, me, at, rot), m, bevel, 3, crease)


def cube(size, at=(0, 0, 0), m=None, bevel=0.03, rot=(0, 0, 0), seg=5):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.object
    o.data.transform(Matrix.Diagonal((*size, 1)))
    o.location, o.rotation_euler = at, rot
    return done(o, m, bevel, seg)


def cyl(r, h, at=(0, 0, 0), m=None, bevel=0.02, rot=(0, 0, 0), n=128, r2=None):
    bpy.ops.mesh.primitive_cone_add(
        vertices=n, radius1=r, radius2=r if r2 is None else r2, depth=h, location=at, rotation=rot
    )
    return done(bpy.context.object, m, bevel)


def ball(r, at=(0, 0, 0), m=None, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(
        radius=r, location=at, rotation=rot, segments=96, ring_count=48
    )
    return done(bpy.context.object, m)


def ring(R, r, at=(0, 0, 0), m=None, rot=(0, 0, 0), scale=(1, 1, 1)):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=R, minor_radius=r, location=at, rotation=rot,
        major_segments=160, minor_segments=32,
    )  # fmt: skip
    o = bpy.context.object
    o.scale = scale
    return done(o, m)


def curve(points, per=12):
    """The points of a smooth line through these ones."""
    p = [np.array(q, float) for q in (points[0], *points, points[-1])]
    out = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        for t in np.linspace(0, 1, per, endpoint=False):
            out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t
                              + (3 * b - a - 3 * c + d) * t**3))  # fmt: skip
    return [*out, p[-1]]


def lathe(points, m, at=(0, 0, 0), smooth=True, n=160, bands=(), relief=None, crease=35):
    """Turn a profile of (radius, height) round Z. ``bands`` are (from, to, material)
    by height; ``relief`` is (radius, height, angle) to how far the surface stands out."""
    pts = curve(points) if smooth else points
    a = np.arange(n) * TAU / n
    verts = []
    for r, z in pts:
        rr = np.full(n, max(0, r)) + (relief(r, z, a) if relief else 0)
        verts += zip(rr * np.cos(a), rr * np.sin(a), np.full(n, z))
    faces = [
        (i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k)
        for i in range(len(pts) - 1)
        for k in range(n)
    ]
    o = shape("lathe", verts, faces, m, at, crease=crease)
    for low, high, other in bands:
        o.data.materials.append(other)
        for i in range(len(pts) - 1):
            if low <= (pts[i][1] + pts[i + 1][1]) / 2 <= high:
                for k in range(n):
                    o.data.polygons[i * n + k].material_index = len(o.data.materials) - 1
    return o


def sweep(path, profile, m, n=120, at=(0, 0, 0), rot=(0, 0, 0), crease=35):
    """Draw a cross-section along a line. ``path`` is s in 0..1 to (x, y) and
    ``profile`` is s to its points: across the line, and up in z."""
    verts, k = [], len(profile(0))
    for i in range(n + 1):
        s = 0.5 - 0.5 * math.cos(math.pi * i / n)  # Closest together at the ends.
        here = Vector(path(s))
        along = (Vector(path(min(1, s + 1e-3))) - Vector(path(max(0, s - 1e-3)))).normalized()
        verts += [(here.x - along.y * u, here.y + along.x * u, v) for u, v in profile(s)]
    faces = [
        (i * k + j, i * k + (j + 1) % k, (i + 1) * k + (j + 1) % k, (i + 1) * k + j)
        for i in range(n)
        for j in range(k)
    ]
    faces += [tuple(range(k))[::-1], tuple(range(n * k, n * k + k))]
    return shape("sweep", verts, faces, m, at, rot, crease=crease)


def oval(a, b, n=32):
    return [(a * math.cos(t), b * math.sin(t)) for t in (TAU * i / n for i in range(n))]


def bar(a, b, c=0.3):
    """A cross-section a wide and b tall with its corners cut."""
    k = min(a, b) * c
    return [(-a + k, -b), (a - k, -b), (a, -b + k), (a, b - k), (a - k, b), (-a + k, b),
            (-a, b - k), (-a, -b + k)]  # fmt: skip


def slab(outline, depth, m, at=(0, 0, 0), rot=(0, 0, 0), bevel=0.01):
    n = len(outline)
    v = [(x, y, 0) for x, y in outline] + [(x, y, depth) for x, y in outline]
    f = [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
    f += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    return shape("slab", v, f, m, at, rot, bevel)


def tube(points, r, m, at=(0, 0, 0), rot=(0, 0, 0), cyclic=False):
    c = bpy.data.curves.new("tube", "CURVE")
    c.dimensions, c.bevel_depth, c.bevel_resolution, c.use_fill_caps = "3D", r, 12, True
    s = c.splines.new("BEZIER")
    s.bezier_points.add(len(points) - 1)
    for p, q in zip(s.bezier_points, points):
        p.co = q
        p.handle_left_type = p.handle_right_type = "AUTO"
    s.use_cyclic_u, s.resolution_u = cyclic, 32
    c.materials.append(m)
    return link("tube", c, at, rot)


def rounded(w, h, r, n=10):
    return [
        (sx * (w / 2 - r) + r * math.cos(a), sy * (h / 2 - r) + r * math.sin(a))
        for sx, sy, s in ((1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270))
        for a in (D(s + 90 * i / n) for i in range(n + 1))
    ]


def chisel(r, seed, m, cuts=22, at=(0, 0, 0), size=(1, 1, 1), lumps=0.05):
    """A stone: a ball with flats knocked off it, their edges worn."""
    rnd = random.Random(seed)
    flats = []
    for i in range(cuts):
        z = 1 - (i + 0.5) * 2 / cuts
        a = i * 2.39996 + rnd.uniform(-0.4, 0.4)
        s = math.sqrt(1 - z * z)
        flats.append((s * math.cos(a), s * math.sin(a), z, rnd.uniform(0.74, 1)))
    flats = np.array(flats)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6, radius=1, location=at)
    o = bpy.context.object
    v = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", v)
    v = v.reshape(-1, 3)
    reach = flats[:, 3] / np.maximum(0.05, v @ flats[:, :3].T)
    k = 34
    away = -np.log(np.exp(-k * np.minimum(reach, 3)).sum(1)) / k
    away += lumps * 0.4 * np.sin(v[:, 0] * 9 + seed) * np.sin(v[:, 1] * 8) * np.sin(v[:, 2] * 7)
    o.data.vertices.foreach_set("co", (v * away[:, None] * r * np.array(size)).ravel())
    o.data.update()
    return done(o, m, crease=180)


def carve(o, cutters):
    """Cut these shapes out of an object, leaving the cut in the cutter's surface."""
    for c in cutters:
        b = o.modifiers.new("cut", "BOOLEAN")
        b.operation, b.object, b.solver, b.material_mode = "DIFFERENCE", c, "EXACT", "TRANSFER"
        c.hide_render = True
        c.parent = o
    # The flats keep their own shading right up to the cut.
    o.modifiers.new("w", "WEIGHTED_NORMAL").weight = 100
    return o


# -------------------------------------------------------- lettering and relief
def text(body, size, at, m, rot=(0, 0, 0), font=SERIF, depth=0):
    c = bpy.data.curves.new("text", "FONT")
    c.body, c.size, c.font = str(body), size, bpy.data.fonts.load(font, check_existing=True)
    c.align_x = c.align_y = "CENTER"
    c.extrude, c.bevel_depth = depth, depth * 0.25
    c.materials.append(m)
    return link("text", c, at, rot)


def letters(body, size, font=BRAND, swell=0):
    """A word as a flat mesh, for stick() to bend or edges() to trace."""
    o = text(body, size, (0, 0, 0), ink(), font=font)
    o.data.resolution_u, o.data.offset = 6, swell
    me = bpy.data.meshes.new_from_object(o.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(o)
    return me


def stick(me, m, onto, step=0.06):
    """Lay a flat mesh onto a curved surface: ``onto`` is (x, y) to a point on it."""
    b = bmesh.new()
    b.from_mesh(me)
    for axis in (0, 1):
        spread = [v.co[axis] for v in b.verts]
        for c in np.arange(min(spread) + step, max(spread), step):
            no = Vector((axis == 0, axis == 1, 0))
            bmesh.ops.bisect_plane(b, geom=[*b.verts, *b.edges, *b.faces], plane_co=no * c,
                                   plane_no=no)  # fmt: skip
    for v in b.verts:
        v.co = onto(v.co.x, v.co.y)
    out = bpy.data.meshes.new("stuck")
    b.to_mesh(out)
    b.free()
    return done(link("stuck", out), m, crease=180)


def disc(r):
    b = bmesh.new()
    bmesh.ops.create_circle(b, cap_ends=True, radius=r, segments=96)
    me = bpy.data.meshes.new("disc")
    b.to_mesh(me)
    b.free()
    return me


def edges(me):
    """The outline of a flat mesh, as pairs of points."""
    seen = {}
    for p in me.polygons:
        for e in p.edge_keys:
            seen[e] = seen.get(e, 0) + 1
    v = me.vertices
    return np.array([[v[a].co[:2], v[b].co[:2]] for (a, b), n in seen.items() if n == 1])


def outline(points):
    p = np.array(points, float)
    return np.stack([p, np.roll(p, -1, 0)], 1)


def inside(E, x, y, reach=0.2):
    """How far each point is inside an outline; less than nothing is outside it."""
    d = np.full(x.shape, -reach)
    lo, hi = E.min((0, 1)) - reach, E.max((0, 1)) + reach
    near = (x > lo[0]) & (x < hi[0]) & (y > lo[1]) & (y < hi[1])
    px, py = x[near], y[near]
    best, odd = np.full(px.shape, 9.0), np.zeros(px.shape, bool)
    for (ax, ay), (bx, by) in E:
        ex, ey = bx - ax, by - ay
        t = np.clip(((px - ax) * ex + (py - ay) * ey) / (ex * ex + ey * ey + 1e-12), 0, 1)
        best = np.minimum(best, np.hypot(px - ax - t * ex, py - ay - t * ey))
        cross = (ay > py) != (by > py)
        with np.errstate(divide="ignore", invalid="ignore"):
            odd ^= cross & (px < ax + (py - ay) * ex / (ey if ey else 1e-12))
    d[near] = np.where(odd, best, -best)
    return d


#: For a coin that is only ever seen small.
PLAIN = {"front": (), "back": ()}

#: The logo's winged F, traced from the artwork and without its piles of money.
#: The foot of the F is hidden behind them there, and drawn in here. Each shape is
#: a loop of runs; a run is a smooth line through its points, and runs meet at corners.
BACKING = [
    [(113, 130), (180, 250), (260, 345), (350, 425), (480, 500), (600, 545), (700, 580), (780, 640), (833, 716)],
    [(833, 716), (832, 640), (805, 575), (750, 512)],
    [(750, 512), (1480, 468), (1660, 440), (1822, 393)],
    [(1822, 393), (1808, 520), (1755, 650), (1680, 755), (1610, 812), (1594, 836)],
    [(1594, 836), (1600, 843)],
    [(1600, 843), (1562, 1050), (1500, 1185), (1400, 1278)],
    [(1400, 1278), (1068, 1292)],
    [(1068, 1292), (962, 1800)],
    [(962, 1800), (578, 1862)],
    [(578, 1862), (708, 1250), (724, 1160), (690, 1100), (600, 1072), (500, 1062), (400, 1015), (335, 945), (285, 860),
     (200, 780), (130, 670), (104, 560), (103, 480)],
    [(103, 480), (148, 520)],
    [(148, 520), (108, 400), (88, 280), (92, 200), (113, 130)],
]  # fmt: skip
LETTER = [
    [(858, 562), (1480, 524), (1600, 510), (1712, 485)],
    [(1712, 485), (1692, 570), (1650, 645), (1585, 705), (1500, 735)],
    [(1500, 735), (1108, 758)],
    [(1108, 758), (1058, 996)],
    [(1058, 996), (1460, 973)],
    [(1460, 973), (1440, 1060), (1385, 1135), (1300, 1185), (1220, 1196)],
    [(1220, 1196), (1015, 1206)],
    [(1015, 1206), (898, 1742)],
    [(898, 1742), (645, 1790)],
    [(645, 1790), (862, 790), (882, 690), (880, 620), (858, 562)],
]
FEATHERS = [
    [
        [(143, 280), (200, 360), (290, 455), (400, 527), (520, 580), (640, 620), (730, 672), (790, 755), (808, 840), (802, 920), (783, 1002)],
        [(783, 1002), (774, 880), (735, 780), (660, 705), (540, 650), (430, 600), (320, 532), (235, 455), (175, 375), (143, 280)],
    ],
    [
        [(155, 368), (225, 478), (310, 556), (420, 622), (530, 672), (595, 722), (645, 805)],
        [(645, 805), (570, 747), (480, 703), (380, 657), (280, 594), (205, 507), (168, 430), (155, 368)],
    ],
    [
        [(163, 585), (230, 638), (320, 688), (430, 724), (530, 755), (600, 800), (650, 860)],
        [(650, 860), (570, 822), (460, 793), (350, 755), (260, 700), (200, 640), (163, 585)],
    ],
    [
        [(180, 640), (235, 706), (310, 772), (410, 822), (520, 849), (610, 877), (682, 932)],
        [(682, 932), (610, 898), (520, 880), (400, 858), (300, 803), (225, 727), (180, 640)],
    ],
    [
        [(357, 893), (420, 922), (500, 938), (590, 949), (650, 965), (690, 990)],
        [(690, 990), (600, 972), (500, 963), (420, 945), (357, 893)],
    ],
    [
        [(372, 922), (430, 958), (490, 983), (560, 990), (640, 1001), (700, 1033), (752, 1095)],
        [(752, 1095), (690, 1052), (600, 1024), (510, 1014), (430, 980), (372, 922)],
    ],
]  # fmt: skip


def trace(runs, size=1):
    """One of those shapes as an outline, the whole mark ``size`` across."""
    out = []
    for run in runs:
        out += [tuple(p) for p in curve(run, 6)[:-1]] if len(run) > 2 else run[:1]
    return [((x - 955) / 1735 * size, (997 - y) / 1735 * size) for x, y in out]


#: The cut of the F that lies in shadow, for where it is printed and not struck.
SHADE = [
    [(1012, 660), (1500, 626), (1600, 590), (1672, 525)],
    [(1672, 525), (1645, 625), (1575, 692), (1500, 712)],
    [(1500, 712), (1085, 735)],
    [(1085, 735), (1035, 1008)],
    [(1035, 1008), (920, 1095)],
    [(920, 1095), (1012, 660)],
]


def inks(size):
    """The mark in its own colours, from the bottom up: each outline, its colour, its height."""
    ink_, dusk = mat("gilt", "#f0b440", 0, 0.32, coat=0.5), mat("dusk", "#9a5d14", 0, 0.32, coat=0.5)
    plate = mat("plate", "#4b1378", 0, 0.32, coat=0.6)
    parts = ((BACKING, plate, 0), (LETTER, ink_, 0.0015), (SHADE, dusk, 0.0025), *((f, ink_, 0.0015) for f in FEATHERS))
    return [(trace(runs, size), m, up) for runs, m, up in parts]


def print_mark(size, z, flip=False):
    """The mark laid flat at a height; ``flip`` faces it down."""
    parts = [slab(line, 0.0015, m, (0, 0, up), bevel=0) for line, m, up in inks(size)]
    return group(parts, (0, 0, z), (0, math.pi if flip else 0, 0))


def press(d, high, soft):
    """What a die leaves: a flat top, sloped sides, and the metal round it drawn down."""
    t = np.clip(d / soft + 0.5, 0, 1)
    return high * (t * t * (3 - 2 * t) - 0.13 * np.exp(-((d / (soft * 2.2)) ** 2)))


def skyline(x, y):
    """The city, for the other side of the coin: its towers, and the water below."""
    h = np.zeros(x.shape)
    towers = [(-0.5, 0.13, 0.12), (-0.36, 0.13, 0.36), (-0.21, 0.13, 0.2), (-0.06, 0.15, 0.56),
              (0.1, 0.13, 0.3), (0.25, 0.14, 0.44), (0.4, 0.12, 0.16), (0.52, 0.1, 0.05)]  # fmt: skip
    for cx, w, top in towers:
        box = outline([(cx - w / 2, -0.26), (cx + w / 2, -0.26), (cx + w / 2, top), (cx - w / 2, top)])
        h = np.maximum(h, press(inside(box, x, y), 0.045, 0.02))
        lit = (np.abs(x - cx) < w * 0.32) & (y < top - 0.05) & (y > -0.2)
        h -= lit * 0.012 * (np.sin((x - cx) * TAU / (w * 0.32)) > 0) * (np.sin(y * TAU / 0.07) > 0)
    for i, y0 in enumerate((-0.34, -0.41, -0.48)):
        w = 0.52 - i * 0.1
        wave = outline([(-w, y0 - 0.014), (w, y0 - 0.014), (w, y0 + 0.014), (-w, y0 + 0.014)])
        h = np.maximum(h, press(inside(wave, x, y), 0.025, 0.02))
    return h


def around(word, r, size, bottom=False):
    """A word round the rim, each letter standing on the circle."""
    out, shapes = [], [edges(letters(c, size, SANS)) if c != " " else None for c in word]
    wide = [size * 0.3 if E is None else np.ptp(E[..., 0]) for E in shapes]
    gap = size * 0.36
    left = -(sum(wide) + gap * (len(word) - 1)) / 2
    for E, w in zip(shapes, wide):
        a = (left + w / 2) / r * (1 if bottom else -1) + (-math.pi / 2 if bottom else math.pi / 2)
        left += w + gap
        if E is None:
            continue
        E = E - [(E[..., 0].min() + E[..., 0].max()) / 2, 0]
        t = a + (math.pi / 2 if bottom else -math.pi / 2)
        turn = np.array([[math.cos(t), math.sin(t)], [-math.sin(t), math.cos(t)]])
        out.append(E @ turn + np.array([math.cos(a) * r, math.sin(a) * r]))
    return out


def flute(u):
    """Facets: two flat faces meeting at an edge, over and over, one to a unit of u."""
    return 2 * np.abs(2 * (u % 1) - 1) - 1


def engrave(x, y, size, fine=True):
    """The mark carved into a bevelled plaque. Every stroke and feather is a V, two
    flat mirrors falling to a knife edge, as crisp as the bezel of a good watch.
    Returns the height, where the plaque is, and where it is cut."""
    d = inside(outline(trace(BACKING, size)), x, y)
    h, plaque = 0.046 * np.clip(d / 0.024, 0, 1), d > 0
    cut = np.zeros(x.shape, bool)
    for shape in (LETTER, *FEATHERS):
        d = inside(outline(trace(shape, size)), x, y)
        h -= (0.6 if fine or shape is LETTER else 0.3) * np.maximum(d, 0)
        cut |= d > 0
    return h, plaque, cut


def star(r, at):
    x, y = at
    return outline([(x + (r if k % 2 == 0 else r * 0.38) * math.cos(k * math.pi / 4),
                     y + (r if k % 2 == 0 else r * 0.38) * math.sin(k * math.pi / 4)) for k in range(8)])  # fmt: skip


def coin_face(x, y, r, a, tails, words):
    """The height of a face, and how polished it is there. A coin with no words is one
    that is only ever seen small, so it has nothing on it that would be a pixel wide."""
    # Broad rays, each two flat faces meeting at an edge. Anything finer than this, waves
    # or a rope round the rim, breaks into moire when the picture is drawn small.
    h = 0.012 + 0.06 * r * TAU / 24 * flute(a * 24 / TAU) / 2
    polish = np.full(x.shape, 0.3)
    if tails:
        city = skyline(x * 0.92, y * 0.92 + 0.03) * 1.3
        h = np.where(city > 0.004, 0.012 + city, h)
        polish[city > 0.004] = 0.1
    else:
        mark, plaque, cut = engrave(x - 0.012, y + 0.02, 1.12 if words else 1.2, bool(words))
        h = np.where(plaque, 0.01 + mark, h)
        polish = np.where(plaque, np.where(cut, 0.02, 0.27), polish)
    # A ring, and the band the words stand on.
    at, wide = (0.768, 0.014) if words else (0.84, 0.024)
    band = r > at
    h, polish = np.where(band, 0.004, h), np.where(band, 0.42, polish)
    t = np.sqrt(np.clip(1 - ((r - at) / wide) ** 2, 0, 1))
    # It starts above the rays, or they would cut its edge into a wave.
    h = np.where(t > 0, np.where(band, 0.004 + 0.036 * t, 0.022 + 0.018 * t), h)
    polish = np.where(t > 0, 0.1, polish)
    marks = [e for w in words for e in w]
    if words:
        marks += [star(0.042, (side * 0.848, 0)) for side in (-1, 1)]
    for E in marks:
        d = inside(E, x, y, 0.06)
        h += 0.022 * np.clip(d / 0.009 + 0.5, 0, 1)
        polish = np.where(d > -0.002, 0.07, polish)
    return h, polish


def edge(m, reeds):
    """A coin's rim, one broad polished round, and the reeds down its side if it has any."""
    lip = [(0.905, 0.03), (0.918, 0.085), (0.945, 0.112), (0.975, 0.112), (0.997, 0.095), (1.004, 0.066)]
    if not reeds:
        # In one piece and a little softer: a seam or a sharp glint would be a broken line.
        soft = mat("rim", "#f3c251", 1, 0.32)
        return [lathe([*lip, *((r, -z) for r, z in lip[::-1])], soft, n=256, crease=80)]
    k, verts = 2 * reeds, []
    for z in (0.066, -0.066):
        for j in range(k):
            r, a = 1 - 0.02 * (j % 2), j * TAU / k
            verts.append((r * math.cos(a), r * math.sin(a), z))
    side = shape("reeds", verts, [(j, k + j, k + (j + 1) % k, (j + 1) % k) for j in range(k)], m)
    side.data.shade_flat()
    lip.append((0.98, 0.06))
    return [side, lathe(lip, m, n=256, crease=60), lathe([(r, -z) for r, z in lip][::-1], m, n=256, crease=60)]


def coin_mesh(front=("FLYCONOMY", "ONE FLYXCOIN"), back=("FLYCONOMY", "ONE FLYXCOIN"), reeds=0):
    """A struck coin of radius 1: relief on both faces, inside a rim with a reeded side. Every
    coin in a scene is this one mesh."""
    if "coin" in bpy.data.meshes:
        return bpy.data.meshes["coin"]
    n, rings = (1200, 340) if QUICK else (2880, 860)
    a = np.arange(n) * TAU / n
    rad = np.linspace(0.0005, 0.945, rings)
    A, R = np.meshgrid(a, rad)
    X, Y = R * np.cos(A), R * np.sin(A)
    verts, raised = [], []

    def face(tails, words, side):
        words = words and [around(words[0], 0.848, 0.105), around(words[1], 0.848, 0.105, True)]
        h, up = coin_face(X, Y, R, A, tails, words)
        verts.append(np.stack([X * side, Y, side * (0.045 + h)], -1).reshape(-1, 3))
        raised.append(up.ravel())

    face(False, front, 1)
    face(True, back, -1)
    keep = raised
    # The far face is mirrored in x, so walk it backwards to keep the rows in step.
    far = verts.pop().reshape(rings, n, 3)[::-1]
    up = keep.pop().reshape(rings, n)[::-1]
    order = (n // 2 - np.arange(n)) % n
    verts.append(far[:, order].reshape(-1, 3))
    keep.append(up[:, order].ravel())
    v = np.concatenate(verts)
    rows = len(v) // n
    i, j = np.meshgrid(np.arange(rows - 1), np.arange(n), indexing="ij")
    q = np.stack([i * n + j, (i + 1) * n + j, (i + 1) * n + (j + 1) % n, i * n + (j + 1) % n], -1)
    me = bpy.data.meshes.new("coin")
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", v.ravel())
    me.loops.add(q.size)
    me.loops.foreach_set("vertex_index", q.ravel())
    me.polygons.add(q.size // 4)
    me.polygons.foreach_set("loop_start", np.arange(0, q.size, 4))
    me.update(calc_edges=True)
    me.validate()
    me.attributes.new("polish", "FLOAT", "POINT").data.foreach_set("value", np.concatenate(keep))
    me.materials.append(engraved())
    # Flat faces, finer than a pixel, keep every edge as sharp as it was cut.
    me.shade_flat()
    for i, o in enumerate(edge(mirror(), reeds)):
        o.data.name = f"coin part {i}"
        o.hide_render = True
    RIM[:] = [o for o in bpy.data.objects if o.data and o.data.name.startswith("coin part")]
    return me


RIM = []


def coin(at, rot=(0, 0, 0), s=1, **words):
    parts = [link("coin", coin_mesh(**words))]
    for b in RIM:
        o = b.copy()  # Shares the mesh, and brings the rounding of its edges.
        o.hide_render = False
        bpy.context.collection.objects.link(o)
        parts.append(o)
    return group(parts, at, rot, s)


# ------------------------------------------------------------------- movement
MOVES = []


def move(target, attr, f):
    """Let ``f`` say where something is at each time from 0 to 1. A place or a
    turn is added to where the scene put it; anything else is the value itself."""
    base = getattr(target, attr)
    if attr in ("location", "rotation_euler"):
        rest = Vector(base)
        MOVES.append((target, attr, lambda t: rest + Vector(f(t))))
    else:
        MOVES.append((target, attr, f))


def ease(t, a, b):
    t = min(1, max(0, (t - a) / (b - a)))
    return t * t * t * (t * (6 * t - 15) + 10)


def quick(t, a, b):
    """Off at once and slow to settle, for what answers a pointer."""
    t = 1 - (1 - min(1, max(0, (t - a) / (b - a)))) ** 1.7
    return t * t * (3 - 2 * t)


def there_and_back(t, a, b, c, d):
    return ease(t, a, b) - ease(t, c, d)


def hop(t, a, b):
    t = (t - a) / (b - a)
    return 4 * t * (1 - t) if 0 < t < 1 else 0


def land(t, a, b, high):
    """A throw from a to b that bounces twice, lower each time."""
    n = (b - a) * 0.45
    return high * (hop(t, a, b) + 0.12 * hop(t, b, b + n) + 0.02 * hop(t, b + n, b + n * 1.5))


def group(parts, at=(0, 0, 0), rot=(0, 0, 0), scale=1):
    e = link("group", None, at, rot)
    for p in parts:
        if p.parent is None:
            p.parent = e
    e.scale = (scale,) * 3
    return e


def new(make):
    before = set(bpy.data.objects)
    make()
    return [o for o in bpy.data.objects if o not in before]


# ----------------------------------------------------------- shared pieces
def card(face, suit, colour, at, rot):
    """A playing card lying face up, with its back printed too."""
    z = 0.0095
    parts = [slab(rounded(1.26, 1.76, 0.1), 0.016, paper(), (0, 0, -0.008), bevel=0.003)]
    if face == "K":
        parts += [
            text("♚", 1.35, (0, 0.1, z), colour, font=SYMBOL),
            frame(0.74, 1.3, 0.05, 0.006, colour, z),
        ]
    else:
        parts.append(text(suit, 1.6, (0, 0.05, z), colour, font=SYMBOL))
    for s in (1, -1):
        r = (0, 0, 0 if s > 0 else math.pi)
        parts += [
            text(face, 0.27, (-0.5 * s, 0.7 * s, z), colour, r),
            text(suit, 0.27, (-0.5 * s, 0.48 * s, z), colour, r, SYMBOL),
        ]
    lattice = "\n".join(["♦♦♦♦♦♦♦"] * 11)
    pattern = text(lattice, 0.155, (0, 0.02, -z - 0.002), mat("print", "#a55be0", 0, 0.4), (0, math.pi, 0), SYMBOL)
    pattern.data.space_line = 0.62
    parts += [
        slab(rounded(1.12, 1.62, 0.06), 0.002, violet(), (0, 0, -0.0105), bevel=0),
        frame(1.04, 1.54, 0.04, 0.008, gold(), -z - 0.002),
        pattern,
        cyl(0.4, 0.004, (0, 0, -z - 0.002), paper(), 0),
        print_mark(0.56, -z - 0.0045, True),
    ]
    return group(parts, at, rot)


def frame(w, h, r, thick, m, z=0):
    return tube([(x, y, z) for x, y in rounded(w, h, r, 3)], thick, m, cyclic=True)


CHIP = [(0, 0.05), (0.4, 0.05), (0.405, 0.056), (0.435, 0.056), (0.44, 0.062), (0.56, 0.062),
        (0.585, 0.055), (0.6, 0.038)]  # fmt: skip


def chip(color, at, turn=0):
    """A casino chip. The stripes are the same clay as the edge they run round."""
    if "chip" + color not in bpy.data.meshes:
        clay = mat("clay" + color, color, 0, 0.42, bump=0.06, scale=70)
        pale = mat("pale" + color, "#ece4d3" if color != "#ece4d3" else "#641c9c", 0, 0.42, bump=0.06, scale=70)
        n = 240
        points = [*CHIP, *((r, -z) for r, z in CHIP[::-1])]
        o = lathe(points, clay, smooth=False, n=n)
        o.data.materials.append(pale)
        o.data.materials.append(gold())
        o.data.materials.append(mat("inlay", "#ece4d3", 0, 0.4))
        for i, ((r, _), (r2, _)) in enumerate(zip(points, points[1:])):
            for k in range(n):
                stripe = (k % 40) < 14
                q = o.data.polygons[i * n + k]
                if (r + r2) / 2 < 0.4:
                    q.material_index = 3
                elif (r + r2) / 2 < 0.437:
                    q.material_index = 2
                elif stripe:
                    q.material_index = 1
        o.data.name = "chip" + color
        bpy.data.objects.remove(o)
    parts = [link("chip", bpy.data.meshes["chip" + color])]
    parts.append(print_mark(0.58, 0.0502))
    return group(parts, at, (0, 0, turn))


def die(m, pip, at, rot):
    """A die with its pips drilled, not painted."""
    b = cube((1, 1, 1), m=m, bevel=0.12, seg=8)
    o = 0.25
    spots = {
        1: [(0, 0)],
        2: [(-o, -o), (o, o)],
        3: [(-o, -o), (0, 0), (o, o)],
        4: [(-o, -o), (o, o), (-o, o), (o, -o)],
        5: [(-o, -o), (o, o), (-o, o), (o, -o), (0, 0)],
        6: [(-o, -o), (o, o), (-o, o), (o, -o), (-o, 0), (o, 0)],
    }
    e = 0.555
    drill = []
    for n, f in (
        (6, lambda a, b: (a, b, e)), (1, lambda a, b: (a, b, -e)), (2, lambda a, b: (a, -e, b)),
        (5, lambda a, b: (a, e, b)), (3, lambda a, b: (e, a, b)), (4, lambda a, b: (-e, a, b)),
    ):  # fmt: skip
        drill += [ball(0.115, f(a, c), pip) for a, c in spots[n]]
    bpy.ops.object.select_all(action="DESELECT")
    for q in drill:
        q.select_set(True)
    bpy.context.view_layer.objects.active = drill[0]
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    bpy.ops.object.join()
    b.modifiers.remove(b.modifiers["w"])
    carve(b, [bpy.context.object])
    return group([b], at, rot)


WHEEL = [0, 28, 9, 26, 30, 11, 7, 20, 32, 17, 5, 22, 34, 15, 3, 24, 36, 13, 1, "00", 27, 10, 25,
         29, 12, 8, 19, 31, 18, 6, 21, 33, 16, 4, 23, 35, 14, 2]  # fmt: skip


# ------------------------------------------------------------------- scenes
def dice():
    for m, at, yaw, start in (
        (black(), (-0.62, 0.18, 0.5), 28, 0.04), (red(), (0.92, -0.3, 0.5), -22, 0.14),
    ):  # fmt: skip
        d = die(m, ivory(), (0, 0, 0), (D(90) if m.name == "red" else 0, 0, 0))
        turn = group([d])
        g = group([turn], at, (0, 0, D(yaw)))
        end = start + 0.46
        move(g, "location", lambda t, a=start, b=end: (0, 0, land(t, a, b, 1.05)))
        move(turn, "rotation_euler", lambda t, a=start, b=end: (-TAU * ease(t, a - 0.04, b + 0.02), 0, 0))
    return (1.2, -6.3, 2.9), (0.16, 0, 0.78), 62, 4


def blackjack():
    card("A", "♠", ink(), (-0.52, 0.12, 0.02), (0, 0, D(14)))
    k = group([card("K", "♥", crimson(), (0, 0, 0), (0, 0, 0))], (0.42, -0.06, 0.05), (0, 0, D(-9)))
    move(k, "location", lambda t: (0, 0, 0.95 * there_and_back(t, 0, 0.42, 0.5, 1)))
    move(k, "rotation_euler", lambda t: (0, TAU * ease(t, 0.06, 0.94), 0))
    for i, c in enumerate(("#121118", "#a10f1c", "#121118", "#ece4d3")):
        chip(c, (1.72, 0.72, 0.062 + i * 0.125), (i - 3) * 0.7 + 0.12)
    return (0.55, -4.7, 4.5), (0.42, 0.02, 0.1), 52, 5


def roulette():
    lathe([(2.96, 0), (3.02, 0.2), (3.0, 0.4), (2.86, 0.47), (2.7, 0.43), (2.5, 0.31), (2.34, 0.2),
           (2.28, 0.17)], wood())  # fmt: skip
    lathe([(2.33, 0.17), (2.3, 0.235), (2.25, 0.235), (2.22, 0.17)], gold())
    for i in range(8):
        a = i * TAU / 8 + 0.2
        r = 2.58
        cube((0.3, 0.08, 0.05) if i % 2 else (0.09, 0.3, 0.05), (r * math.cos(a), r * math.sin(a), 0.36),
             gold(), 0.02, (0, D(-27), a), 3)  # fmt: skip
    parts = [
        lathe([(1.37, 0.1), (1.34, 0.17), (1.1, 0.24), (0.8, 0.31), (0.5, 0.42), (0.3, 0.55)], wood()),
        lathe([(1.4, 0.1), (1.39, 0.19), (1.35, 0.19), (1.34, 0.1)], gold()),
        lathe([(0.34, 0.5), (0.33, 0.6), (0.2, 0.68), (0.13, 0.8), (0.15, 0.9), (0.26, 0.98),
               (0.27, 1.06), (0.14, 1.14), (0.09, 1.22), (0.13, 1.3), (0.09, 1.38), (0, 1.4)], gold()),
    ]  # fmt: skip
    step = TAU / 38
    for i, n in enumerate(WHEEL):
        a = i * step
        m = green() if n in (0, "00") else (black() if i % 2 else red())
        arc = [-step / 2 + step * j / 6 for j in range(7)]
        for lo, hi, z, tilt in ((1.86, 2.23, 0.19, 0), (1.38, 1.86, 0.09, 0)):
            w = [(lo * math.cos(t), lo * math.sin(t)) for t in arc[::-1]]
            w += [(hi * math.cos(t), hi * math.sin(t)) for t in arc]
            parts.append(slab(w[::-1], 0.03, m, (0, 0, z), (0, 0, a), 0))
        b = a + step / 2
        parts += [
            cube((0.5, 0.014, 0.11), (math.cos(b) * 1.62, math.sin(b) * 1.62, 0.165), gold(), 0.005, (0, 0, b), 2),
            text(n, 0.19, (math.cos(a) * 2.05, math.sin(a) * 2.05, 0.2215), paper(), (0, 0, a - math.pi / 2), SANS),
        ]  # fmt: skip
    for q in range(4):
        a = q * math.pi / 2
        parts += [
            sweep(lambda s: (0.08 + s * 0.62, 0), lambda s: oval(0.05 - 0.018 * s, 0.05 - 0.018 * s, 20),
                  gold(), 20, (0, 0, 1.02), (0, 0, a)),
            ball(0.075, (0.72 * math.cos(a), 0.72 * math.sin(a), 1.02), gold()),
        ]  # fmt: skip
    wheel = group(parts, (0, 0, 0), (0, 0, 0.1))
    spin = lambda t: TAU * 0.6 * quick(t, 0, 1)
    move(wheel, "rotation_euler", lambda t: (0, 0, spin(t)))
    b = ball(0.082, (0, 0, 0), ivory())

    # It circles the rim against the wheel, then drops into the pocket it left.
    def run(t):
        a = -1.36 + spin(t) - 2 * TAU * quick(t, 0, 0.8)
        out = there_and_back(t, 0, 0.2, 0.5, 0.78)
        skip = 0.09 * hop(t, 0.74, 0.82) + 0.04 * hop(t, 0.82, 0.88)
        r = 1.7 + 0.8 * out
        return (r * math.cos(a), r * math.sin(a), 0.2 + 0.26 * out + skip)

    move(b, "location", run)
    return (1.5, -5.6, 3.7), (0.1, -0.42, 0.2), 47, 5


def mines():
    g = mine_ball()
    move(g, "rotation_euler", lambda t: (0, D(5) * math.sin(TAU * t), TAU * quick(t, 0, 1)))  # fmt: skip
    move(g, "location", lambda t: (0, 0, 0.14 * quick(t, 0, 0.8)))
    for i in range(7):
        z = 0.02 + i * 0.03
        ring(0.13, 0.042, (0.9 + i * 0.24, -0.5 - 0.06 * i, 0.13 - z * 0.2), dark(),
             (D(90 if i % 2 else 12), 0, D(-14)), (1.35, 1, 1))  # fmt: skip
    return (1.3, -7, 2.4), (0.05, 0, 1.5), 46, 4


def mine_ball(at=(0, 0, 1.72)):
    iron = mat("iron", "#23222c", 0.9, 0.42, bump=0.12, scale=16)
    parts = [ball(1.15, (0, 0, 0), iron)]
    tilt = Matrix.Rotation(D(14), 3, "X") @ Matrix.Rotation(D(8), 3, "Y")
    parts.append(
        lathe([(1.14, -0.09), (1.185, -0.08), (1.185, 0.08), (1.14, 0.09)], dark(), smooth=False)
    )
    parts[-1].rotation_euler = tilt.to_euler()
    for i in range(28):
        a = i * TAU / 28
        parts.append(ball(0.032, tilt @ Vector((1.185 * math.cos(a), 1.185 * math.sin(a), 0)), steel()))
    for i in range(22):
        z = 1 - (i + 0.5) * 2 / 22
        a = i * 2.39996
        v = Vector((math.cos(a) * math.sqrt(1 - z * z), math.sin(a) * math.sqrt(1 - z * z), z))
        if v.dot(tilt @ Vector((0.42, -0.86, 0.3)).normalized()) > 0.9:
            continue  # That is where the lamp goes.
        horn = lathe([(0.2, 0), (0.2, 0.03), (0.17, 0.055), (0.115, 0.065), (0.11, 0.09), (0.1, 0.1),
                      (0.088, 0.3), (0.07, 0.34), (0.035, 0.362), (0, 0.366)], dark(), smooth=False,
                     n=48, bands=[(0.085, 0.4, gold())])  # fmt: skip
        horn.location, horn.rotation_euler = v * 1.13, v.to_track_quat("Z", "Y").to_euler()
        parts.append(horn)
    lamp = mat("lamp", "#ff3b2e", 0, 0.2, coat=1, emit=1.2)
    v = tilt @ Vector((0.42, -0.86, 0.3)).normalized()
    q = v.to_track_quat("Z", "Y").to_euler()
    parts += [cyl(0.15, 0.08, v * 1.16, steel(), 0.02, q, 64), ball(0.1, v * 1.2, lamp)]
    s = lamp.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
    move(s, "default_value", lambda t: 1.2 + 9 * (hop(t, 0.05, 0.3) + hop(t, 0.35, 0.6) + ease(t, 0.65, 0.8)))  # fmt: skip
    return group(parts, at)


def slots():
    R, step = 1.35, 36
    strip = [("7", crimson(), BRAND, 1.02), ("♦", mat("gem", "#641c9c", 0, 0.3), SYMBOL, 0.95),
             ("BAR", ink(), BRAND, 0.36), ("♣", ink(), SYMBOL, 0.9), ("★", mat("star", "#c98412", 0, 0.35), SYMBOL, 0.85),
             ("♥", crimson(), SYMBOL, 0.95), ("♠", ink(), SYMBOL, 0.9), ("7", crimson(), BRAND, 1.02),
             ("♣", ink(), SYMBOL, 0.9), ("BAR", ink(), BRAND, 0.36)]  # fmt: skip
    for r, x in enumerate((-1.26, 0, 1.26)):
        parts = [cyl(R, 1.1, (0, 0, 0), paper(), 0.01, (0, D(90), 0), 256)]
        for k, (s, m, f, size) in enumerate(strip):
            a0 = D(k * step)
            for swell, lift, skin in ((0.035, 0.002, gold()), (0, 0.005, m)):
                if swell and s != "7":
                    continue
                parts.append(stick(letters(s, size, f, swell), skin, lambda u, v, a0=a0, b=R + lift: (
                    u, -math.cos(a0 + v / R) * b, math.sin(a0 + v / R) * b)))  # fmt: skip
        for e in (-0.53, 0.53):
            parts.append(ring(R, 0.014, (e, 0, 0), gold(), (0, D(90), 0)))
        g = group(parts, (x, 0.85, 1.4))
        stop = 0.52 + r * 0.19
        move(g, "rotation_euler", lambda t, r=r, b=stop: (
            TAU * (1 + r) * quick(t, 0, b) - D(5) * hop(t, b - 0.015, b + 0.09), 0, 0))  # fmt: skip
    face = cube((6.4, 0.3, 2.85), (0, -0.42, 1.4), violet(), 0.09)
    face.modifiers.remove(face.modifiers["w"])
    holes = [
        slab(rounded(1.08, 1.8, 0.16), 1, violet(), (x, 0.5, 0), (D(90), 0, 0), 0)
        for x in (-1.26, 0, 1.26)
    ]
    carve(face, holes)
    for x in (-1.26, 0, 1.26):
        o = frame(1.11, 1.83, 0.17, 0.045, gold())
        o.location, o.rotation_euler = (x, -0.57, 1.4), (D(90), 0, 0)
    for s in (-1, 1):
        tri = slab([(-0.09, -0.1), (0.1, 0), (-0.09, 0.1)], 0.04, gold(), (s * 1.99, -0.57, 1.4),
                   (D(90), 0, 0 if s < 0 else math.pi), 0.01)  # fmt: skip
        if s > 0:
            tri.rotation_euler = (D(90), D(180), 0)
            tri.location.y = -0.61
    tube([(-1.95, -0.5, 1.4), (0, -0.5, 1.4), (1.95, -0.5, 1.4)], 0.009, crimson())
    return (1.15, -6.4, 2.1), (0.04, 0, 1.3), 50, 5


def rocket():
    hull = mat("hull", "#dfe0ea", 0.15, 0.2, coat=1)
    o = [
        lathe(
            [(0.33, 0), (0.42, 0.35), (0.5, 0.9), (0.535, 1.6), (0.51, 2.4), (0.42, 3.05),
             (0.29, 3.55), (0.13, 3.95), (0.04, 4.1), (0, 4.12)],
            hull, bands=[(0, 0.16, dark()), (0.62, 0.84, violet()), (0.84, 0.87, gold()),
                         (0.59, 0.62, gold()), (3.12, 5, violet()), (3.08, 3.12, gold())],
        ),
        lathe([(0.27, 0.05), (0.19, -0.08), (0.2, -0.16), (0.27, -0.32), (0.31, -0.42), (0.28, -0.42),
               (0.2, -0.2), (0, -0.1)], dark()),
        cyl(0.034, 0.3, (0, 0, 4.2), gold(), 0.01, n=32),
    ]  # fmt: skip
    for i in range(3):
        a = i * TAU / 3 + D(98)  # One behind: end on, a fin is only a line.
        fin = curve([(0.36, 0.08), (0.62, -0.06), (0.98, -0.42)], 8) + curve(
            [(1.04, -0.36), (1.03, 0.1), (0.86, 0.62), (0.44, 1.32)], 8
        )
        o.append(slab(fin, 0.09, violet(), (0, 0, 0), (0, 0, 0), 0.034))
        o[-1].matrix_world = (
            Matrix.Rotation(a, 4, "Z") @ Matrix.Rotation(D(90), 4, "X") @ Matrix.Translation((0, 0, -0.035))
        )
        o[-1].matrix_basis = o[-1].matrix_world
    glass = mat("glass", "#ffcf6e", 0, 0.05, coat=1, emit=1.4)
    for z, r in ((2.3, 0.21), (1.6, 0.13)):
        y = {2.3: -0.5, 1.6: -0.525}[z]
        o += [ring(r, 0.05, (0, y, z), gold(), (D(90), 0, 0)), ball(r * 0.98, (0, y + 0.02, z), glass)]
        o[-1].scale = (1, 0.25, 1)
    return o


def fire():
    """A flame hanging down from the origin: thin at the edges, white inside."""
    m = bpy.data.materials.new("fire")
    m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    n.clear()
    out, add, clear, glow, face, co, sep, ramp, mul, pw = (
        n.new("ShaderNode" + k)
        for k in ("OutputMaterial", "AddShader", "BsdfTransparent", "Emission", "LayerWeight",
                  "TexCoord", "SeparateXYZ", "ValToRGB", "Math", "Math")
    )  # fmt: skip
    l.new(co.outputs["Generated"], sep.inputs[0])
    l.new(sep.outputs[2], ramp.inputs[0])
    stops = ((0, "#3a0f7a"), (0.4, "#ff6a1a"), (0.75, "#ffc04a"), (1, "#fff3d0"))
    while len(ramp.color_ramp.elements) < 4:
        ramp.color_ramp.elements.new(0.5)
    for e, (at, c) in zip(ramp.color_ramp.elements, stops):
        e.position, e.color = at, rgb(c)
    # Strong where the surface faces the camera, gone at its edges and its tip.
    face.inputs[0].default_value = 0.5
    pw.operation, mul.operation = "SUBTRACT", "MULTIPLY"
    pw.inputs[0].default_value = 1
    l.new(face.outputs["Facing"], pw.inputs[1])
    l.new(pw.outputs[0], mul.inputs[0])
    l.new(sep.outputs[2], mul.inputs[1])
    many = n.new("ShaderNodeMath")
    many.operation = "MULTIPLY"
    many.inputs[1].default_value = 16
    l.new(mul.outputs[0], many.inputs[0])
    l.new(ramp.outputs[0], glow.inputs[0])
    l.new(many.outputs[0], glow.inputs[1])
    l.new(clear.outputs[0], add.inputs[0])
    l.new(glow.outputs[0], add.inputs[1])
    l.new(add.outputs[0], out.inputs[0])
    return lathe([(0.2, 0), (0.3, -0.25), (0.31, -0.6), (0.21, -1.15), (0.08, -1.7), (0, -1.95)], m)


def launch():
    flame = fire()
    flame.location = (0, 0, -0.34)
    ship = group([*rocket(), flame], (0, 0, 0.98), (0, 0, D(-8)))
    ship.scale = (0.8, 0.8, 0.68)
    up = lambda t: ease(t, 0.06, 1)
    burn = lambda t: ease(t, 0, 0.14)
    shake = lambda t: burn(t) * (1 - up(t) * 0.7) * 0.012
    move(ship, "location", lambda t: (shake(t) * math.sin(t * 290), 0, 0.78 * up(t) + shake(t) * math.sin(t * 370)))  # fmt: skip
    move(ship, "rotation_euler", lambda t: (0, D(3.5) * math.sin(math.pi * t) * up(t), D(70) * up(t)))
    flicker = lambda t: 0.9 + 0.12 * math.sin(t * 310) + 0.08 * math.sin(t * 530)
    move(flame, "scale", lambda t: (0.02 + burn(t) * 0.95, 0.02 + burn(t) * 0.95, 0.02 + burn(t) * flicker(t)))  # fmt: skip
    lamp = bpy.data.lights.new("burn", "POINT")
    lamp.color, lamp.shadow_soft_size = (1, 0.5, 0.16), 0.25
    lamp.energy = 0
    glow = link("burn", lamp, (0, -0.1, 0.5))
    move(glow, "location", lambda t: (0, 0, 0.6 * up(t)))
    move(lamp, "energy", lambda t: 150 * burn(t) * flicker(t))
    # The pad: three arms that hold it up until it goes.
    lathe([(1.5, 0), (1.5, 0.1), (1.44, 0.15), (0.75, 0.15), (0.7, 0.1), (0, 0.1)], dark(), smooth=False)
    ring(1.2, 0.02, (0, 0, 0.155), mat("mark", "#f6c14b", 0, 0.4, emit=1.5))
    for i in range(3):
        a = i * TAU / 3 + D(90)
        cube((0.11, 0.14, 0.62), (0.68 * math.cos(a), 0.68 * math.sin(a), 0.44), steel(), 0.02, (0, D(-6), a))
    return (1.4, -8.8, 1.9), (0.05, 0, 2.06), 45, 6


def heist():
    seam = 0.0
    door = [
        lathe([(0, 0.3), (0.98, 0.3), (1.0, 0.28), (1.0, 0.2), (1.02, 0.18), (1.42, 0.18), (1.44, 0.16),
               (1.44, 0.1), (1.46, 0.08), (1.86, 0.08), (1.9, 0.04), (1.9, -0.4), (1.78, -0.62), (0, -0.62)],
              spun(), smooth=False, n=256),
        ring(1.23, 0.012, (0, 0, 0.18), gold()),
        lathe([(0.42, 0.3), (0.42, 0.36), (0.38, 0.4), (0.2, 0.4)], dark(), smooth=False),
    ]  # fmt: skip
    for i in range(24):
        a = (i + 0.5) * TAU / 24
        door.append(cyl(0.05, 0.05, (1.67 * math.cos(a), 1.67 * math.sin(a), 0.1), chrome(), 0.014, n=6))
    turn = lambda t: quick(t, 0, 0.62)
    for i in range(8):
        a = (i + 0.5) * TAU / 8
        u = Vector((math.cos(a), math.sin(a), 0))
        door.append(cube((0.2, 0.3, 0.16), u * 1.2 + Vector((0, 0, 0.24)), dark(), 0.03, (0, 0, a)))
        bolt = group([cyl(0.062, 0.78, (0, 0, 0), chrome(), 0.02, (0, D(90), 0), 64)],
                     u * 1.42 + Vector((0, 0, 0.25)), (0, 0, a))  # fmt: skip
        door.append(bolt)
        move(bolt, "location", lambda t, u=u: tuple(-0.3 * ease(t, 0.2, 0.5) * u))
    grip = [(0.034, 0.5), (0.045, 0.56), (0.052, 0.9), (0.06, 1.02), (0.05, 1.1), (0, 1.12)]
    wheel = [
        ring(0.7, 0.05, (0, 0, 0), chrome()),
        lathe([(0.2, -0.3), (0.2, 0.02), (0.27, 0.04), (0.27, 0.1), (0.24, 0.13), (0, 0.13)], gold(), smooth=False),
        coin((0, 0, 0.12), s=0.29, **PLAIN),
    ]  # fmt: skip
    for i in range(5):
        a = i * TAU / 5 + math.pi / 2
        q = Vector((math.cos(a), math.sin(a), 0)).to_track_quat("Z", "Y").to_euler()
        wheel += [
            cyl(0.036, 0.6, (0.4 * math.cos(a), 0.4 * math.sin(a), 0), chrome(), 0.005, q, 48),
            lathe(grip, black(), n=48),
        ]
        wheel[-1].rotation_euler = q
        wheel[-1].location = (0.22 * math.cos(a), 0.22 * math.sin(a), 0)
    w = group(wheel, (0, 0, 0.66))
    move(w, "rotation_euler", lambda t: (0, 0, -TAU * 1.0 * turn(t)))
    door.append(w)
    # It hangs from its left edge, and comes open far enough to see the gold.
    leaf = group(door, (2.02, 0, 0))
    hinge = group([leaf], (-2.02, 0, 0))
    move(hinge, "rotation_euler", lambda t: (0, -D(27) * quick(t, 0.42, 1), 0))
    wall = mat("wall", "#26232f", 0.5, 0.42, bump=0.08, scale=5)
    rest = [
        hinge,
        lathe([(1.93, -0.7), (1.93, 0.0), (1.98, 0.05), (2.2, 0.05), (2.25, 0.0), (2.25, -0.08), (9, -0.08)],
              wall, smooth=False, n=256),
        *(cyl(0.11, 0.42, (-2.1, y, 0.06), steel(), 0.03, (D(90), 0, 0), 64) for y in (-0.5, 0.5)),
        cyl(2.0, 0.02, (0, 0, -1.5), mat("bullion", "#ffb740", 0, 0.5, emit=5), 0),
        lathe([(1.95, -0.6), (1.95, -1.5)], gold(), smooth=False),
    ]  # fmt: skip
    group(rest, (0, 0, 2.05 + seam), (D(90), 0, D(-10)))
    return (0.75, -8.2, 2.5), (0.02, 0, 1.86), 46, 6


def derby():
    def path(s):
        a = D(-142 + 284 * s)
        c = math.cos(a)
        return math.sin(a) * (0.98 - 0.12 * ease(abs(a), D(80), D(142))), c * (1.02 if c > 0 else 1.42)

    def width(s):
        e = min(s, 1 - s)
        end = math.sqrt(max(0, 1 - (1 - min(1, e / 0.022)) ** 2))
        return (0.205 - 0.075 * ease(abs(s - 0.5), 0.02, 0.5)) * max(0.05, end)

    def profile(s):
        # A flat bar with the crease the nails sit in, which fades out at the toe and heels.
        w, h = width(s), 0.075
        g = 0.05 * there_and_back(abs(s - 0.5), 0.04, 0.12, 0.34, 0.44)
        c, k = w * 0.16, min(1, w / 0.13)
        h *= 0.6 + 0.4 * k
        return [(-w, -h + 0.025 * k), (-w + 0.025 * k, -h), (w - 0.025 * k, -h), (w, -h + 0.025 * k),
                (w, h - 0.03 * k), (w - 0.03 * k, h), (c + 0.075 * k, h), (c + 0.05 * k, h - g),
                (c - 0.05 * k, h - g), (c - 0.075 * k, h), (-w + 0.04 * k, h - 0.004),
                (-w, h - 0.05 * k)]  # fmt: skip

    iron = mat("shoe", "#c6cad6", 1, 0.25, bump=0.1, scale=5)
    parts = [sweep(path, profile, iron, 260, crease=28)]
    for s in (0.18, 0.265, 0.35, 0.65, 0.735, 0.82):
        here, ahead = Vector(path(s)), Vector(path(s + 0.002))
        along = (ahead - here).normalized()
        c = width(s) * 0.16
        at = (here.x - along.y * c, here.y + along.x * c, 0.05)
        parts.append(cube((0.17, 0.115, 0.075), at, gold(), 0.024, (0, 0, math.atan2(along.y, along.x)), 3))
    # The clip at the toe that keeps it square on the hoof.
    clip = slab([(-0.15, 0), (0.15, 0), (0.07, 0.17), (-0.07, 0.17)], 0.05, iron, (0, 1.2, -0.06), (D(-82), 0, 0), 0.02)
    parts.append(clip)
    shoe = group(parts, (0, 0, 0), (D(90), 0, 0))
    # Heels up, which is the way round that keeps the luck in.
    shoe.rotation_euler = (D(-90), 0, math.pi)
    g = group([shoe], (0, 0.1, 1.42), (0, 0, D(-20)))
    move(g, "rotation_euler", lambda t: (0, 0, TAU * quick(t, 0, 1)))
    move(g, "location", lambda t: (0, 0, 0.16 * math.sin(math.pi * min(1, max(0, t))) ** 2))
    return (0.5, -6.6, 1.9), (0.02, 0.1, 1.3), 48, 4.5


def coinflip():
    g = group([coin((0, 0, 0), (D(90), 0, 0), 1.12, **PLAIN)], (0, 0, 1.24), (0, 0, D(-22)))
    move(g, "location", lambda t: (0, 0, land(t, 0, 0.62, 0.85)))
    move(g, "rotation_euler", lambda t: (-2 * TAU * quick(t, 0, 0.72), 0, 0))
    return (0.6, -6.6, 2.0), (0.02, 0, 1.42), 48, 5


def flyxcoin():
    rnd = random.Random(2)
    for i in range(7):
        c = coin((rnd.uniform(-0.05, 0.05) - 0.72, rnd.uniform(-0.04, 0.04) + 0.42, 0.11 + i * 0.196), (0, 0, i), reeds=80)
    top = c
    move(top, "location", lambda t: (0, 0, land(t, 0.1, 0.6, 0.8)))
    move(top, "rotation_euler", lambda t: (TAU * ease(t, 0.1, 0.62), 0, 0))
    for i in range(3):
        coin((rnd.uniform(-0.04, 0.04) + 1.42, 0.6, 0.11 + i * 0.196), (0, 0, i * 2), reeds=80)
    g = group([coin((0, 0, 0), (D(82), 0, 0), reeds=80)], (0.6, -0.72, 1.0), (0, 0, D(-12)))
    move(g, "rotation_euler", lambda t: (0, 0, TAU * quick(t, 0, 0.8)))
    return (0.9, -6.4, 2.6), (0.22, 0, 0.92), 48, 5


def jackpot():
    rnd = random.Random(5)
    n_ = 0
    for x, y, n, c in (
        (-1.38, 0.35, 6, "#121118"), (0, 0.8, 11, "#a10f1c"), (1.4, 0.42, 8, "#121118"),
        (-0.5, -0.66, 3, "#ece4d3"), (0.86, -0.72, 4, "#a10f1c"),
    ):  # fmt: skip
        for i in range(n):
            g = chip(c, (x + rnd.uniform(-0.025, 0.025), y + rnd.uniform(-0.025, 0.025), 0.062 + i * 0.125),
                     rnd.uniform(-0.3, 0.3) if i == n - 1 else rnd.uniform(0, 6))
            up = i - (n - 3)
            if up >= 0:
                a = 0.03 + n_ * 0.075
                move(g, "location", lambda t, a=a, u=up: (0, 0, land(t, a, a + 0.36, 0.3 + 0.3 * u)))
                move(g, "rotation_euler", lambda t, a=a, u=up: (0, 0, TAU * ease(t, a, a + 0.36)))
        n_ += 1
    return (1.1, -6.6, 2.9), (0.05, 0.1, 0.72), 56, 4


def war():
    def sword():
        def blade(s):
            w = (0.215 - 0.045 * s) * (1 if s < 0.86 else math.sqrt(max(0.0004, 1 - ((s - 0.86) / 0.14) ** 1.6)))
            g = 0.018 * there_and_back(s, 0.0, 0.03, 0.4, 0.86)
            h = 0.046 * (1 - 0.5 * s)
            half = [(-w, 0), (-w * 0.36, h * 0.8), (-w * 0.2, h - g), (w * 0.2, h - g), (w * 0.36, h * 0.8)]
            return [(u, -v) for u, v in half] + [(-u, v) for u, v in half]

        # The guard swells towards its ends and is rounded off there.
        def tip(s):
            e = abs(2 * s - 1)
            return (0.85 + 0.45 * e**4) * math.sqrt(max(0.001, 1 - max(0, (e - 0.88) / 0.12) ** 2))

        parts = [sweep(lambda s: (0, 0.42 + 2.95 * s), blade, steel(), 160, crease=8)]
        parts.append(
            sweep(lambda s: (-0.56 + 1.12 * s, 0.4 + 0.2 * (2 * s - 1) ** 4),
                  lambda s: [(u * tip(s), v * tip(s)) for u, v in oval(0.092, 0.095)], gold(), 120)
        )  # fmt: skip
        parts.append(cube((0.42, 0.25, 0.22), (0, 0.4, 0), gold(), 0.06))
        grip = mat("grip", "#5a1c8c", 0, 0.34, coat=0.6)
        r = lambda s: 0.09 + 0.022 * math.sin(math.pi * s)
        parts.append(sweep(lambda s: (0, -0.42 + 0.76 * s), lambda s: oval(r(s), r(s) * 0.85), grip, 200))
        parts.append(ring(0.095, 0.03, (0, -0.4, 0), gold(), (D(90), 0, 0)))
        pommel = lathe([(0, -0.11), (0.16, -0.1), (0.205, -0.05), (0.205, 0.05), (0.16, 0.1), (0, 0.11)], gold(), smooth=False)
        pommel.location = (0, -0.58, 0)
        parts += [pommel]
        group(parts, (0, 0, 0), (D(90), 0, 0))

    swing = lambda t: there_and_back(t, 0.02, 0.3, 0.32, 0.46) + 0.1 * hop(t, 0.46, 0.62)
    for s, y in ((-1, 0), (1, 0.15)):
        g = group([o for o in new(sword) if o.parent is None], (s * 1.12, y, 0.72), (0, -s * D(33), 0))
        move(g, "rotation_euler", lambda t, s=s: (0, s * D(19) * swing(t), 0))
        move(g, "location", lambda t, s=s: (s * 0.12 * swing(t), 0, 0))
    # Where they meet, a spark.
    spark = mat("spark", "#ffd27a", 0, 0.5, emit=60)
    rnd = random.Random(4)
    for i in range(26):
        a, far = rnd.uniform(0, TAU), rnd.uniform(0.35, 1.15)
        o = ball(0.013, (0, -0.02, 2.36), spark)
        at = lambda t: min(1, max(0, (t - 0.45) / 0.2))
        move(o, "location", lambda t, a=a, f=far: (
            f * math.cos(a) * at(t) ** 0.6, -0.2 * at(t), f * math.sin(a) * at(t) ** 0.6 - 0.7 * at(t) ** 2))  # fmt: skip
        move(o, "scale", lambda t: ((1 - at(t)) * (at(t) > 0),) * 3)
    flash = bpy.data.lights.new("flash", "POINT")
    flash.color, flash.energy, flash.shadow_soft_size = (1, 0.72, 0.36), 0, 0.1
    link("flash", flash, (0, -0.35, 2.36))
    move(flash, "energy", lambda t: 170 * hop(t, 0.43, 0.6))
    return (0.5, -7.6, 2.2), (0, 0, 2.0), 42, 5


def snips(m):
    """Scissors lying flat, their pivot at the origin and their points towards +y."""
    halves = []
    for k in (-1, 1):

        def blade(s):
            w = 0.15 * (1 - s) ** 0.62 + 0.01
            return [(-w, 0), (w * 0.9, 0), (w, 0.012), (w * 0.35, 0.05), (-w * 0.8, 0.05), (-w, 0.03)]

        parts = [
            sweep(lambda s: (0, -0.14 + 1.6 * s), blade, steel(), 80, crease=12),
            sweep(lambda s, k=k: (k * -0.2 * s * s, -0.12 - 0.42 * s), lambda s: bar(0.1 - 0.02 * s, 0.03), steel(), 30),
            ring(0.21, 0.062, (k * -0.27, -0.78, 0.02), m, (0, 0, D(k * -14)), (1, 1.38, 0.8)),
        ]  # fmt: skip
        halves.append(group(parts, (0, 0, 0 if k < 0 else 0.052), (0, 0, 0)))
    pin = lathe([(0.075, 0), (0.075, 0.12), (0.06, 0.135), (0, 0.14)], gold(), smooth=False)
    for g, k in zip(halves, (1, -1)):
        g.rotation_euler.z = D(17) * k
    return group([*halves, pin]), halves


def leaf(at, rot, w=1.3, h=1.75):
    """A sheet of ruled paper, curling at the top."""

    def onto(x, y):
        a = max(0, y + 0.05) * 0.95
        z = (1 - math.cos(a)) / 0.95 + 0.05 * math.sin(x * 2.2 + 0.4)
        return (x, min(y, -0.05) + math.sin(a) / 0.95, z)

    def rect(x, y, a, b):
        me = bpy.data.meshes.new("rect")
        me.from_pydata([(x - a, y - b, 0), (x + a, y - b, 0), (x + a, y + b, 0), (x - a, y + b, 0)], [], [(0, 1, 2, 3)])
        return me

    page = stick(rect(0, 0, w / 2, h / 2), paper(), onto, 0.03)
    t = page.modifiers.new("t", "SOLIDIFY")
    t.thickness, t.offset = 0.008, -1
    parts = [page]
    near = lambda x, y: Vector(onto(x, y)) + Vector((0, 0, 0.002))
    line = mat("rule", "#a99be0", 0, 0.5)
    for i in range(7):
        parts.append(stick(rect(0, h / 2 - 0.3 - i * 0.2, w / 2 - 0.004, 0.011), line, near, 0.03))
    parts.append(stick(rect(-w / 2 + 0.22, 0, 0.012, h / 2 - 0.004), crimson(), near, 0.03))
    return group(parts, at, rot)


def rps():
    r = chisel(0.8, 23, stone(), 40, (-1.3, -0.1, 0.56), (1.1, 0.95, 0.8))
    p = leaf((0.18, 0.75, 0.86), (D(66), 0, D(-6)))
    s, halves = snips(violet())
    s = group([s], (1.32, -0.42, 0.06), (0, 0, D(-26)))
    for o, a in ((r, 0.04), (p, 0.26), (s, 0.48)):
        move(o, "location", lambda t, a=a: (0, 0, land(t, a, a + 0.26, 0.42)))
    move(r, "rotation_euler", lambda t: (0, 0, TAU * ease(t, 0.03, 0.32)))
    for g, k in zip(halves, (-1, 1)):
        move(g, "rotation_euler", lambda t, k=k: (0, 0, D(15) * k * (hop(t, 0.5, 0.62) + hop(t, 0.62, 0.74))))
    return (0.35, -6, 3.5), (0.08, 0.1, 0.62), 50, 5


def tictactoe():
    slab(rounded(4.7, 4.7, 0.3), 0.16, black(), (0, 0, -0.02), bevel=0.05)
    tile = mat("tile", "#37134f", 0, 0.3, coat=0.8)
    for i in range(9):
        slab(rounded(1.36, 1.36, 0.16), 0.08, tile, ((i % 3 - 1) * 1.48, (i // 3 - 1) * 1.48, 0.13), bevel=0.025)
    # Each cross comes to a ridge: a flat top mirrored the dark sky and went black.
    a, b = 0.15, 0.5
    turn = lambda x, y, k: ((x, y), (-y, x), (-x, -y), (y, -x))[k]
    rim = [turn(x, y, k) for k in range(4) for x, y in ((a, -a), (b, -a), (b, a))]
    cross = [(x, y, z) for z in (0, 0.11) for x, y in rim]
    cross += [(0, 0, 0.25), *((*turn(b - a, 0, k), 0.25) for k in range(4))]
    sides = [tuple(range(12))[::-1], *((i, (i + 1) % 12, (i + 1) % 12 + 12, i + 12) for i in range(12))]
    for k in range(4):
        i, j, m, n = (12 + (3 * k + q) % 12 for q in range(4))
        sides += [(i, j, 25 + k, 24), (j, m, 25 + k), (m, n, 24, 25 + k)]
    row = 0
    for x, y in ((-1, 1), (0, 0), (1, -1)):
        o = shape("cross", cross, sides, gold(), (0, 0, -0.1), (0, 0, D(45)), 0.012, 20)
        g = group([o], (x * 1.48, y * 1.48, 0.325))
        t0 = 0.05 + row * 0.15
        row += 1
        move(g, "location", lambda t, a=t0: (0, 0, land(t, a, a + 0.36, 0.95)))
        move(g, "rotation_euler", lambda t, a=t0: (TAU / 2 * ease(t, a, a + 0.37) * 2, 0, 0))
    for x, y in ((-1, 0), (0, 1), (1, 1)):
        lathe([(0.2, 0.04), (0.2, 0.16), (0.25, 0.2), (0.41, 0.2), (0.46, 0.16), (0.46, 0.04), (0.41, 0), (0.25, 0), (0.2, 0.04)],
              ivory(), (x * 1.48, y * 1.48, 0.215), n=128)  # fmt: skip
    return (1.9, -6.2, 4.9), (0.06, -0.2, 0.2), 46, 5


def lottery():
    rnd = random.Random(8)
    spots = [(-1.22, -0.1, 0.5), (-0.12, -0.42, 0.5), (1.02, -0.2, 0.5), (-0.7, 0.78, 0.5),
             (0.46, 0.7, 0.5), (1.58, 0.72, 0.5), (-0.46, 0.12, 1.33), (0.6, 0.14, 1.33)]  # fmt: skip
    skins = (ivory, gold, violet, black, ivory, red, red, violet)
    for i, p in enumerate(spots):
        n, skin = (7, 32, 14, 45, 3, 21, 50, 19)[i], skins[i]()
        v = (Vector((0.3, -6, 2.6)) - Vector(p)).normalized()
        v = (v + Vector((rnd.uniform(-0.22, 0.22), 0, rnd.uniform(-0.16, 0.2)))).normalized()
        plate, num = (violet(), paper()) if skin.name == "ivory" else (paper(), ink())

        def onto(lift):
            return lambda x, y: Vector((x, y, math.sqrt(max(0, 0.25 - x * x - y * y)))).normalized() * (0.5 + lift)

        parts = [
            ball(0.5, (0, 0, 0), skin),
            stick(disc(0.25), plate, onto(0.0012), 0.03),
            stick(letters(n, 0.3, BRAND), num, onto(0.0024), 0.03),
        ]
        g = group([group(parts, (0, 0, 0), v.to_track_quat("Z", "Y").to_euler())], p)
        a = 0.03 + (i * 5 % 8) * 0.05
        high = 0.75 if i > 5 else 0.16
        move(g, "location", lambda t, a=a, h=high: (0, 0, land(t, a, a + 0.4, h)))
        move(g, "rotation_euler", lambda t, a=a: (-TAU * ease(t, a, a + 0.42), 0, 0))
    return (0.4, -6.4, 2.6), (0.12, 0, 0.92), 50, 4.5


def miner():
    def pick():
        # One end drawn to a point, the other to a chisel, with an eye for the haft.
        def head(s):
            u = 2 * s - 1
            far = abs(u)
            eye = there_and_back(s, 0.37, 0.43, 0.57, 0.63)
            tall = 0.145 * (1 - far**1.7) + 0.02 + 0.035 * eye
            deep = (0.1 * (1 - far**2.2) + 0.018 if u < 0 else 0.1 + 0.05 * far**3) + 0.06 * eye
            return bar(tall, deep, 0.34)

        arc = lambda s: (3.0 * (s - 0.5), 0.05 - 0.5 * abs(2 * s - 1) ** 1.9)
        o = sweep(arc, head, mat("forged", "#4a4c5a", 1, 0.36, bump=0.1, scale=11), 220, crease=24)
        o.data.materials.append(steel())
        for q in o.data.polygons:
            if abs(q.center.x) > 1.02:
                q.material_index = 1
        flare = lambda s: 0.1 + 0.05 * (1 - s) ** 7 - 0.02 * math.sin(math.pi * s) + 0.012 * s
        sweep(lambda s: (0.05 * math.sin(math.pi * s) * (1 - s), -2.85 + 3.15 * s),
              lambda s: oval(flare(s), flare(s) * 0.78), ash(), 120)  # fmt: skip
        cube((0.05, 0.02, 0.13), (0, 0.302, 0), steel(), 0.006)

    stand = group([group([o for o in new(pick) if o.parent is None], (0, 0, 0), (D(90), 0, 0))])
    # It turns about the hands, low on the haft: back, then down into the rock,
    # where it stays.
    stand.children[0].location = (0, 0, 2.45)
    g = group([stand], (1.12, 0.1, 0.62), (0, D(-31), D(8)))
    hit = 0.42
    blow = lambda t: min(1, max(0, (t - 0.28) / (hit - 0.28))) ** 2
    back = lambda t: ease(t, 0, 0.27) * (1 - blow(t))
    move(g, "rotation_euler", lambda t: (0, D(34) * back(t) - D(15) * blow(t) + D(2) * hop(t, hit, hit + 0.14), 0))
    move(g, "location", lambda t: (0.1 * back(t), 0, 0.22 * back(t)))
    ore = mat("ore", "#37333f", 0.1, 0.62, bump=0.5, scale=8, mix="#1f1c28")
    struck = []
    nugget = mat("nugget", "#e8a838", 1, 0.24, bump=0.25, scale=6)
    for i, (x, y, r) in enumerate(((-1.42, 0.35, 0.82), (-0.45, 0.9, 0.62), (-2.25, 0.9, 0.6), (-0.42, -0.25, 0.36),
                                   (1.75, 0.8, 0.4), (2.2, 0.2, 0.24))):  # fmt: skip
        o = chisel(r, 20 + i, ore, 20, (x, y, r * 0.52), (1.1, 1, 0.86))
        struck += [o] if i == 0 else []
    rnd = random.Random(3)
    for i, (x, y, z, r) in enumerate(((-1.18, -0.42, 0.62, 0.2), (-1.72, -0.36, 0.42, 0.17), (-0.86, -0.1, 0.92, 0.17),
                                      (-1.42, -0.5, 0.2, 0.14), (-0.86, -0.62, 0.12, 0.17), (0.12, -0.45, 0.12, 0.15),
                                      (0.62, -0.1, 0.1, 0.12), (-2.1, 0.32, 0.6, 0.17), (1.3, -0.5, 0.09, 0.11))):  # fmt: skip
        o = chisel(r, 50 + i, nugget, 13, (x, y, z), (1.1, 1, 0.9))
        struck += [o] if i in (0, 1, 2, 3) else []
    # The rock jumps like a block that has been hit, and a coin comes out of the
    # top, spinning, to hang there with its face to the camera.
    move(group(struck), "location", lambda t: (0, 0, 0.1 * hop(t, hit, hit + 0.16)))

    def pop(t):
        u = min(1, max(0, (t - hit) / (1 - hit))) - 1
        return 1 + 2.6 * u**3 + 1.6 * u**2

    c = group([coin((0, 0, 0), (D(90), 0, 0), 0.45, **PLAIN)], (-1.6, 0.05, 0.45), (0, 0, D(-8)))
    move(c, "location", lambda t: (0, 0, 1.95 * pop(t)))
    move(c, "rotation_euler", lambda t: (0, 0, 2 * TAU * quick(t, hit - 0.05, 1)))
    move(c, "scale", lambda t: (float(t > hit),) * 3)
    at = lambda t: max(0, (t - hit) / 0.5)
    for i in range(16):
        a, up, s = rnd.uniform(-2.6, 0.2), rnd.uniform(1.4, 2.8), rnd.uniform(0.03, 0.075)
        o = chisel(s, 80 + i, nugget if i % 3 else ore, 9, (-1.3, -0.2, 1.05))
        out = rnd.uniform(0.6, 1.6)
        fly = lambda t, a=a, u=up, f=out: (f * math.cos(a) * at(t), f * math.sin(a) * at(t) * 0.7, u * at(t) - 3.9 * at(t) ** 2)
        move(o, "location", fly)
        move(o, "rotation_euler", lambda t, i=i: (9 * at(t), i + 7 * at(t), 0))
        move(o, "scale", lambda t: (max(0, min(1, at(t) * 40) * (1 - at(t) ** 6)),) * 3)
    flash = bpy.data.lights.new("flash", "POINT")
    flash.color, flash.energy, flash.shadow_soft_size = (1, 0.7, 0.3), 0, 0.1
    link("flash", flash, (-1.3, -0.7, 1.3))
    move(flash, "energy", lambda t: 110 * hop(t, hit - 0.01, hit + 0.18))
    return (0.1, -7.6, 2.4), (-0.4, 0.2, 1.62), 41, 5


def padlock():
    body = slab(rounded(1.72, 1.42, 0.24, 14), 0.62, brushed(), (0, 0.31, 0.75), (D(90), 0, 0), 0.07)
    del body
    slab(rounded(1.46, 1.16, 0.16, 12), 0.02, dark(), (0, -0.3, 0.75), (D(90), 0, 0), 0.008)
    legs = [(-0.5, 0, -0.35), (-0.5, 0, 0.45), (-0.36, 0, 0.86), (0, 0, 1.04), (0.36, 0, 0.86), (0.5, 0, 0.45), (0.5, 0, 0.02)]
    loop = group([tube([(x + 0.5, y, z) for x, y, z in legs], 0.125, chrome())], (-0.5, 0, 1.4))
    for x in (-0.5, 0.5):
        ring(0.135, 0.024, (x, 0, 1.462), gold())
    move(loop, "location", lambda t: (0, 0, 0.3 * quick(t, 0.32, 0.6)))
    move(loop, "rotation_euler", lambda t: (0, 0, D(38) * quick(t, 0.45, 1)))
    # Its dial is a coin: a key only ever pointed at the camera, and could not be made out.
    ring(0.485, 0.04, (0, -0.32, 0.75), chrome(), (D(90), 0, 0))
    dial = group([coin((0, 0, 0), (D(90), 0, 0), 0.45, **PLAIN)], (0, -0.33, 0.75))
    move(dial, "rotation_euler", lambda t: (0, TAU * quick(t, 0, 0.42), 0))
    return (2.3, -5.8, 2.3), (0.05, -0.1, 1.18), 48, 5


def hall():
    bowl = [(0.13, 1.2), (0.2, 1.24), (0.42, 1.34), (0.62, 1.52), (0.76, 1.8), (0.83, 2.15), (0.88, 2.5), (0.95, 2.68)]

    dense = curve(bowl, 40)
    cup = [
        lathe(dense, gold(), smooth=False, n=256, crease=60),
        lathe([(0.95, 2.68), (0.985, 2.69), (0.985, 2.735), (0.95, 2.745), (0.9, 2.72), (0.84, 2.4), (0.76, 1.9), (0.5, 1.5), (0, 1.38)], gold()),
        lathe([(0.6, 0.42), (0.6, 0.47), (0.56, 0.5), (0.4, 0.53), (0.22, 0.6), (0.12, 0.74), (0.1, 0.86)], gold()),
        lathe([(0.1, 0.84), (0.17, 0.87), (0.21, 0.94), (0.17, 1.01), (0.1, 1.04)], gold()),
        lathe([(0.1, 1.02), (0.11, 1.12), (0.16, 1.22)], gold()),
    ]  # fmt: skip
    for k in (-1, 1):
        ear = curve([(0.93, 2.52), (1.12, 2.68), (1.36, 2.62), (1.42, 2.32), (1.28, 1.98), (1.0, 1.76), (0.72, 1.74)], 14)

        def along(s, k=k, ear=ear):
            i = s * (len(ear) - 1)
            j = min(int(i), len(ear) - 2)
            p = ear[j] + (ear[j + 1] - ear[j]) * (i - j)
            return k * p[0], p[1]

        thick = lambda s: oval(0.036 + 0.03 * math.sin(math.pi * s), 0.05 + 0.03 * math.sin(math.pi * s))
        cup.append(sweep(along, thick, gold(), 160, rot=(D(90), 0, 0)))
    # The mark in enamel on both sides: struck in the same gold, it could not be made out.
    for side in (-math.pi / 2, math.pi / 2):
        for line, m, up in inks(0.94):
            b = bmesh.new()
            b.faces.new([b.verts.new((x, y, 0)) for x, y in line])
            bmesh.ops.triangulate(b, faces=b.faces[:])
            me = bpy.data.meshes.new("enamel")
            b.to_mesh(me)
            b.free()

            def onto(x, y, up=up, side=side):
                z = y + 2.13
                r = np.interp(z, [p[1] for p in dense], [p[0] for p in dense]) + 0.012 + up * 5
                a = side + x / 0.84
                return r * math.cos(a), r * math.sin(a), z

            o = stick(me, m, onto, 0.03)
            t = o.modifiers.new("t", "SOLIDIFY")
            t.thickness, t.offset = 0.014, -1
            cup.append(o)
    g = group(cup, (0, 0, 0), (0, 0, D(5)))
    move(g, "rotation_euler", lambda t: (0, 0, math.pi * quick(t, 0, 1)))
    lathe([(0.86, 0), (0.86, 0.05), (0.8, 0.09), (0.74, 0.32), (0.74, 0.4), (0.7, 0.43), (0, 0.43)], black(), smooth=False)
    ring(0.742, 0.014, (0, 0, 0.36), gold())
    return (0.9, -7, 2.4), (0, 0, 1.42), 50, 5


# ----------------------------------------- cut-outs, for the games to play with
def sprite():
    group(rocket(), (0, 0, 0), (0, 0, D(-8)))
    return (0, -14, 2.0), (0, 0, 1.86), 82, 0


def heads():
    coin((0, 0, 0), (D(90), 0, 0), front=("FLYCONOMY", "HEADS"))
    return (0, -8, 0), (0, 0, 0), 128, 0


def tails():
    coin((0, 0, 0), (D(90), 0, math.pi), back=("FLYCONOMY", "TAILS"))
    return (0, -8, 0), (0, 0, 0), 128, 0


def mine():
    mine_ball()
    return (1.0, -6.6, 2.3), (0, 0, 1.72), 72, 0


def rock():
    chisel(0.92, 23, stone(), 40, (0, 0, 0), (1.1, 0.95, 0.86))
    return (0.6, -6, 1.8), (0, 0, 0), 88, 0


def sheet():
    leaf((0, 0, -0.05), (D(72), 0, D(-14)))
    return (0.4, -6, 1), (0, 0, 0), 90, 0


def scissors():
    s, _ = snips(violet())
    group([s], (0, 0, -0.22), (D(76), 0, D(0)))
    return (0.4, -6, 1), (0, 0, 0.02), 80, 0


#: What moves, and for how many seconds.
#: Each scene that moves, how many seconds it takes, and how much of its movement
#: is worth showing: what comes after is things lying still.
CLIPS = {
    "derby": (derby, 0.9, 1),
    "heist": (heist, 1.3, 1),
    "blackjack": (blackjack, 0.9, 1),
    "mines": (mines, 1, 1),
    "crash": (launch, 1, 1),
    "roulette": (roulette, 1.4, 1),
    "slots": (slots, 1.2, 1),
    "jackpot": (jackpot, 1, 0.94),
    "war": (war, 0.9, 0.68),
    "coinflip": (coinflip, 0.9, 0.94),
    "dice": (dice, 0.9, 0.86),
    "rps": (rps, 1.1, 0.88),
    "lottery": (lottery, 0.9, 0.96),
    "tictactoe": (tictactoe, 0.9, 0.96),
    "flyxcoin": (flyxcoin, 1, 0.94),
    "miner": (miner, 1.1, 1),
    "security": (padlock, 1, 1),
    "hall": (hall, 0.9, 1),
}
CUTOUTS = {
    "rocket": sprite,
    "mine": mine,
    "heads": heads,
    "tails": tails,
    "rock": rock,
    "paper": sheet,
    "scissors": scissors,
}


# -------------------------------------------------------------------- the camera
def area(at, to, size, power, color=(1, 1, 1), size_y=None):
    l = bpy.data.lights.new("a", "AREA")
    l.energy, l.color, l.shape, l.size, l.size_y = power, color, "RECTANGLE", size, size_y or size
    link("a", l, at, (Vector(to) - Vector(at)).to_track_quat("-Z", "Y").to_euler())


def film(name, frames, share):
    """Render the scene's movement and make the clip of it: there, a moment's
    stop, and back again."""
    r = bpy.context.scene.render
    folder = os.path.join(tempfile.gettempdir(), "flyconomy-studio", name)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for target, attr, f in MOVES:
        # One frame either side as well, for the blur at both ends.
        for i in range(-1, frames + 2):
            setattr(target, attr, f(min(1, i / frames) * share))
            target.keyframe_insert(attr, frame=i)
    s = bpy.context.scene
    s.frame_start, s.frame_end, s.frame_step = 0, frames, 6 if QUICK else 1
    r.use_motion_blur, r.motion_blur_shutter = True, 0.45
    r.resolution_x, r.resolution_y = (320, 200) if QUICK else (CLIP_W, CLIP_H)
    s.cycles.samples = 24 if QUICK else CLIP_SAMPLES
    r.image_settings.file_format, r.image_settings.color_mode = "PNG", "RGB"
    r.filepath = os.path.join(folder, "")
    bpy.ops.render.render(animation=True)
    ffmpeg = ["ffmpeg", "-y", "-v", "error", "-framerate", str(FPS)]
    if QUICK:
        ffmpeg += ["-pattern_type", "sequence", "-start_number", "0"]
        shots = sorted(os.listdir(folder))
        for i, shot in enumerate(shots):
            os.rename(os.path.join(folder, shot), os.path.join(folder, f"q{i:03}.png"))
        ffmpeg += ["-i", os.path.join(folder, "q%03d.png"), "-frames:v", "1"]
        ffmpeg += ["-vf", f"tile=5x{math.ceil(len(shots) / 5)}", os.path.join(OUT, name + "-strip.png")]
    else:
        ffmpeg += ["-i", os.path.join(folder, "%04d.png"), "-c:v", "libx264", "-preset", "veryslow"]
        ffmpeg += ["-crf", "27", "-g", "20", "-pix_fmt", "yuv420p"]
        back = f"split[a][b];[a]tpad=stop_mode=clone:stop_duration={HOLD}[a];[b]reverse[b];[a][b]concat"
        ffmpeg += ["-vf", back + ",scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709"]
        ffmpeg += ["-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart"]
        ffmpeg += [os.path.join(OUT, name + ".mp4")]
    subprocess.run(ffmpeg, check=True)


def smaller(name):
    """The same pictures again for small boxes. A browser shrinks a big one by skipping
    pixels, which leaves every edge in steps."""
    run = lambda src, *how, to: subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", os.path.join(OUT, name + src), *how, os.path.join(OUT, name + to)], check=True
    )
    for w in (640, 320):
        run(".webp", "-vf", f"scale={w}:-1:flags=lanczos", "-quality", "92", to=f"-{w}.webp")
    run(".mp4", "-vf", "scale=480:-1:flags=lanczos", "-c:v", "libx264", "-preset", "veryslow", "-crf", "22", "-g", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", to="-480.mp4")  # fmt: skip


def shoot(name):
    MOVES.clear()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    cut = name in CUTOUTS
    p = bpy.context.preferences.addons["cycles"].preferences
    p.compute_device_type = "OPTIX"
    p.get_devices()
    for d in p.devices:
        d.use = d.type == "OPTIX"
    s.render.engine = "CYCLES"
    s.cycles.device = "GPU"
    s.cycles.samples = SAMPLES
    s.cycles.use_denoising = True
    s.cycles.denoising_use_gpu = True
    s.cycles.max_bounces = 8
    w = bpy.data.worlds.new("w")
    s.world = w
    w.use_nodes = True
    # The sky lights the scene violet, but the camera sees it as dark as the far
    # floor, so there is no horizon line.
    n, l = w.node_tree.nodes, w.node_tree.links
    lit = n["Background"]
    lit.inputs[0].default_value = (0.034, 0.012, 0.085, 1)
    seen = n.new("ShaderNodeBackground")
    seen.inputs[0].default_value = (0.012, 0.0055, 0.032, 1)
    ray, mix = n.new("ShaderNodeLightPath"), n.new("ShaderNodeMixShader")
    l.new(ray.outputs["Is Camera Ray"], mix.inputs[0])
    # What polished metal sees is a studio: tall strips of light with dark between
    # them, which is what makes one facet flash while the next goes black.
    at, part, turn, wave, up, both = (
        n.new("ShaderNode" + k) for k in ("TexCoord", "SeparateXYZ", "Math", "Math", "MapRange", "Math")
    )
    l.new(at.outputs["Generated"], part.inputs[0])
    turn.operation, wave.operation, both.operation = "ARCTAN2", "SINE", "MULTIPLY"
    l.new(part.outputs[0], turn.inputs[0])
    l.new(part.outputs[1], turn.inputs[1])
    many, strip, glow, shiny = (n.new("ShaderNode" + k) for k in ("Math", "MapRange", "Background", "MixShader"))
    many.operation = "MULTIPLY"
    many.inputs[1].default_value = 7
    l.new(turn.outputs[0], many.inputs[0])
    l.new(many.outputs[0], wave.inputs[0])
    strip.inputs[1].default_value, strip.inputs[2].default_value = 0.25, 0.5
    # Only from the camera's side, or the floor would mirror them behind everything.
    up.inputs[1].default_value, up.inputs[2].default_value = -0.05, -0.3
    l.new(wave.outputs[0], strip.inputs[0])
    l.new(part.outputs[1], up.inputs[0])
    l.new(strip.outputs[0], both.inputs[0])
    l.new(up.outputs[0], both.inputs[1])
    power = n.new("ShaderNodeMath")
    power.operation, power.inputs[1].default_value = "MULTIPLY", 1.1
    l.new(both.outputs[0], power.inputs[0])
    glow.inputs[0].default_value = (1, 0.88, 0.74, 1)
    l.new(power.outputs[0], glow.inputs[1])
    more = n.new("ShaderNodeAddShader")
    l.new(lit.outputs[0], more.inputs[0])
    l.new(glow.outputs[0], more.inputs[1])
    l.new(ray.outputs["Is Glossy Ray"], shiny.inputs[0])
    l.new(lit.outputs[0], shiny.inputs[1])
    l.new(more.outputs[0], shiny.inputs[2])
    l.new(shiny.outputs[0], mix.inputs[1])
    l.new(seen.outputs[0], mix.inputs[2])
    l.new(mix.outputs[0], n["World Output"].inputs[0])
    scene, seconds, share = (CUTOUTS[name], 0, 1) if cut else CLIPS[name]
    frm, to, lens, stop = scene()
    if name in ("heads", "tails"):
        area((-1.5, -9, 5), to, 5, 260, (1, 0.97, 0.92))
    if not cut:
        bpy.ops.mesh.primitive_plane_add(size=60)
        done(bpy.context.object, mat("floor", "#44206b", 0, 0.42, bump=0.03, scale=40))
    area((-4, -2.5, 6), to, 3.2, 430, (1, 0.9, 0.76))
    area((5, 2.6, 3.4), to, 0.9, 520, (0.68, 0.36, 1), 4.5)
    area((-4.6, 3.6, 2.4), to, 0.8, 170, (1, 0.6, 0.24), 4)
    f = Vector(frm)
    area((f.x - 3.2, f.y + 0.6, 4.2), to, 2.6, 190, (0.95, 0.9, 1), 5)
    area((f.x + 2.6, f.y - 0.4, 1.4), to, 1.2, 90, (0.7, 0.45, 1), 3)
    c = bpy.data.cameras.new("c")
    s.camera = link("c", c, frm, (Vector(to) - f).to_track_quat("-Z", "Y").to_euler())
    c.lens = lens
    if stop:
        c.dof.use_dof = True
        c.dof.aperture_fstop = stop * 0.32
        c.dof.focus_distance = (Vector(to) - f).length - 0.5
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = 0.35
    s.render.resolution_x, s.render.resolution_y = (
        (CUT // 2 + 10, CUT + 20) if name == "rocket" else (380, 380) if name in ("heads", "tails") else (CUT, CUT) if cut else (W, H)
    )
    s.render.film_transparent = cut
    s.render.image_settings.file_format = "WEBP"
    s.render.image_settings.quality = 86
    s.render.image_settings.color_mode = "RGBA" if cut else "RGB"
    s.render.filepath = os.path.join(OUT, name + ".webp")
    for target, attr, f in MOVES:
        setattr(target, attr, f(0))
    bpy.ops.render.render(write_still=True)
    if seconds:
        film(name, round(seconds * FPS), share)
        if not QUICK:
            smaller(name)


for name in ONLY or [*CLIPS, *CUTOUTS]:
    try:
        shoot(name)
        print("SHOT", name, flush=True)
    except Exception:
        import traceback

        traceback.print_exc()
        print("FAILED", name, flush=True)
