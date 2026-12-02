# Мишень и дротик для дартса: Blender, экспорт FBX под Unity и предпросмотр.
# Запуск: NT_OUT=<папка> [NT_FACE=<face.png из make_face.py>] blender -b --python build_darts.py
# Мишень: плоский диск с лицом по зонам очков (текстура make_face.py, без секторов, проволоки и номеров), корпус и
# толстое тёмное кольцо по краю. Размеры увеличены в S раз для читаемости на экране.
import bpy, bmesh, math, os, mathutils

OUT = os.environ["NT_OUT"]
FACE = os.environ.get("NT_FACE")
os.makedirs(OUT, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

S = 1.6
R_BOARD = 0.2255 * S          # DartsTuning.BoardRadius
DEPTH = 0.040 * S


def mat(name, color, rough=0.6, metal=0.0, image=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Base Color"].default_value = (*color, 1)
    if image:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(image)
        nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    m.diffuse_color = (*color, 1)
    return m


M_FACE = mat("DB_Face", (0.8, 0.8, 0.8), 0.9, image=FACE)
M_BODY = mat("DB_Body", (0.16, 0.10, 0.05), 0.8)
M_RING = mat("DB_CatchRing", (0.035, 0.035, 0.04), 0.7)
M_TUNGSTEN = mat("DT_Tungsten", (0.42, 0.43, 0.47), 0.22, 0.95)
M_BRASS = mat("DT_Brass", (0.80, 0.56, 0.16), 0.3, 0.95)
M_STEEL = mat("DT_Steel", (0.78, 0.79, 0.83), 0.2, 0.95)
M_SHAFT = mat("DT_Shaft", (0.05, 0.05, 0.06), 0.45)
M_FLIGHT_BLUE = mat("DT_FlightBlue", (0.05, 0.22, 0.80), 0.55)      # синий ракетки понга
M_FLIGHT_WHITE = mat("DT_FlightWhite", (0.93, 0.93, 0.95), 0.55)
M_FLIGHT_DARK = mat("DT_FlightDark", (0.05, 0.05, 0.07), 0.55)

def build_board():
    """лицо мишени: диск в плоскости XZ (верх = +Z) с плоской развёрткой под квадратную текстуру"""
    me = bpy.data.meshes.new("Board")
    bm = bmesh.new()
    n = 128
    centre = bm.verts.new((0.0, 0.0, 0.0))
    rim = [bm.verts.new((R_BOARD * math.sin(2 * math.pi * k / n), 0.0, R_BOARD * math.cos(2 * math.pi * k / n))) for k in range(n)]
    for k in range(n):
        bm.faces.new((centre, rim[k], rim[(k + 1) % n]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    uv = bm.loops.layers.uv.verify()
    for f in bm.faces:
        for l in f.loops:
            l[uv].uv = (l.vert.co.x / (2 * R_BOARD) + 0.5, l.vert.co.z / (2 * R_BOARD) + 0.5)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(M_FACE)
    o = bpy.data.objects.new("Board", me)
    bpy.context.collection.objects.link(o)
    for p in me.polygons:                       # нормали лицом к зрителю (-Y)
        if p.normal.y > 0:
            p.flip()
    me.update()
    return o


def box(name, size, loc, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(scale=True, rotation=True)
    o.data.materials.append(material)
    return o


def join(objs, name):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.join()
    r = bpy.context.active_object
    r.name = name
    return r


def body():
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=R_BOARD, depth=DEPTH, location=(0, DEPTH / 2 + 0.002, 0), rotation=(math.pi / 2, 0, 0))
    o = bpy.context.active_object
    o.name = "body"
    o.data.materials.append(M_BODY)
    return o


def catch_ring():
    """толстое тёмное кольцо вокруг мишени (как у настоящих)"""
    bpy.ops.mesh.primitive_torus_add(major_radius=R_BOARD + 0.004 * S, minor_radius=0.011 * S, major_segments=96, minor_segments=14,
                                     location=(0, -0.002 * S, 0), rotation=(math.pi / 2, 0, 0))
    o = bpy.context.active_object
    o.name = "ring"
    o.data.materials.append(M_RING)
    return o


board = build_board()
board_obj = join([board, body(), catch_ring()], "Board")
try:
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(35))
except Exception:
    bpy.ops.object.shade_smooth()


# ---------------- дротик (острие к +Y, начало координат в острие) ----------------
def lathe(name, profile, material, segments=40):
    """тело вращения вокруг оси Y по профилю [(y, радиус), ...]"""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    verts = [bm.verts.new((r, y, 0)) for (y, r) in profile]
    for a, b in zip(verts, verts[1:]):
        bm.edges.new((a, b))
    bmesh.ops.spin(bm, geom=list(bm.verts) + list(bm.edges), axis=(0, 1, 0), cent=(0, 0, 0), angle=math.pi * 2, steps=segments)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(o)
    o.data.materials.append(material)
    return o


def flight_width(t):
    """полуширина лопасти (доля от максимума) по длине t: 0 у ствола … 1 сзади; заострена спереди, закруглена сзади"""
    if t < 0.62:
        return 0.16 + 0.84 * math.sin(math.pi / 2 * (t / 0.62)) ** 1.5
    u = (t - 0.62) / 0.38
    return math.sqrt(max(0.0, 1.0 - u * u)) * 0.94 + 0.06 * (1 - u)


def flight(index, y, length, mats):
    """оперение «стандарт»: плавный контур, продольные полосы синяя, белая, синяя и тонкая белая кромка"""
    n = 28
    r_max = 0.0175 * S
    bands = [(0.0, 0.34, 0), (0.34, 0.56, 1), (0.56, 0.90, 0), (0.90, 1.0, 1)]
    bm = bmesh.new()
    for (lo, hi, slot) in bands:
        for i in range(n):
            t0, t1 = i / n, (i + 1) / n
            w0, w1 = flight_width(t0) * r_max, flight_width(t1) * r_max
            q = [bm.verts.new((w0 * lo, y - length * t0, 0)), bm.verts.new((w1 * lo, y - length * t1, 0)),
                 bm.verts.new((w1 * hi, y - length * t1, 0)), bm.verts.new((w0 * hi, y - length * t0, 0))]
            f = bm.faces.new(q)
            f.material_index = slot
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new("flight%d" % index)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mats[0])
    me.materials.append(mats[1])
    o = bpy.data.objects.new("flight%d" % index, me)
    bpy.context.collection.objects.link(o)
    bpy.context.view_layer.objects.active = o
    sol = o.modifiers.new("s", "SOLIDIFY")
    sol.thickness = 0.0007 * S
    bpy.ops.object.modifier_apply(modifier="s")
    o.rotation_euler = (0, index * math.pi / 2 + math.pi / 4, 0)
    bpy.ops.object.transform_apply(rotation=True)
    return o


dart_parts = []
tip_len, barrel_len, shaft_len = 0.030 * S, 0.046 * S, 0.036 * S
dart_parts.append(lathe("tip", [(-tip_len, 0.0026 * S), (-tip_len * 0.35, 0.0016 * S), (0.0, 0.00005 * S)], M_STEEL, 28))
# вольфрамовый ствол «торпеда» с накаткой: сужение спереди и сзади, мелкие канавки
y0 = -tip_len
prof = [(y0, 0.0026 * S), (y0 - 0.004 * S, 0.0036 * S), (y0 - 0.008 * S, 0.0041 * S)]
grip_start, grip_len, notches = y0 - 0.010 * S, 0.028 * S, 22
for k in range(notches):
    ya = grip_start - grip_len * k / notches
    prof += [(ya, 0.0043 * S), (ya - 0.20 * grip_len / notches, 0.0043 * S), (ya - 0.38 * grip_len / notches, 0.0038 * S),
             (ya - 0.62 * grip_len / notches, 0.0038 * S), (ya - 0.80 * grip_len / notches, 0.0043 * S)]
prof += [(y0 - barrel_len + 0.005 * S, 0.0040 * S), (y0 - barrel_len, 0.0030 * S)]
dart_parts.append(lathe("barrel", prof, M_TUNGSTEN, 36))
for ring_y in (y0 - 0.0075 * S, y0 - barrel_len + 0.004 * S):       # латунные кольца на концах ствола
    dart_parts.append(lathe("ring", [(ring_y, 0.0044 * S), (ring_y - 0.0022 * S, 0.0044 * S)], M_BRASS, 36))
ys = y0 - barrel_len                                               # хвостовик: гладкая трубка, пара тонких канавок, кольцо
r_sh = 0.0030 * S
sprof = [(ys, r_sh * 1.15), (ys - 0.0025 * S, r_sh)]
for yy in (0.008, 0.013):                                          # две тонкие канавки у ствола
    sprof += [(ys - yy * S, r_sh), (ys - (yy + 0.0007) * S, r_sh * 0.82), (ys - (yy + 0.0014) * S, r_sh)]
sprof += [(ys - shaft_len + 0.006 * S, r_sh), (ys - shaft_len + 0.0035 * S, r_sh * 1.22),
          (ys - shaft_len, r_sh * 1.22), (ys - shaft_len - 0.002 * S, r_sh)]
dart_parts.append(lathe("shaft", sprof, M_SHAFT, 32))
fy = ys - shaft_len + 0.004 * S
for k in range(4):
    dart_parts.append(flight(k, fy, 0.034 * S, (M_FLIGHT_BLUE, M_FLIGHT_WHITE)))
dart_obj = join(dart_parts, "Dart")
bpy.ops.object.select_all(action="DESELECT")
dart_obj.select_set(True)
bpy.context.view_layer.objects.active = dart_obj
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
try:
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(40))
except Exception:
    bpy.ops.object.shade_smooth()


def export(obj, fname):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    loc = obj.location.copy()
    obj.location = (0, 0, 0)
    bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, fname), use_selection=True, object_types={"MESH"},
                             apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
                             bake_space_transform=True, path_mode="STRIP", embed_textures=False)
    obj.location = loc


export(board_obj, "Dartboard.fbx")
export(dart_obj, "Dart.fbx")
print("TRIS board", sum(len(p.vertices) - 2 for p in board_obj.data.polygons), "dart", sum(len(p.vertices) - 2 for p in dart_obj.data.polygons))

# ---------------- предпросмотр ----------------
dart_obj.location = (6.0, 0.0, 0.0)
scene.world = bpy.data.worlds.new("w")
scene.world.use_nodes = True
scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.04, 0.05, 0.08, 1)
scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.35
scene.view_settings.view_transform = "Standard"
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x = 1280
scene.render.resolution_y = 720


def light(loc, target, energy, size=1.5):
    bpy.ops.object.light_add(type="AREA", location=loc)
    l = bpy.context.active_object
    l.data.energy = energy
    l.data.size = size
    l.rotation_euler = (mathutils.Vector(target) - mathutils.Vector(loc)).to_track_quat("-Z", "Y").to_euler()


light((0.5, -1.4, 0.9), (0, 0, 0), 55)
light((6.9, -0.7, 0.5), (6.0, -0.14, 0), 45, 1.0)


def shot(name, loc, target, lens=50):
    bpy.ops.object.camera_add(location=loc)
    cam = bpy.context.active_object
    cam.rotation_euler = (mathutils.Vector(target) - mathutils.Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    scene.camera = cam
    scene.render.filepath = os.path.join(OUT, name)
    bpy.ops.render.render(write_still=True)


shot("preview_board.png", (0, -1.7, 0.0), (0, 0, 0), 60)
shot("preview_board_close.png", (0.12, -0.55, 0.05), (0.05, 0, 0.12), 60)
shot("preview_dart.png", (6.62, -0.14, 0.0), (6.0, -0.14, 0.0), 50)
shot("preview_dart_close.png", (6.28, -0.12, 0.02), (5.82, -0.12, 0.0), 80)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "darts_scene.blend"))
print("DONE")
