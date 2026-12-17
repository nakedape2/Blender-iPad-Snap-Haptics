# SPDX-License-Identifier: GPL-3.0-or-later
"""Experimental Pencil Pro feedback probe for -=S=- / Blender on iPad.
No native calls until a test or Live Snap button is explicitly pressed.
"""
bl_info = {
    'name': 'Snap Haptic Probe',
    'author': 'OpenAI',
    'version': (0, 5, 0),
    'blender': (4, 2, 0),
    'location': '3D View > Sidebar > Haptic',
    'description': 'Lightweight native transform snap haptics for Apple Pencil',
    'category': '3D View',
}

import sys
import platform
import re
import struct
import time
import bpy

_status = 'Not tested yet.'


def status(message):
    global _status
    _status = str(message)
    print('[Snap Haptic Probe]', _status, flush=True)


def arm64_runtime(os_name, machine, multiarch, bits):
    """Older embedded iOS Python can report a device identifier, not a CPU."""
    machine = machine.lower().strip()
    multiarch = multiarch.lower().strip()
    if os_name not in ('ios', 'darwin') or bits != 64:
        return False
    if any(x in machine or x in multiarch for x in ('x86', 'amd64', 'i386', 'i686')):
        return False
    if machine in ('arm64', 'aarch64', 'arm64e'):
        return True
    if re.fullmatch(r'(ipad|iphone|ipod)\d+,\d+', machine):
        return True
    if 'arm64' in multiarch or 'aarch64' in multiarch:
        return True
    return False


def runtime_info():
    return (sys.platform, platform.machine(),
            getattr(sys.implementation, '_multiarch', '') or '',
            struct.calcsize('P') * 8)


class NativeFeedback:
    """Only documented UIKit selectors, on the UIKit main thread, on ARM64 iOS."""
    def __init__(self):
        info = runtime_info()
        print('[Snap Haptic Probe v0.5] OS=%s machine=%s multiarch=%s bits=%s' % info, flush=True)
        if not arm64_runtime(*info):
            raise RuntimeError('ARM64 check: OS=%s machine=%s arch=%s bits=%s' % info)
        try:
            import ctypes as c
        except ImportError as exc:
            raise RuntimeError('ctypes not bundled: ' + str(exc)) from exc
        self.c = c
        self.P = c.c_void_p
        self.B = c.c_bool
        self.U = c.c_ulong
        self.I = c.c_long

        class Point(c.Structure):
            _fields_ = [('x', c.c_double), ('y', c.c_double)]

        class Size(c.Structure):
            _fields_ = [('width', c.c_double), ('height', c.c_double)]

        class Rect(c.Structure):
            _fields_ = [('origin', Point), ('size', Size)]

        self.Point, self.Rect = Point, Rect
        self.process = c.CDLL(None)
        # UIKit is already part of the host app. Do not load any other binaries.
        self.objc = self.process
        self.main = self.process.pthread_main_np
        self.main.argtypes = []
        self.main.restype = c.c_int
        self.require_main()
        self.cls = self.objc.objc_getClass
        self.cls.argtypes = [c.c_char_p]
        self.cls.restype = self.P
        self.sel = self.objc.sel_registerName
        self.sel.argtypes = [c.c_char_p]
        self.sel.restype = self.P
        self._msg = {}
        self.app_class = self.cls(b'UIApplication')
        self.generator_class = self.cls(b'UICanvasFeedbackGenerator')
        if not self.app_class or not self.generator_class:
            raise RuntimeError('UIApplication or UICanvasFeedbackGenerator unavailable')
        if not self.has(self.generator_class, 'feedbackGeneratorForView:'):
            raise RuntimeError('UIKit feedbackGeneratorForView: unavailable')
        if not self.send(self.generator_class, 'instancesRespondToSelector:', self.B,
                         (self.P,), self.sel(b'alignmentOccurredAtLocation:')):
            raise RuntimeError('UIKit alignmentOccurredAtLocation: unavailable')
        self.generator = None
        self.window = None
        self.view = None
        self.mode = None
        self.view_name = "unknown"

    def require_main(self):
        if self.main() != 1:
            raise RuntimeError('Blender Python is not on the UIKit main thread; stopped safely')

    def send(self, obj, selector, ret, types=(), *args):
        self.require_main()
        if not obj:
            raise RuntimeError('Missing native object for ' + selector)
        key = (ret, types)
        fn = self._msg.get(key)
        if fn is None:
            # Independent function object with an exact non-variadic signature.
            fn = self.objc['objc_msgSend']
            fn.argtypes = [self.P, self.P, *types]
            fn.restype = ret
            self._msg[key] = fn
        return fn(obj, self.sel(selector.encode('ascii')), *args)

    def has(self, obj, selector):
        return bool(obj and self.send(obj, 'respondsToSelector:', self.B,
                                      (self.P,), self.sel(selector.encode('ascii'))))

    def object(self, obj, selector):
        if not self.has(obj, selector):
            return None
        return self.send(obj, selector, self.P)

    def find_window(self):
        app = self.object(self.app_class, 'sharedApplication')
        scenes = self.object(app, 'connectedScenes')
        items = self.object(scenes, 'allObjects')
        if items:
            count = self.send(items, 'count', self.U)
            for i in range(min(count, 32)):
                scene = self.send(items, 'objectAtIndex:', self.P, (self.U,), i)
                if not self.has(scene, 'activationState'):
                    continue
                if self.send(scene, 'activationState', self.I) != 0:
                    continue  # UISceneActivationStateForegroundActive
                window = self.object(scene, 'keyWindow')
                if window:
                    return window
        # Older window management fallback.
        window = self.object(app, 'keyWindow')
        if not window:
            raise RuntimeError('No foreground key window found')
        return window

    def window_point(self, nx, ny):
        bounds = self.send(self.window, 'bounds', self.Rect)
        if bounds.size.width <= 0 or bounds.size.height <= 0:
            raise RuntimeError('Invalid UIKit window bounds')
        return self.Point(bounds.origin.x + min(1., max(0., nx)) * bounds.size.width,
                          bounds.origin.y + min(1., max(0., ny)) * bounds.size.height)

    def prepare(self, nx=0.5, ny=0.5, mode='ALIGN', target='HIT'):
        self.require_main()
        self.close()
        self.window = self.find_window()
        p = self.window_point(nx, ny)
        if target == 'ROOT':
            controller = self.object(self.window, 'rootViewController')
            view = self.object(controller, 'view')
        else:
            view = self.send(self.window, 'hitTest:withEvent:', self.P,
                             (self.Point, self.P), p, None)
        if not view or view == self.window:
            raise RuntimeError('No specific native view found at estimated Pencil point')
        if self.object(view, 'window') != self.window:
            raise RuntimeError('Target view is not attached to key window')
        self.view = self.send(view, 'retain', self.P)
        get_name = self.objc.object_getClassName
        get_name.argtypes = [self.P]
        get_name.restype = self.c.c_char_p
        self.view_name = (get_name(view) or b'unknown').decode('utf-8', 'replace')
        self.mode = mode
        if mode == 'IMPACT':
            cls = self.cls(b'UIImpactFeedbackGenerator')
            factory = 'feedbackGeneratorWithStyle:forView:'
            if not self.has(cls, factory):
                raise RuntimeError('View-based impact API unavailable')
            # UIImpactFeedbackStyleHeavy = 2. The OS chooses actual feedback.
            gen = self.send(cls, factory, self.P, (self.I, self.P), 2, view)
            selector = 'impactOccurredWithIntensity:atLocation:'
        elif mode == 'SELECT':
            cls = self.cls(b'UISelectionFeedbackGenerator')
            factory = 'feedbackGeneratorForView:'
            if not self.has(cls, factory):
                raise RuntimeError('View-based selection API unavailable')
            gen = self.send(cls, factory, self.P, (self.P,), view)
            selector = 'selectionChangedAtLocation:'
        else:
            gen = self.send(self.generator_class, 'feedbackGeneratorForView:',
                            self.P, (self.P,), view)
            selector = 'alignmentOccurredAtLocation:'
        if not gen or not self.has(gen, selector):
            raise RuntimeError('Requested feedback method unavailable: ' + selector)
        self.generator = self.send(gen, 'retain', self.P)
        if self.has(self.generator, 'prepare'):
            self.send(self.generator, 'prepare', None)
        print('[Snap Haptic Probe] target=%s mode=%s' % (self.view_name, mode), flush=True)

    def pulse(self, nx=0.5, ny=0.5):
        self.require_main()
        if not self.generator or not self.window or not self.view:
            raise RuntimeError('Feedback generator not prepared')
        if self.object(self.view, 'window') != self.window:
            raise RuntimeError('Native view detached during drag')
        p = self.window_point(nx, ny)
        p = self.send(self.view, 'convertPoint:fromView:', self.Point,
                      (self.Point, self.P), p, self.window)
        if not self.send(self.view, 'pointInside:withEvent:', self.B,
                         (self.Point, self.P), p, None):
            return False
        if self.mode == 'IMPACT':
            self.send(self.generator, 'impactOccurredWithIntensity:atLocation:', None,
                      (self.c.c_double, self.Point), 1.0, p)
        elif self.mode == 'SELECT':
            self.send(self.generator, 'selectionChangedAtLocation:', None,
                      (self.Point,), p)
        else:
            self.send(self.generator, 'alignmentOccurredAtLocation:', None,
                      (self.Point,), p)
        if self.has(self.generator, 'prepare'):
            self.send(self.generator, 'prepare', None)
        return True

    def close(self):
        if self.generator:
            self.send(self.generator, 'release', None)
            self.generator = None
        if self.view:
            self.send(self.view, 'release', None)
            self.view = None
        self.window = None


def event_position(context, event):
    w = context.window
    if not w or w.width <= 0 or w.height <= 0:
        return 0.5, 0.5
    # Blender coordinates are bottom-left; UIKit is top-left. Approximate in
    # Touch layout because Blender may render within a smaller native view.
    return event.mouse_x / w.width, 1.0 - event.mouse_y / w.height


class HAPTIC_OT_probe(bpy.types.Operator):
    bl_idname = 'wm.snap_haptic_probe'
    bl_label = '1. Check Haptic Support'
    bl_description = 'Check whether this app can reach the Apple canvas feedback API'

    def execute(self, context):
        try:
            bridge = NativeFeedback()
            bridge.find_window()
            status('PASS: UIKit API and active window found. v0.5')
            self.report({'INFO'}, _status)
            return {'FINISHED'}
        except Exception as exc:
            status('FAIL: ' + str(exc))
            self.report({'WARNING'}, _status)
            return {'CANCELLED'}


class HAPTIC_OT_drag(bpy.types.Operator):
    bl_idname = 'view3d.snap_haptic_drag'
    bl_label = 'Test Pencil Drag'
    bl_description = 'Drag in the viewport to request a pulse every 60 pixels (test only)'

    mode: bpy.props.EnumProperty(items=[
        ('ALIGN', 'Alignment', 'Canvas snapping feedback'),
        ('IMPACT', 'Impact', 'Heavy impact at intensity 1.0'),
        ('SELECT', 'Selection', 'Discrete value feedback'),
    ], default='ALIGN')
    target: bpy.props.EnumProperty(items=[
        ('HIT', 'Hit view', 'Specific view at estimated Pencil position'),
        ('ROOT', 'Root view', 'Root view of the active window'),
    ], default='HIT')

    _bridge = None
    _dragging = False
    _last_pos = None
    _last_time = 0.0
    _distance = 0.0
    _count = 0

    def execute(self, context):
        if _watch is not None:
            self.report({'WARNING'}, 'Stop Live Snap before drag test')
            return {'CANCELLED'}
        if not context.window or not context.area or context.area.type != 'VIEW_3D':
            self.report({'WARNING'}, 'Run from a 3D View sidebar or F3 search in 3D View.')
            return {'CANCELLED'}
        if not any(r.type == 'WINDOW' for r in context.area.regions):
            return {'CANCELLED'}
        try:
            self._bridge = NativeFeedback()
            self._dragging = False
            self._last_pos = None
            self._last_time = 0.0
            self._distance = 0.0
            self._count = 0
            self._area = context.area
            context.window_manager.modal_handler_add(self)
            status('Ready %s/%s: drag Pencil in 3D view; lift to stop.' % (self.mode, self.target))
            self.report({'INFO'}, _status)
            return {'RUNNING_MODAL'}
        except Exception as exc:
            self.finish('FAIL: ' + str(exc))
            self.report({'WARNING'}, _status)
            return {'CANCELLED'}

    def finish(self, message):
        if self._bridge:
            self._bridge.close()
            self._bridge = None
        status(message)
        try:
            self._area.tag_redraw()
        except (AttributeError, ReferenceError):
            pass

    def cancel(self, context):
        self.finish('Drag test cancelled.')

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.finish('Drag test cancelled.')
            return {'CANCELLED'}
        try:
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                region = next((r for r in self._area.regions if r.type == 'WINDOW'), None)
                if not region or not (region.x <= event.mouse_x < region.x + region.width
                                      and region.y <= event.mouse_y < region.y + region.height):
                    return {'PASS_THROUGH'}
                self._dragging = True
                self._last_pos = (event.mouse_x, event.mouse_y)
                nx, ny = event_position(context, event)
                self._bridge.prepare(nx, ny, self.mode, self.target)
                self._count = 0
                status('Pencil press: ' + self._bridge.view_name)
                self._last_time = time.monotonic()
                return {'RUNNING_MODAL'}
            if self._dragging and event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
                import math
                pos = (event.mouse_x, event.mouse_y)
                self._distance += math.dist(pos, self._last_pos)
                self._last_pos = pos
                now = time.monotonic()
                if self._distance >= 60.0 and now - self._last_time >= 0.12:
                    if self._bridge.pulse(*event_position(context, event)):
                        self._count += 1
                    self._distance = 0.0
                    self._last_time = now
                return {'RUNNING_MODAL'}
            if self._dragging and event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                self.finish(f'{self.mode}: {self._count} requests / {self._bridge.view_name}')
                self.report({'INFO'}, _status)
                return {'FINISHED'}
            return {'RUNNING_MODAL'} if self._dragging else {'PASS_THROUGH'}
        except Exception as exc:
            self.finish('FAIL: ' + str(exc))
            self.report({'WARNING'}, _status)
            return {'CANCELLED'}


# Read-only observer. Native feedback path is unchanged from the confirmed v0.4.
# Only native operators with known incremental snapping are observed.
_watch = None
_watch_status = 'Live Snap: OFF'
_watch_details = 'No observations yet.'

MAX_EDIT_VERTS = 12000
SAMPLE_INTERVAL = 0.035
IDLE_INTERVAL = 0.10
PULSE_INTERVAL = 0.065

DIRECT_MODES = {
    'TRANSFORM_OT_translate': 'MOVE',
    'TRANSFORM_OT_rotate': 'ROTATE',
    'TRANSFORM_OT_resize': 'SCALE',
    'TRANSFORM_OT_edge_slide': 'EDGE SLIDE',
    'TRANSFORM_OT_vert_slide': 'VERT SLIDE',
    'TRANSFORM_OT_shrink_fatten': 'SHRINK/FATTEN',
    'TRANSFORM_OT_shear': 'SHEAR',
    'TRANSFORM_OT_push_pull': 'PUSH/PULL',
    'TRANSFORM_OT_tosphere': 'TO SPHERE',
}
GENERIC_MODES = {
    'TRANSLATION': 'MOVE', 'TRANSLATE': 'MOVE',
    'ROTATION': 'ROTATE', 'ROTATE': 'ROTATE',
    'RESIZE': 'SCALE', 'SCALE': 'SCALE',
    'EDGESLIDE': 'EDGE SLIDE', 'EDGE_SLIDE': 'EDGE SLIDE',
    'VERTSLIDE': 'VERT SLIDE', 'VERT_SLIDE': 'VERT SLIDE',
    'SHRINKFATTEN': 'SHRINK/FATTEN', 'SHRINK_FATTEN': 'SHRINK/FATTEN',
    'SHEAR': 'SHEAR', 'PUSHPULL': 'PUSH/PULL', 'PUSH_PULL': 'PUSH/PULL',
    'TOSPHERE': 'TO SPHERE',
}
MACRO_MODES = {
    'MESH_OT_extrude_region_move': 'MOVE',
    'MESH_OT_extrude_edges_move': 'MOVE',
    'MESH_OT_extrude_vertices_move': 'MOVE',
    'MESH_OT_extrude_context_move': 'MOVE',
    'MESH_OT_extrude_faces_move': 'SHRINK/FATTEN',
    'MESH_OT_extrude_region_shrink_fatten': 'SHRINK/FATTEN',
    'MESH_OT_loopcut_slide': 'EDGE SLIDE',
    'MESH_OT_offset_edge_loops_slide': 'EDGE SLIDE',
    'MESH_OT_duplicate_move': 'MOVE',
    'OBJECT_OT_duplicate_move': 'MOVE',
    'OBJECT_OT_duplicate_move_linked': 'MOVE',
}
MAIN_MODES = {'MOVE': 'use_snap_translate', 'ROTATE': 'use_snap_rotate',
              'SCALE': 'use_snap_scale'}
SLIDE_MODES = {'EDGE SLIDE', 'VERT SLIDE'}
CTRL_MODES = {'SHRINK/FATTEN', 'SHEAR', 'PUSH/PULL', 'TO SPHERE'}


def canonical_name(name):
    if '.' in name:
        prefix, suffix = name.split('.', 1)
        return prefix.upper() + '_OT_' + suffix
    return name


def operator_key(op, name):
    return (name, op.as_pointer() if hasattr(op, 'as_pointer') else id(op))


def active_operator(window):
    """Prefer a real transform over the parent macro; no tool guessing."""
    names = []
    direct = None
    macro = None
    for op in window.modal_operators:
        name = canonical_name(str(op.bl_idname))
        if name == 'VIEW3D_OT_snap_haptic_watch':
            continue
        names.append(name)
        mode = DIRECT_MODES.get(name)
        props = getattr(op, 'properties', None)
        if name in {'TRANSFORM_OT_transform', 'TRANSFORM_OT_from_gizmo'}:
            mode = GENERIC_MODES.get(getattr(props, 'mode', ''))
        if name == 'MESH_OT_bevel':
            mode = 'BEVEL'
        if mode and direct is None:
            direct = (mode, operator_key(op, name), props)
        if name in MACRO_MODES and macro is None:
            # Some builds expose the macro, rather than its current child.
            macro = (MACRO_MODES[name], operator_key(op, name), None)
    return tuple(names), direct or macro


def snap_elements(settings):
    result = set()
    for attr in ('snap_elements', 'snap_elements_base', 'snap_elements_individual'):
        val = getattr(settings, attr, ())
        result.update({val} if isinstance(val, str) else val)
    return result


def snap_policy(settings, mode, ctrl=False):
    """Conservative gate: don't vibrate for ordinary continuous target snaps.

    Blender's C++ modal snap hit/flags are not exposed by the Python API.
    Ctrl-only modes are gated on the event modifier rather than guessed.
    """
    if mode == 'BEVEL':
        return bool(ctrl), 'Hold Ctrl for Bevel snap'
    if mode in CTRL_MODES:
        return bool(ctrl), 'Hold Ctrl for increment snap'
    if mode not in MAIN_MODES and mode not in SLIDE_MODES:
        return False, 'Unsupported operation'
    flag = MAIN_MODES.get(mode)
    if flag and not getattr(settings, flag, mode == 'MOVE'):
        # Blender forces increment snapping with Ctrl in these modes even when
        # their scene snap-affect flag is disabled. Don't guess on mobile.
        return bool(ctrl), 'Enable Affect ' + mode.title() + ' (or hold Ctrl)'
    elements = snap_elements(settings)
    # GRID is an absolute translation snap target; other modes use INCREMENT.
    allowed = {'INCREMENT', 'GRID'} if mode == 'MOVE' else {'INCREMENT'}
    if not elements or not elements <= allowed:
        return False, 'Choose Increment only' if mode != 'MOVE' else 'Choose Increment or Grid only'
    return bool(settings.use_snap) != bool(ctrl), 'Enable snap (magnet)'


class MeshSampler:
    """Build a bounded selection cache once per transform. No persistent BMVert
    pointers and no whole-mesh scans during steady drag or idle. Indices are
    sequence positions, not mutable BMVert.index values.
    """
    def __init__(self):
        self.clear()

    def clear(self):
        self.signature = None
        self.indices = ()
        self.builds = 0
        self.last_build = -1e6
        self.reason = ''

    def choose_indices(self, verts):
        # First/last and coordinate extrema cover rotation/scale about pivots
        # much better than a centroid or a single vertex. <= 8 samples.
        first = last = None
        low = [None] * 3
        high = [None] * 3
        for i, v in enumerate(verts):
            if not v.select or v.hide:
                continue
            if first is None:
                first = i
            last = i
            co = v.co
            for axis in range(3):
                x = float(co[axis])
                if low[axis] is None or x < low[axis][0]:
                    low[axis] = (x, i)
                if high[axis] is None or x > high[axis][0]:
                    high[axis] = (x, i)
        if first is None:
            return ()
        return tuple(dict.fromkeys([first, last] + [x[1] for x in low + high]))

    def sample(self, obj, now):
        import bmesh
        bm = bmesh.from_edit_mesh(obj.data)
        verts = bm.verts
        n = len(verts)
        if n > MAX_EDIT_VERTS:
            self.reason = 'Paused: mesh over %d vertices' % MAX_EDIT_VERTS
            return None
        sig = (obj.as_pointer(), obj.data.as_pointer(), n, len(bm.edges), len(bm.faces))
        if sig != self.signature:
            # Extrude/loop cut may change topology once on invocation. Permit
            # one rebuild, never repeatedly scan a topology-changing operator.
            if self.builds >= 2:
                self.reason = 'Paused: topology changed repeatedly'
                return None
            if now - self.last_build < 0.15:
                self.reason = 'Waiting for topology to settle'
                return None
            self.builds += 1
            self.last_build = now
            self.signature = sig
            self.indices = self.choose_indices(verts)
            if self.indices:
                verts.ensure_lookup_table()
        if not self.indices:
            self.reason = 'Select mesh vertices, edges or faces'
            return None
        values = []
        matrix = obj.matrix_world
        try:
            for i in self.indices:
                v = verts[i]
                if not v.is_valid or not v.select or v.hide:
                    self.reason = 'Paused: selection changed during transform'
                    return None
                values.extend(float(x) for x in matrix @ v.co)
        except (IndexError, ReferenceError, RuntimeError):
            # Lookup invalidation implies topology change; no rebuild loop.
            self.reason = 'Paused: mesh lookup changed'
            return None
        self.reason = ''
        return (sig + (self.indices,), tuple(values))


def object_sample(obj):
    # Constant-size, no geometry/depsgraph queries. Use local RNA transforms
    # rather than relying on an evaluated mesh or matrix update.
    rot_mode = obj.rotation_mode
    if rot_mode == 'QUATERNION':
        rotation = tuple(obj.rotation_quaternion)
    elif rot_mode == 'AXIS_ANGLE':
        rotation = tuple(obj.rotation_axis_angle)
    else:
        rotation = tuple(obj.rotation_euler)
    values = tuple(obj.location) + rotation + tuple(obj.scale)
    return ((obj.as_pointer(), rot_mode), tuple(float(v) for v in values))


def bevel_sample(props, shift):
    """Bevel has its own Ctrl snap, independent of the magnet. Only observe
    widths on the documented built-in increment, not segments/profile.
    """
    if props is None:
        return None
    kind = getattr(props, 'offset_type', '')
    percent = kind == 'PERCENT'
    val = getattr(props, 'offset_pct' if percent else 'offset', None)
    if val is None:
        return None
    step = (1.0 if shift else 5.0) if percent else (0.01 if shift else 0.1)
    value = float(val)
    bucket = round(value / step)
    # Don't pretend free movement is a snapped width.
    if abs(value - bucket * step) > max(1e-5, step * 1e-4):
        return None
    return (('BEVEL', kind, step), (float(bucket),))


class MotionGate:
    def __init__(self):
        self.previous = None

    def reset(self):
        self.previous = None

    def update(self, sample):
        previous = self.previous
        self.previous = sample
        if sample is None or previous is None or sample[0] != previous[0]:
            return 0.0
        a, b = previous[1], sample[1]
        if len(a) != len(b):
            return 0.0
        # Component-wise tolerance: a large X coordinate cannot hide a small
        # snapped Y movement. Ignore float32 noise and never sum across points.
        return max((abs(x-y) for x, y in zip(a, b)
                    if abs(x-y) > max(1e-7, max(abs(x), abs(y))*3e-7)), default=0.0)


class HAPTIC_OT_watch(bpy.types.Operator):
    bl_idname = 'view3d.snap_haptic_watch'
    bl_label = 'Start Live Snap Haptics'
    bl_description = 'Read actual changes during native snapped transforms; leave tools unchanged'

    _bridge = None
    _timer = None
    _wm = None
    _stop = False

    def execute(self, context):
        global _watch, _watch_status, _watch_details
        if _watch is not None:
            return {'CANCELLED'}
        if not context.window or not context.area or context.area.type != 'VIEW_3D':
            self.report({'WARNING'}, 'Start from the 3D View Haptic panel')
            return {'CANCELLED'}
        try:
            self._bridge = NativeFeedback()
            self._wm = context.window_manager
            self._window_id = context.window.as_pointer()
            self._area_id = context.area.as_pointer()
            self._stop = False
            self._finished = False
            self._gate = MotionGate()
            self._sampler = MeshSampler()
            self._last_tick = self._last_pulse = 0.0
            self._last_names = ()
            self._active_key = None
            self._ticks = self._samples = self._changes = self._requests = 0
            self._prepared = False
            self._timer = self._wm.event_timer_add(SAMPLE_INTERVAL, window=context.window)
            self._wm.modal_handler_add(self)
            _watch = self
            _watch_status = 'Live Snap: ON / waiting for tool'
            _watch_details = 'Increment snap; no idle mesh scans.'
            self.redraw(context.window)
            return {'RUNNING_MODAL'}
        except Exception as exc:
            self.finish('FAIL: ' + str(exc))
            self.report({'WARNING'}, _watch_status)
            return {'CANCELLED'}

    def redraw(self, window):
        if window and window.screen:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()

    def reset_active(self):
        self._gate.reset()
        self._sampler.clear()
        self._active_key = None
        if self._prepared:
            self._bridge.close()
            self._prepared = False

    def finish(self, message='Live Snap: OFF'):
        global _watch, _watch_status, _watch_details
        if getattr(self, '_finished', False):
            return
        self._finished = True
        if self._timer is not None:
            try:
                self._wm.event_timer_remove(self._timer)
            except (ReferenceError, RuntimeError):
                pass
            self._timer = None
        if self._bridge is not None:
            try:
                self._bridge.close()
            except Exception as exc:
                message += ' / close: ' + str(exc)
            self._bridge = None
        if _watch is self:
            _watch = None
        self._stop = True
        _watch_status = message
        if hasattr(self, '_ticks'):
            _watch_details = 'Samples %d | Changes %d | Requests %d | Last op: %s' % (
                self._samples, self._changes, self._requests,
                ', '.join(self._last_names) or 'none')
        status(message + ' / ' + _watch_details)

    def cancel(self, context):
        self.finish()

    def modal(self, context, event):
        global _watch_status, _watch_details
        if self._stop:
            self.finish()
            self.redraw(context.window)
            return {'FINISHED', 'PASS_THROUGH'}
        try:
            window = context.window
            if not window or window.as_pointer() != self._window_id:
                self.finish('Live Snap: stopped (window changed)')
                return {'FINISHED', 'PASS_THROUGH'}
            if event.type == 'WINDOW_DEACTIVATE':
                self.reset_active()
                return {'PASS_THROUGH'}
            if event.type != 'TIMER':
                return {'PASS_THROUGH'}
            timer = getattr(event, 'timer', None)
            if timer is not None and timer != self._timer:
                return {'PASS_THROUGH'}
            now = time.monotonic()
            # Preserve v0.4 sampling speed during drag. Idle work is only a
            # lightweight modal operator check, at most 10 times per second.
            if now - self._last_tick < (0.024 if self._active_key else IDLE_INTERVAL):
                return {'PASS_THROUGH'}
            self._last_tick = now
            self._ticks += 1
            area = next((a for a in window.screen.areas
                         if a.as_pointer() == self._area_id and a.type == 'VIEW_3D'), None)
            if not area:
                self.finish('Live Snap: stopped (viewport changed)')
                return {'FINISHED', 'PASS_THROUGH'}
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            inside = bool(region and region.x <= event.mouse_x < region.x + region.width
                          and region.y <= event.mouse_y < region.y + region.height)
            names, operation = active_operator(window)
            if names:
                self._last_names = names
            if not inside or operation is None:
                if self._active_key is not None:
                    self.reset_active()
                _watch_status = 'Live Snap: ON / waiting for tool'
                return {'PASS_THROUGH'}
            mode, op_key, props = operation
            settings = window.scene.tool_settings
            enabled, reason = snap_policy(settings, mode, getattr(event, 'ctrl', False))
            obj = window.view_layer.objects.active
            if not enabled or not obj or obj.type != 'MESH' or obj.mode not in {'EDIT', 'OBJECT'}:
                # Keep the cache for the same operation while snap is toggled
                # off; no rebuilding repeatedly when the modifier is toggled.
                self._gate.reset()
                if self._prepared:
                    self._bridge.close()
                    self._prepared = False
                _watch_status = 'Live Snap: ' + (reason if not enabled else 'Select a mesh')
                return {'PASS_THROUGH'}
            key = (op_key, mode, obj.as_pointer(), obj.mode)
            if key != self._active_key:
                self.reset_active()
                self._active_key = key
            if mode == 'BEVEL':
                sample = bevel_sample(props, getattr(event, 'shift', False))
            elif obj.mode == 'EDIT':
                sample = self._sampler.sample(obj, now)
            else:
                sample = object_sample(obj)
            self._samples += 1
            delta = self._gate.update(sample)
            if sample is None:
                _watch_status = 'Live Snap: ' + (self._sampler.reason or 'Waiting for snapped value')
                return {'PASS_THROUGH'}
            nx, ny = event_position(context, event)
            if not self._prepared:
                # Exact working v0.4 feedback route. No new native API calls.
                self._bridge.prepare(nx, ny, 'ALIGN', 'ROOT')
                self._prepared = True
            if delta > 0:
                self._changes += 1
                if now - self._last_pulse >= PULSE_INTERVAL:
                    if self._bridge.pulse(nx, ny):
                        self._requests += 1
                    self._last_pulse = now
                _watch_details = 'Changes %d | Requests %d | %s' % (
                    self._changes, self._requests, mode)
            _watch_status = 'Live Snap: ON / ' + mode
            return {'PASS_THROUGH'}
        except Exception as exc:
            self.finish('FAIL Live Snap: ' + str(exc))
            self.report({'WARNING'}, _watch_status)
            self.redraw(context.window)
            return {'CANCELLED', 'PASS_THROUGH'}


class HAPTIC_OT_stop_watch(bpy.types.Operator):
    bl_idname = 'view3d.snap_haptic_stop_watch'
    bl_label = 'Stop Live Snap Haptics'

    def execute(self, context):
        if _watch is not None:
            _watch._stop = True
        return {'FINISHED'}


class HAPTIC_PT_probe(bpy.types.Panel):
    bl_label = 'Snap Haptic Probe'
    bl_idname = 'VIEW3D_PT_snap_haptic_probe'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Haptic'

    def draw(self, context):
        import textwrap
        layout = self.layout
        layout.label(text='v0.5 / Lightweight Live Snap')
        if _watch is None:
            layout.operator('view3d.snap_haptic_watch')
        else:
            layout.operator('view3d.snap_haptic_stop_watch')
        for message in (_watch_status, _watch_details):
            for line in textwrap.wrap(message, width=35):
                layout.label(text=line)
        layout.label(text='Increment / Grid Move')
        layout.label(text='Affect: Move / Rotate / Scale')
        layout.separator()
        layout.operator('wm.snap_haptic_probe')
        if _watch is None:
            op = layout.operator('view3d.snap_haptic_drag', text='Test Alignment - Root View')
            op.mode, op.target = 'ALIGN', 'ROOT'
        for line in textwrap.wrap(_status, width=35):
            layout.label(text=line)


CLASSES = (HAPTIC_OT_probe, HAPTIC_OT_drag, HAPTIC_OT_watch, HAPTIC_OT_stop_watch, HAPTIC_PT_probe)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    if _watch is not None:
        _watch.finish()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

# Snap Haptic Probe 0.5.0 (experimental)

For the iPad Blender fork -=S=- and Apple Pencil Pro. Uses the same UIKit
Root View / Alignment feedback path as 0.4. No installation-time native call.

1. Stop and uninstall 0.4, then install this ZIP from disk and enable it.
2. In the 3D View's Haptic panel, press Start Live Snap Haptics.
3. Turn on the magnet, choose Increment only, and enable Move, Rotate and
   Scale in the snapping popover's Affect settings. Drag normal gizmos.
4. Stop Live Snap Haptics to release the observer. Start again after reopening
   the file or changing the viewport if necessary.

Observed operations: Move, Rotate, Scale (Object/Edit mesh), edge/vertex
slide, extrude and loop-cut slide during their supported transform stages.
Ctrl-held native increment modes (Shrink/Fatten, Shear, Push/Pull, To Sphere)
and Ctrl bevel width are experimental and depend on the app exposing those
modal operators and modifier states. No third-party operator detection.

Does not modify geometry, snap settings, keymaps, tools or undo history.
No scene geometry polling while idle. A selection cache is built only during
an active eligible transform (maximum 12,000 vertices in the active edit
mesh), with at most eight selected vertex positions sampled per tick.
Object mode samples the active mesh object's transform values only.
Feedback is throttled to at most one request per 65 ms, with no queued pulses.
The first/very rapid steps may be missed. Exact snap hit state is internal to
Blender; continuous geometric target snaps and native Inset are deliberately
not monitored. Only the active object is observed. This is a best-effort
observer, not a native callback for every snap event.

Python syntax and mock tests passed. Real iPad performance and expanded
operator compatibility have not been measured. Keep 0.4 as a rollback.
