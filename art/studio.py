"""Renders the website's pictures with Blender 5, all under the same light:
a violet dusk with one gold lamp, which is the light over the site's city.

    blender -b -P art/studio.py -- src/flyconomy/data/site [names...]

Leave the names out to render all of them, which takes a few minutes on a GPU.
A new game needs a scene in SCENES here and its name in SITE_PICTURES in
cogs/api.py. Lengths are arbitrary units on a floor at z=0; each scene returns
where the camera stands, what it looks at, its lens, and its f-stop (0 for all
in focus).
"""

import bpy, math, random, sys, os
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1 :]
OUT, ONLY = args[0], args[1:]
W, H, CUT, SAMPLES = 1200, 750, 420, 256
D = math.radians
BRAND = "C:/Windows/Fonts/seguibl.ttf"
FONT, SYMBOL = "C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/seguisym.ttf"


def mat(
    name,
    color,
    metal=0,
    rough=0.4,
    coat=0,
    bump=0,
    scale=60,
    trans=0,
    ior=1.5,
    emit=0,
    mix=None,
    stretch=None,
):
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    n, l = m.node_tree.nodes, m.node_tree.links
    p = n["Principled BSDF"]
    c = [((int(color[i : i + 2], 16) / 255) ** 2.2) for i in (1, 3, 5)] + [1]
    p.inputs["Base Color"].default_value = c
    p.inputs["Metallic"].default_value = metal
    p.inputs["Roughness"].default_value = rough
    p.inputs["Coat Weight"].default_value = coat
    p.inputs["Coat Roughness"].default_value = 0.06
    p.inputs["Transmission Weight"].default_value = trans
    p.inputs["IOR"].default_value = ior
    if emit:
        p.inputs["Emission Color"].default_value = c
        p.inputs["Emission Strength"].default_value = emit
    if bump or mix:
        co = n.new("ShaderNodeTexCoord")
        mp = n.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = stretch or (1, 1, 1)
        t = n.new("ShaderNodeTexNoise")
        t.inputs["Scale"].default_value = scale
        t.inputs["Detail"].default_value = 8
        l.new(co.outputs["Object"], mp.inputs[0])
        l.new(mp.outputs[0], t.inputs["Vector"])
        if bump:
            b = n.new("ShaderNodeBump")
            b.inputs["Strength"].default_value = bump
            b.inputs["Distance"].default_value = 0.02
            l.new(t.outputs[0], b.inputs["Height"])
            l.new(b.outputs[0], p.inputs["Normal"])
        r = n.new("ShaderNodeMapRange")
        r.inputs[1].default_value = 0.3
        r.inputs[2].default_value = 0.7
        r.inputs[3].default_value = max(0.03, rough - 0.035)
        r.inputs[4].default_value = rough + 0.05
        l.new(t.outputs[0], r.inputs[0])
        l.new(r.outputs[0], p.inputs["Roughness"])
        if mix:
            x = n.new("ShaderNodeValToRGB")
            x.color_ramp.elements[0].position = 0.4
            x.color_ramp.elements[1].position = 0.62
            x.color_ramp.elements[0].color = c
            x.color_ramp.elements[1].color = [
                ((int(mix[i : i + 2], 16) / 255) ** 2.2) for i in (1, 3, 5)
            ] + [1]
            l.new(t.outputs[0], x.inputs[0])
            l.new(x.outputs[0], p.inputs["Base Color"])
    return m


steel = lambda: mat("steel", "#b9bec6", 1, 0.24, bump=0.05, scale=18, stretch=(1, 1, 14))
dark = lambda: mat("dark", "#33373d", 1, 0.32, bump=0.08, scale=30)
chrome = lambda: mat("chrome", "#dfe3e8", 1, 0.07)
brass = lambda: mat("brass", "#d9a94f", 1, 0.2, bump=0.02, scale=24)
gold = lambda: mat("gold", "#c79a48", 1, 0.34)
shine = lambda: mat("shine", "#f3d28a", 1, 0.12)
black = lambda: mat("black", "#08090a", 0, 0.16, coat=1)
ivory = lambda: mat("ivory", "#e9e2d2", 0, 0.3, coat=0.5)
red = lambda: mat("red", "#8c1218", 0, 0.26, coat=0.8)
paper = lambda: mat("paper", "#efece4", 0, 0.55)
ink = lambda: mat("ink", "#0b0c0e", 0, 0.4)
crimson = lambda: mat("crimson", "#a30f17", 0, 0.4)
wood = lambda: mat("wood", "#2b130a", 0, 0.22, coat=1, mix="#4d2412", scale=5, stretch=(1, 1, 9))
green = lambda: mat("green", "#0c4a2e", 0, 0.4, coat=0.3)


def done(o, m, bevel=0, smooth=True, seg=4):
    if m:
        o.data.materials.clear()
        o.data.materials.append(m)
    if bevel:
        b = o.modifiers.new("b", "BEVEL")
        b.width = bevel
        b.segments = seg
        b.limit_method = "ANGLE"
        b.angle_limit = D(35)
        b.harden_normals = False
    if smooth:
        for f in o.data.polygons:
            f.use_smooth = True
        if bevel:
            w = o.modifiers.new("w", "WEIGHTED_NORMAL")
            w.keep_sharp = True
    return o


def cube(size, at=(0, 0, 0), m=None, bevel=0.03, rot=(0, 0, 0), seg=5):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at, rotation=rot)
    o = bpy.context.object
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False)
    return done(o, m, bevel, seg=seg)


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
        major_radius=R,
        minor_radius=r,
        location=at,
        rotation=rot,
        major_segments=160,
        minor_segments=40,
    )
    o = bpy.context.object
    o.scale = scale
    return done(o, m)


def lathe(points, m, at=(0, 0, 0), smooth=True, n=128):
    verts, faces = [], []
    if smooth:
        out = []
        P = [points[0], *points, points[-1]]
        for i in range(1, len(P) - 2):
            for k in range(12):
                t = k / 12
                q = [
                    0.5
                    * (
                        2 * P[i][j]
                        + (P[i + 1][j] - P[i - 1][j]) * t
                        + (2 * P[i - 1][j] - 5 * P[i][j] + 4 * P[i + 1][j] - P[i + 2][j]) * t * t
                        + (3 * P[i][j] - P[i - 1][j] - 3 * P[i + 1][j] + P[i + 2][j]) * t**3
                    )
                    for j in (0, 1)
                ]
                out.append((max(0, q[0]), q[1]))
        points = [*out, points[-1]]
    for r, z in points:
        verts += [
            (r * math.cos(a * 2 * math.pi / n), r * math.sin(a * 2 * math.pi / n), z)
            for a in range(n)
        ]
    for i in range(len(points) - 1):
        faces += [
            (i * n + a, i * n + (a + 1) % n, (i + 1) * n + (a + 1) % n, (i + 1) * n + a)
            for a in range(n)
        ]
    me = bpy.data.meshes.new("lathe")
    me.from_pydata(verts, [], faces)
    me.update()
    o = bpy.data.objects.new("lathe", me)
    bpy.context.collection.objects.link(o)
    o.location = at
    return done(o, m)


def slab(outline, depth, m, at=(0, 0, 0), rot=(0, 0, 0), bevel=0.01):
    n = len(outline)
    v = [(x, y, 0) for x, y in outline] + [(x, y, depth) for x, y in outline]
    me = bpy.data.meshes.new("slab")
    me.from_pydata(
        v,
        [],
        [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
        + [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)],
    )
    me.update()
    o = bpy.data.objects.new("slab", me)
    bpy.context.collection.objects.link(o)
    o.location = at
    o.rotation_euler = rot
    return done(o, m, bevel, seg=3)


def tube(points, r, m, at=(0, 0, 0), rot=(0, 0, 0), scale=(1, 1, 1), cyclic=False):
    c = bpy.data.curves.new("tube", "CURVE")
    c.dimensions = "3D"
    c.bevel_depth = r
    c.bevel_resolution = 12
    c.use_fill_caps = True
    s = c.splines.new("BEZIER")
    s.bezier_points.add(len(points) - 1)
    for p, q in zip(s.bezier_points, points):
        p.co = q
        p.handle_left_type = p.handle_right_type = "AUTO"
    s.use_cyclic_u = cyclic
    s.resolution_u = 32
    o = bpy.data.objects.new("tube", c)
    bpy.context.collection.objects.link(o)
    o.location = at
    o.rotation_euler = rot
    o.scale = scale
    c.materials.append(m)
    return o


def text(body, size, at, m, rot=(0, 0, 0), font=FONT, depth=0, parent=None):
    c = bpy.data.curves.new("text", "FONT")
    c.body = str(body)
    c.size = size
    c.font = bpy.data.fonts.load(font, check_existing=True)
    c.align_x = c.align_y = "CENTER"
    c.extrude = depth
    c.bevel_depth = depth * 0.25
    c.materials.append(m)
    o = bpy.data.objects.new("text", c)
    bpy.context.collection.objects.link(o)
    o.location = at
    o.rotation_euler = rot
    o.parent = parent
    return o


def group(parts, at=(0, 0, 0), rot=(0, 0, 0), scale=1):
    e = bpy.data.objects.new("group", None)
    bpy.context.collection.objects.link(e)
    for p in parts:
        if p.parent is None:
            p.parent = e
    e.location = at
    e.rotation_euler = rot
    e.scale = (scale,) * 3
    return e


def new(make):
    before = set(bpy.data.objects)
    make()
    return [o for o in bpy.data.objects if o not in before]


def rounded(w, h, r, n=10):
    return [
        (sx * (w / 2 - r) + r * math.cos(a), sy * (h / 2 - r) + r * math.sin(a))
        for sx, sy, s in ((1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270))
        for a in (D(s + 90 * i / n) for i in range(n + 1))
    ]


def card(face, suit, isred, at, rot):
    m = crimson() if isred else ink()
    base = slab(rounded(1.26, 1.76, 0.09), 0.014, paper(), bevel=0.003)
    z = 0.0155
    parts = [base, text(suit, 1.5, (0, 0.02, z), m, font=SYMBOL)]
    for s in (1, -1):
        parts += [
            text(face, 0.26, (-0.48 * s, 0.7 * s, z), m, (0, 0, 0 if s > 0 else math.pi)),
            text(suit, 0.4, (-0.48 * s, 0.46 * s, z), m, (0, 0, 0 if s > 0 else math.pi), SYMBOL),
        ]
    return group(parts, at, rot)


def chip(color, at, turn=0):
    body = mat("clay" + color, color, 0, 0.5, bump=0.12, scale=90)
    parts = [cyl(0.6, 0.12, m=body, bevel=0.018)]
    for i in range(6):
        a = i * math.pi / 3
        parts.append(
            cube(
                (0.17, 0.22, 0.122),
                (math.cos(a) * 0.513, math.sin(a) * 0.513, 0),
                mat("clayW", "#e6dfcf", 0, 0.5, bump=0.12, scale=90),
                0.012,
                (0, 0, a),
            )
        )
    parts += [
        ring(0.37, 0.008, (0, 0, 0.061), brass()),
        text("F", 0.4, (0, 0, 0.062), brass(), font=BRAND),
    ]
    return group(parts, at, (0, 0, turn))


def die(m, pip, at, rot, s=1):
    b = cube((s, s, s), m=m, bevel=0.13 * s, seg=8)
    parts = [b]
    o = 0.25 * s
    e = 0.5 * s
    spots = {
        1: [(0, 0)],
        2: [(-o, -o), (o, o)],
        3: [(-o, -o), (0, 0), (o, o)],
        4: [(-o, -o), (o, o), (-o, o), (o, -o)],
        5: [(-o, -o), (o, o), (-o, o), (o, -o), (0, 0)],
        6: [(-o, -o), (o, o), (-o, o), (o, -o), (-o, 0), (o, 0)],
    }
    for n, f in (
        (6, lambda a, b: (a, b, e)),
        (1, lambda a, b: (a, b, -e)),
        (2, lambda a, b: (a, -e, b)),
        (5, lambda a, b: (a, e, b)),
        (3, lambda a, b: (e, a, b)),
        (4, lambda a, b: (-e, a, b)),
    ):
        for a, c in spots[n]:
            p = f(a, c)
            k = max(range(3), key=lambda i: abs(p[i]))
            q = ball(0.088 * s, p, pip)
            q.scale = [0.16 if i == k else 1 for i in range(3)]
            parts.append(q)
    return group(parts, at, rot)


WHEEL = [
    0,
    28,
    9,
    26,
    30,
    11,
    7,
    20,
    32,
    17,
    5,
    22,
    34,
    15,
    3,
    24,
    36,
    13,
    1,
    "00",
    27,
    10,
    25,
    29,
    12,
    8,
    19,
    31,
    18,
    6,
    21,
    33,
    16,
    4,
    23,
    35,
    14,
    2,
]


# Each scene builds its object on a floor at z=0 and says where the camera is: from, at, lens, f-stop.
def dice():
    die(black(), ivory(), (-0.45, 0.1, 0.5), (0, 0, D(28)))
    die(red(), ivory(), (0.85, -0.35, 0.5), (D(90), 0, D(-22)))
    return (1.2, -5.6, 3), (0.2, -0.1, 0.42), 70, 3


def blackjack():
    card("A", "♠", False, (-0.42, 0.05, 0.02), (0, 0, D(17)))
    card("K", "♥", True, (0.38, -0.12, 0.05), (D(2), D(-1), D(-9)))
    for i, c in enumerate(("#15171a", "#7d1016", "#15171a")):
        chip(c, (1.75, 0.75, 0.06 + i * 0.125), i)
    return (0.5, -4.4, 4.4), (0.42, 0.12, 0), 54, 4


def roulette():
    parts = [
        lathe([(2.95, 0.0), (3.0, 0.34), (2.8, 0.46), (2.55, 0.34), (2.3, 0.2)], wood()),
        lathe([(2.32, 0.2), (2.26, 0.24), (2.2, 0.2)], brass()),
        cyl(1.35, 0.12, (0, 0, 0.1), wood()),
        lathe([(1.35, 0.15), (0.9, 0.28), (0.45, 0.5), (0.2, 0.62)], wood()),
        lathe(
            [
                (0.24, 0.55),
                (0.26, 0.72),
                (0.1, 0.82),
                (0.13, 1.0),
                (0.2, 1.12),
                (0.1, 1.24),
                (0, 1.26),
            ],
            brass(),
        ),
    ]
    step = 2 * math.pi / 38
    for i, n in enumerate(WHEEL):
        a = i * step
        m = green() if n in (0, "00") else (black() if i % 2 else red())
        w = [
            (r * math.cos(t), r * math.sin(t))
            for r, t in [
                (1.83, -step / 2),
                (2.21, -step / 2),
                (2.21, 0),
                (2.21, step / 2),
                (1.83, step / 2),
                (1.83, 0),
            ]
        ]
        parts += [
            slab(w, 0.03, m, (0, 0, 0.19), (0, 0, a), 0.002),
            slab(
                [
                    (x, y)
                    for x, y in [
                        (1.38, -step * 0.68),
                        (1.8, -step * 0.9),
                        (1.8, step * 0.9),
                        (1.38, step * 0.68),
                    ]
                ],
                0.02,
                m,
                (0, 0, 0.1),
                (0, 0, a),
                0.002,
            ),
            cube(
                (0.5, 0.012, 0.1),
                (math.cos(a + step / 2) * 1.6, math.sin(a + step / 2) * 1.6, 0.17),
                brass(),
                0.003,
                (0, 0, a + step / 2),
            ),
            text(
                n,
                0.19,
                (math.cos(a) * 2.02, math.sin(a) * 2.02, 0.224),
                paper(),
                (0, 0, a - math.pi / 2),
                "C:/Windows/Fonts/arialbd.ttf",
            ),
        ]
    for a in (0, 1):
        parts.append(cyl(0.035, 1.5, (0, 0, 0.92), brass(), 0.005, (0, D(90), a * math.pi / 2)))
    parts.append(ball(0.085, (math.cos(-1.32) * 1.62, math.sin(-1.32) * 1.62, 0.21), ivory()))
    group(parts, (0, 0, 0), (0, 0, 0.1))
    return (1.5, -5.2, 2.7), (0.2, -0.72, 0.2), 62, 2.8


def mines():
    b = mat("iron", "#15171a", 0.6, 0.42, bump=0.35, scale=9, mix="#2a2320")
    ball(1.2, (0, 0, 1.45), b)
    ring(1.205, 0.035, (0, 0, 1.45), b, (D(14), D(8), 0))
    for i in range(26):
        z = 1 - (i + 0.5) * 2 / 26
        a = i * 2.39996
        v = Vector((math.cos(a) * math.sqrt(1 - z * z), math.sin(a) * math.sqrt(1 - z * z), z))
        r = v.to_track_quat("Z", "Y").to_euler()
        c = Vector((0, 0, 1.45))
        cyl(0.13, 0.1, c + v * 1.21, dark(), 0.02, r, 48)
        cyl(0.075, 0.3, c + v * 1.35, dark(), 0.025, r, 48, 0.06)
    return (1.6, -6.4, 2.1), (0.05, 0, 1.36), 50, 3


def slots():
    frame = dark()
    for x in (-1.22, 0, 1.22):
        cyl(1.35, 1.08, (x, 0.85, 1.3), paper(), 0.02, (0, D(90), 0))
        for k, (s, m, f, z) in enumerate(
            (("7", crimson(), FONT, 1.0), ("♦", ink(), SYMBOL, 0.95), ("♣", ink(), SYMBOL, 0.95))
        ):
            for t in ((0, -1, 1)[k],):
                a = D(t * 47)
                text(
                    s,
                    z,
                    (x, 0.85 - math.cos(a) * 1.358, 1.3 + math.sin(a) * 1.358),
                    m,
                    (D(90) - a, 0, 0),
                    f,
                    0.004,
                )
    for x in (-1.83, -0.61, 0.61, 1.83):
        cube((0.12, 0.5, 2.6), (x, -0.38, 1.3), brass(), 0.04)
    for z in (0.12, 2.48):
        cube((3.9, 0.7, 0.34), (0, -0.36, z), frame, 0.07)
    cube((3.62, 0.015, 0.02), (0, -0.62, 1.3), crimson(), 0.004)
    return (1.5, -5.9, 2.2), (0.08, 0, 1.28), 58, 4


def crash():
    s = mat("hull", "#c9cdd3", 1, 0.28, bump=0.05, scale=6, stretch=(1, 1, 0.3))
    o = [
        lathe(
            [
                (0.40, 0),
                (0.5, 0.5),
                (0.53, 1.4),
                (0.5, 2.5),
                (0.38, 3.3),
                (0.2, 3.85),
                (0.05, 4.12),
                (0, 4.15),
            ],
            s,
        ),
        lathe([(0.401, 3.2), (0.39, 3.27), (0.215, 3.82), (0.06, 4.13), (0, 4.17)], black()),
        lathe([(0.3, 0.06), (0.22, -0.06), (0.34, -0.34)], dark()),
    ]
    for z in (0.62, 1.5, 2.45):
        o.append(ring({0.62: 0.512, 1.5: 0.531, 2.45: 0.505}[z], 0.012, (0, 0, z), dark()))
    for i in range(4):
        o.append(
            slab(
                [(0.42, 0.0), (1.0, -0.38), (1.02, 0.02), (0.5, 1.05)],
                0.05,
                black(),
                (0, 0, 0),
                (D(90), 0, i * math.pi / 2 + 0.5),
                0.02,
            )
        )
    o.append(cyl(0.16, 0.04, (0.0, -0.512, 2.2), black(), 0.01, (D(90), 0, 0)))
    o.append(ring(0.17, 0.03, (0, -0.515, 2.2), chrome(), (D(90), 0, 0)))
    return o


def launch():
    group(crash(), (0, 0, 0.5), (0, 0, D(-12)), 0.86)
    cyl(1.5, 0.16, (0, 0, 0.08), dark(), 0.03)
    cyl(0.5, 0.1, (0, 0, 0.2), black(), 0.02)
    return (2.2, -8.2, 1.35), (0.05, 0, 2.15), 46, 4


def sprite():
    group(crash(), (0, 0, 0), (0, 0, D(-12)))
    return (0, -14, 2.0), (0, 0, 1.9), 85, 0


def heist():
    c = steel()
    parts = [
        cyl(1.9, 0.5, (0, 0, 0), c, 0.05),
        ring(1.56, 0.025, (0, 0, 0.25), dark()),
        cyl(1.1, 0.1, (0, 0, 0.28), dark(), 0.03),
    ]
    for i in range(16):
        a = i * math.pi / 8
        parts += [
            cyl(0.095, 0.08, (math.cos(a) * 1.72, math.sin(a) * 1.72, 0.28), chrome(), 0.02, n=6)
        ]
    parts += [
        ring(0.72, 0.06, (0, 0, 0.72), chrome()),
        cyl(0.17, 0.7, (0, 0, 0.55), chrome(), 0.04),
    ] + [
        cyl(0.045, 1.9, (0, 0, 0.72), chrome(), 0.01, (0, D(90), i * math.pi / 3 + 0.2))
        for i in range(3)
    ]
    for i in range(6):
        a = i * math.pi / 3 + 0.2
        parts.append(ball(0.095, (math.cos(a) * 0.96, math.sin(a) * 0.96, 0.72), black()))
    group(parts, (0, 0, 1.95), (D(90), 0, D(-24)))
    cube((9, 0.8, 7), (0, 1.0, 3), mat("wall", "#1b1d20", 0.4, 0.5, bump=0.2, scale=6), 0.02)
    return (-1.4, -6.6, 2.5), (0.05, -0.2, 1.9), 52, 4


def derby():
    pts = [
        (math.sin(t) * (0.92 - 0.16 * max(0, -math.cos(t) - 0.2)), -math.cos(t) * 1.12 * (-1), 0)
        for t in (D(-142 + 284 * i / 16) for i in range(17))
    ]
    old = mat("shoe", "#7c7f84", 1, 0.38, bump=0.5, scale=7, mix="#5a4636")
    a = tube(pts, 0.19, old, scale=(1, 1, 0.42))
    parts = [a]
    for t in (-105, -82, -59, -36, 36, 59, 82, 105):
        parts.append(
            cube(
                (0.055, 0.13, 0.05),
                (math.sin(D(t)) * 0.93, math.cos(D(t)) * 1.12, 0.085),
                ink(),
                0.008,
                (0, 0, -D(t)),
            )
        )
    g = group(parts, (0, 0.35, 1.0), (D(72), D(0), D(12)))
    return (0.9, -5.4, 1.75), (0.05, 0.2, 0.98), 50, 3.2


def coinflip():
    coin((0, 0, 1.18), (D(90), 0, D(-24)), 1.12)
    return (0.8, -5, 1.7), (0.02, 0, 1.12), 50, 3


def coin(at, rot, s=1):
    g = gold()
    parts = [
        cyl(1, 0.13, m=g, bevel=0.015),
        ring(0.93, 0.045, (0, 0, 0.055), g),
        ring(0.93, 0.045, (0, 0, -0.055), g),
        ring(0.76, 0.01, (0, 0, 0.066), g),
        text("F", 1.1, (0, -0.02, 0.066), shine(), font=BRAND, depth=0.03),
    ]
    for i in range(120):
        a = i * math.pi / 60
        parts.append(cube((0.012, 0.022, 0.115), (math.cos(a), math.sin(a), 0), g, 0, (0, 0, a)))
    return group(parts, at, rot, s)


def flyxcoin():
    random.seed(2)
    for i in range(7):
        coin(
            (
                random.uniform(-0.05, 0.05) - 0.55,
                random.uniform(-0.04, 0.04) + 0.3,
                0.07 + i * 0.138,
            ),
            (0, 0, i),
            1,
        )
    for i in range(3):
        coin((random.uniform(-0.04, 0.04) + 1.35, 0.62, 0.07 + i * 0.138), (0, 0, i * 2), 1)
    coin((0.62, -0.72, 0.98), (D(78), D(4), D(-14)), 1)
    return (0.9, -5.6, 2.3), (0.22, 0, 0.78), 50, 3


def jackpot():
    random.seed(5)
    for x, y, n, c in (
        (-1.3, 0.3, 6, "#15171a"),
        (0, 0.75, 11, "#7d1016"),
        (1.35, 0.4, 8, "#15171a"),
        (-0.45, -0.65, 3, "#e6dfcf"),
        (0.85, -0.75, 4, "#7d1016"),
    ):
        for i in range(n):
            chip(
                c,
                (
                    x + random.uniform(-0.03, 0.03),
                    y + random.uniform(-0.03, 0.03),
                    0.06 + i * 0.123,
                ),
                random.uniform(0, 6),
            )
    return (1.2, -5.8, 2.5), (0.05, 0.1, 0.55), 60, 3


def war():
    def sword():
        cube((0.22, 0.035, 2.7), (0, 0, 1.75), steel(), 0.0)
        slab(
            [(-0.11, 0), (0.11, 0), (0, 0.42)],
            0.035,
            steel(),
            (0, 0.0175, 3.1),
            (D(90), 0, 0),
            0.004,
        )
        cube((0.05, 0.045, 2.4), (0, 0, 1.6), dark(), 0.01)
        cube((0.95, 0.13, 0.11), (0, 0, 0.38), brass(), 0.04)
        cyl(0.075, 0.62, (0, 0, 0.03), mat("grip", "#2a0d0c", 0, 0.6, bump=0.6, scale=30), 0.01)
        ball(0.13, (0, 0, -0.33), brass())

    group(new(sword), (-1.0, 0, 0.62), (0, D(34), 0))
    group(new(sword), (1.0, 0.12, 0.62), (0, D(-34), 0))
    return (0.6, -6.6, 1.9), (0, 0, 1.75), 44, 3.5


def rps():
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6, radius=0.72, location=(-1.15, 0, 0.5))
    r = done(bpy.context.object, mat("stone", "#5a5c5f", 0, 0.85, bump=0.6, scale=7, mix="#3a3b3d"))
    r.scale = (1.15, 0.9, 0.78)
    r.rotation_euler = (0.2, 0.1, 0.5)
    t = bpy.data.textures.new("rock", "CLOUDS")
    t.noise_scale = 0.7
    d = r.modifiers.new("d", "DISPLACE")
    d.texture = t
    d.strength = 0.42
    d.mid_level = 0.5
    bpy.ops.mesh.primitive_grid_add(
        x_subdivisions=60, y_subdivisions=80, size=1, location=(0.45, 1.0, 0.75)
    )
    s = done(bpy.context.object, paper())
    s.scale = (1.3, 1.75, 1)
    s.rotation_euler = (D(58), 0, D(-10))
    t2 = bpy.data.textures.new("fold", "CLOUDS")
    t2.noise_scale = 0.8
    d = s.modifiers.new("d", "DISPLACE")
    d.texture = t2
    d.strength = 0.3

    def half(k):
        slab(
            [(-0.09, -0.1), (0.09, -0.1), (0.1, 0.7), (0.015, 1.35), (-0.03, 1.35), (-0.09, 0.8)],
            0.03,
            steel(),
            (0, 0, 0),
            (0, 0, 0),
            0.004,
        )
        tube([(0, -0.05, 0.015), (k * 0.1, -0.35, 0.015)], 0.045, black())
        ring(0.22, 0.055, (k * 0.22, -0.62, 0.015), black(), scale=(1, 1.35, 0.8))

    p = [
        group(new(lambda: half(-1)), (0, 0, 0), (0, 0, D(17))),
        group(new(lambda: half(1)), (0, 0, 0.035), (0, 0, D(-17))),
        cyl(0.06, 0.1, (0, 0, 0.03), chrome(), 0.01),
    ]
    group(p, (1.0, -0.75, 0.1), (0, 0, D(-34)), 1)
    return (0.5, -5.4, 3.3), (0.1, 0.1, 0.42), 50, 4


def tictactoe():
    for i in (-0.72, 0.72):
        cube((0.05, 4.3, 0.03), (i, 0, 0.015), dark(), 0.005)
        cube((4.3, 0.05, 0.03), (0, i, 0.015), dark(), 0.005)

    def x(at, z=0):
        return group(
            [
                cube((1.05, 0.22, 0.2), m=black(), bevel=0.05, rot=(0, 0, D(45))),
                cube((1.05, 0.22, 0.2), m=black(), bevel=0.05, rot=(0, 0, D(-45))),
            ],
            (at[0] * 1.44, at[1] * 1.44, 0.13),
            (0, 0, z),
        )

    for a in ((0, 0), (-1, 1), (1, 0)):
        x(a, 0.04)
    for a in ((-1, 0), (0, 1), (1, -1)):
        ring(0.36, 0.11, (a[0] * 1.44, a[1] * 1.44, 0.12), steel())
    return (1.9, -4.8, 3.6), (0.05, -0.05, 0), 58, 3


def lottery():
    random.seed(8)
    spots = [
        (-1.25, -0.1, 0.5),
        (-0.15, -0.45, 0.5),
        (1.0, -0.2, 0.5),
        (-0.7, 0.75, 0.5),
        (0.45, 0.65, 0.5),
        (1.55, 0.7, 0.5),
        (-0.42, 0.12, 1.3),
        (0.62, 0.12, 1.3),
    ]
    for i, p in enumerate(spots):
        c = (ivory, red, black, black, ivory, red, black, ivory)[i]()
        plate, num = (ivory() if c.name != "ivory" else ink()), (7, 32, 14, 45, 3, 21, 50, 19)[i]
        v = Vector((0.3, -5.6, 2.5)) - Vector(p)
        v = (
            v.normalized() + Vector((random.uniform(-0.25, 0.25), 0, random.uniform(-0.2, 0.2)))
        ).normalized()
        q = v.to_track_quat("Z", "Y").to_euler()
        ball(0.5, p, c)
        disc = cyl(0.24, 0.02, Vector(p) + v * 0.4935, ivory(), 0.004, q)
        text(num, 0.27, Vector(p) + v * 0.5045, ink(), q)
    return (0.4, -5.9, 2.4), (0.12, 0, 0.8), 52, 3.2


def miner():
    def pick():
        tube(
            [(-1.45, 0, -0.42), (-0.8, 0, -0.06), (0, 0, 0.06), (0.8, 0, -0.06), (1.45, 0, -0.42)],
            0.1,
            steel(),
            scale=(1, 1, 1),
        )
        cube((0.42, 0.3, 0.34), (0, 0, 0.04), dark(), 0.05)
        cyl(0.085, 3.0, (0, 0, -1.4), wood(), 0.02)

    group(new(pick), (0.1, 0.3, 2.45), (0, D(24), D(-16)))
    random.seed(3)
    for i in range(26):
        s = random.uniform(0.14, 0.42)
        bpy.ops.mesh.primitive_ico_sphere_add(
            subdivisions=2,
            radius=s,
            location=(random.uniform(-2, 1.9), random.uniform(-0.7, 1.5), s * 0.6),
        )
        o = bpy.context.object
        for v in o.data.vertices:
            v.co *= random.uniform(0.78, 1.16)
        done(
            o,
            brass() if i % 4 == 0 else mat("ore", "#26282b", 0.2, 0.6, bump=0.6, scale=10),
            smooth=False,
        )
    return (0.9, -6.2, 2.0), (0.2, 0.2, 1.45), 44, 3.5


def padlock():
    cube((1.7, 0.62, 1.4), (0, 0, 0.72), steel(), 0.13, seg=8)
    tube(
        [
            (-0.52, 0, 1.3),
            (-0.52, 0, 1.75),
            (-0.36, 0, 2.2),
            (0, 0, 2.38),
            (0.36, 0, 2.2),
            (0.52, 0, 1.75),
            (0.52, 0, 1.3),
        ],
        0.125,
        chrome(),
    )
    cyl(0.27, 0.05, (0, -0.32, 0.74), brass(), 0.015, (D(90), 0, 0))
    cyl(0.075, 0.06, (0, -0.335, 0.8), ink(), 0, (D(90), 0, 0))
    cube((0.055, 0.06, 0.2), (0, -0.335, 0.68), ink(), 0)
    return (1.7, -5.2, 1.9), (0.02, 0, 1.2), 48, 3.5


def hall():
    s = mat("silver", "#d9d6cf", 1, 0.1, bump=0.02, scale=12)
    lathe(
        [
            (0.62, 0.32),
            (0.6, 0.38),
            (0.3, 0.48),
            (0.13, 0.7),
            (0.11, 1.0),
            (0.2, 1.14),
            (0.55, 1.34),
            (0.84, 1.8),
            (0.93, 2.5),
            (0.97, 2.62),
            (0.9, 2.6),
            (0.82, 1.95),
            (0.4, 1.4),
            (0, 1.32),
        ],
        s,
    )
    cube((1.5, 1.5, 0.32), (0, 0, 0.16), black(), 0.04)
    for k in (-1, 1):
        tube(
            [
                (k * 0.86, 0, 2.4),
                (k * 1.3, 0, 2.42),
                (k * 1.42, 0, 2.05),
                (k * 1.1, 0, 1.68),
                (k * 0.7, 0, 1.55),
            ],
            0.055,
            s,
        )
    return (1.2, -6.4, 2.2), (0, 0, 1.4), 52, 3.5


def face(big, size, small):
    g = gold()
    coin_ = [
        cyl(1, 0.13, m=g, bevel=0.015),
        ring(0.93, 0.045, (0, 0, 0.055), g),
        ring(0.76, 0.01, (0, 0, 0.066), g),
        text(big, size, (0, 0.1, 0.066), shine(), font=BRAND, depth=0.03),
        text(small, 0.2, (0, -0.5, 0.066), shine(), font=BRAND, depth=0.012),
    ]
    group(coin_, (0, 0, 0), (D(90), 0, 0))
    return (0, -8, 0), (0, 0, 0), 128, 0


def heads():
    return face("F", 0.95, "HEADS")


def tails():
    return face("FLX", 0.55, "TAILS")


def mine():
    mines()
    return (1.6, -6.4, 2.1), (0, 0, 1.45), 78, 0


def rock():
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=6, radius=0.8)
    r = done(bpy.context.object, mat("stone", "#77797c", 0, 0.85, bump=0.6, scale=7, mix="#505255"))
    r.scale = (1.15, 0.9, 0.85)
    r.rotation_euler = (0.2, 0.1, 0.5)
    t = bpy.data.textures.new("rock", "CLOUDS")
    t.noise_scale = 0.7
    d = r.modifiers.new("d", "DISPLACE")
    d.texture = t
    d.strength = 0.42
    d.mid_level = 0.5
    return (0.6, -6, 1.8), (0, 0, 0), 92, 0


def sheet():
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=80, size=1)
    s = done(bpy.context.object, paper())
    s.scale = (1.4, 1.85, 1)
    s.rotation_euler = (D(70), 0, D(-14))
    t2 = bpy.data.textures.new("fold", "CLOUDS")
    t2.noise_scale = 0.8
    d = s.modifiers.new("d", "DISPLACE")
    d.texture = t2
    d.strength = 0.4
    return (0.4, -6, 1), (0, 0, 0), 92, 0


def scissors():
    def half(k):
        slab(
            [(-0.09, -0.1), (0.09, -0.1), (0.1, 0.7), (0.015, 1.35), (-0.03, 1.35), (-0.09, 0.8)],
            0.03,
            steel(),
            (0, 0, 0),
            (0, 0, 0),
            0.004,
        )
        tube([(0, -0.05, 0.015), (k * 0.1, -0.35, 0.015)], 0.045, red())
        ring(0.22, 0.055, (k * 0.22, -0.62, 0.015), red(), scale=(1, 1.35, 0.8))

    p = [
        group(new(lambda: half(-1)), (0, 0, 0), (0, 0, D(17))),
        group(new(lambda: half(1)), (0, 0, 0.035), (0, 0, D(-17))),
        cyl(0.06, 0.1, (0, 0, 0.03), chrome(), 0.01),
    ]
    group(p, (0, 0, -0.2), (D(76), 0, D(0)), 1)
    return (0.4, -6, 1), (0, 0, 0.02), 88, 0


SCENES = dict(
    heads=heads,
    tails=tails,
    mine=mine,
    rock=rock,
    paper=sheet,
    scissors=scissors,
    dice=dice,
    blackjack=blackjack,
    roulette=roulette,
    mines=mines,
    slots=slots,
    crash=launch,
    rocket=sprite,
    heist=heist,
    derby=derby,
    coinflip=coinflip,
    flyxcoin=flyxcoin,
    jackpot=jackpot,
    war=war,
    rps=rps,
    tictactoe=tictactoe,
    lottery=lottery,
    miner=miner,
    security=padlock,
    hall=hall,
)


def area(at, to, size, power, color=(1, 1, 1), size_y=None):
    l = bpy.data.lights.new("a", "AREA")
    l.energy = power
    l.color = color
    l.size = size
    l.shape = "RECTANGLE"
    l.size_y = size_y or size
    o = bpy.data.objects.new("a", l)
    bpy.context.collection.objects.link(o)
    o.location = at
    o.rotation_euler = (Vector(to) - Vector(at)).to_track_quat("-Z", "Y").to_euler()


def shoot(name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    cut = name in ("rocket", "heads", "tails", "mine", "rock", "paper", "scissors")
    p = bpy.context.preferences.addons["cycles"].preferences
    p.compute_device_type = "OPTIX"
    p.get_devices()
    for d in p.devices:
        d.use = d.type == "OPTIX"
    s.render.engine = "CYCLES"
    s.cycles.device = "GPU"
    s.cycles.samples = SAMPLES
    s.cycles.use_denoising = True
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
    l.new(lit.outputs[0], mix.inputs[1])
    l.new(seen.outputs[0], mix.inputs[2])
    l.new(mix.outputs[0], n["World Output"].inputs[0])
    frm, to, lens, stop = SCENES[name]()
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
    o = bpy.data.objects.new("c", c)
    bpy.context.collection.objects.link(o)
    s.camera = o
    o.location = frm
    o.rotation_euler = (Vector(to) - Vector(frm)).to_track_quat("-Z", "Y").to_euler()
    c.lens = lens
    if stop:
        c.dof.use_dof = True
        c.dof.aperture_fstop = stop * 0.32
        c.dof.focus_distance = (Vector(to) - Vector(frm)).length - 0.5
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = 0.35
    s.render.resolution_x, s.render.resolution_y = (
        (220, 440) if name == "rocket" else (CUT, CUT) if cut else (W, H)
    )
    s.render.film_transparent = cut
    s.render.image_settings.file_format = "WEBP"
    s.render.image_settings.quality = 84
    s.render.image_settings.color_mode = "RGBA" if cut else "RGB"
    s.render.filepath = os.path.join(OUT, name + ".webp")
    bpy.ops.render.render(write_still=True)


for name in ONLY or SCENES:
    try:
        shoot(name)
        print("SHOT", name, flush=True)
    except Exception as e:
        import traceback

        traceback.print_exc()
        print("FAILED", name, repr(e), flush=True)
