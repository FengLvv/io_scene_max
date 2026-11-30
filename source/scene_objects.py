# SPDX-License-Identifier: GPL-2.0-or-later

from math import cos, isfinite, pi, radians, sin, tan
from struct import Struct

import bpy
from mathutils import Vector


_PHYSICAL_CAMERA = 0x28E8008D46697218
_CAMERA_TYPES = {0x1001, 0x1002, _PHYSICAL_CAMERA}
_LIGHT_TYPES = {0x1011: 'POINT', 0x1012: 'SPOT', 0x1013: 'SUN',
                0x1014: 'SPOT', 0x1015: 'SUN'}
# Free and targeted Lightscape light IDs from the Autodesk SDK's lslights.h.
_PHOTOMETRIC_SHAPES = {
    0x105A1A4736507D92: 'RECTANGLE', 0x70AE52F271794F9D: 'RECTANGLE',
    0x0C4F430E5BCC6D42: 'DISK', 0x201758B338732348: 'DISK',
    0x1ABB6B327CA93582: 'SPHERE', 0x54433DC533FC7AE9: 'SPHERE',
    0x0B025CF032375FCC: 'POINT', 0x72CD4259658D4F97: 'POINT',
}
_SPLINE_TYPES = {0xA, 0x1040, 0x1050, 0x1060, 0x1065, 0x1097, 0x1993, 0x1995, 0x1999}
_NGON = 0x1050
_DONUT = 0x1060
_RECTANGLE = 0x1065
_ELLIPSE = 0x1097
_STAR = 0x1995
_CIRCLE = 0x1999
_TEXT = 0x1993
_TEXT_PLUS = 0x11634EB86C3600A5
_TARGET = 0x1020
_LOOK_AT = 0x2006
# Standard SimpleCamera presence chunks. Autodesk's camera state defines
# isOrtho and manualClip independently of the camera's float parameter block.
_CAMERA_MANUAL_CLIP = 0x2686
_CAMERA_ORTHOGRAPHIC = 0x268C

_UINT = Struct('<I')
_INT = Struct('<i')
_FLOAT = Struct('<f')
# BezierShape compact knot encoding. See Ryzom Core's max_geometry_formats,
# Part N, and the absolute in/out controls used in its spline_mesh decoder.
_KNOT = Struct('<2If9fI')


def _read_scalar(chunk, fmt):
    if chunk is not None and isinstance(chunk.data, bytes) and len(chunk.data) == fmt.size:
        return fmt.unpack(chunk.data)[0]
    return None


def _references(chunk):
    from . import import_max

    if chunk is None:
        return {}
    return import_max.get_reference(chunk) or dict(enumerate(import_max.get_references(chunk)))


def _parameters(chunk, index):
    from . import import_max

    block = _references(chunk).get(index)
    if block is None or import_max.get_super_id(block) != 0x8:
        return {}
    params = {}
    for param in block.children:
        if param.types != 2:
            continue
        number = _read_scalar(param.get_first(3), _UINT)
        if number is None:
            continue
        value = _read_scalar(param.get_first(0x100), _FLOAT)
        if value is None:
            value = _read_scalar(param.get_first(0x101), _INT)
        if value is None:
            color = param.get_first(0x102)
            if color is not None and isinstance(color.data, tuple) and len(color.data) == 3:
                value = color.data
        if isinstance(value, tuple) and all(isfinite(channel) for channel in value):
            params[number] = value
        elif isinstance(value, (float, int)) and isfinite(value):
            params[number] = value
    return params


def _number(params, index, default=None):
    value = params.get(index)
    return value if isinstance(value, float) else default


def _light_parameters(block):
    """Read the typed, fixed-size ParamBlock2 records used by LightscapeLight."""
    values = {}
    if block is None:
        return values
    for record in block.children:
        raw = record.data
        if record.types != 0x100E or not isinstance(raw, bytes) or len(raw) < 15:
            continue
        index = int.from_bytes(raw[:2], 'little')
        kind = int.from_bytes(raw[2:6], 'little')
        if kind in (1, 4) and len(raw) == 19:  # TYPE_INT, TYPE_BOOL
            values[index] = _INT.unpack_from(raw, 15)[0]
        elif kind in (0, 7) and len(raw) == 19:  # TYPE_FLOAT, TYPE_WORLD
            value = _FLOAT.unpack_from(raw, 15)[0]
            if isfinite(value):
                values[index] = value
        elif kind == 2 and len(raw) == 27:  # TYPE_RGBA, stored as three floats
            color = tuple(item[0] for item in _FLOAT.iter_unpack(raw[15:]))
            if all(map(isfinite, color)):
                values[index] = color
    return values


def _photometric_light(name, source, shape):
    # LightscapeLight::ParameterIDs, ExtParamIDs and SpotlightIDs. Reference
    # 4 holds the shadow generator and reference 5 its sibling extended block.
    refs = _references(source)
    general = _light_parameters(refs.get(0))
    ext = _light_parameters(refs.get(5))
    distribution = general.get(1)
    kind = 'AREA' if shape in {'RECTANGLE', 'DISK'} else 'SPOT' if distribution == 1 else 'POINT'
    light = bpy.data.lights.new(name, kind)
    if kind == 'AREA':
        light.shape = shape
        if shape == 'RECTANGLE':
            if ext.get(12, 0) > 0:
                light.size = ext[12]
            if ext.get(11, 0) > 0:
                light.size_y = ext[11]
        elif ext.get(13, 0) > 0:
            light.size = 2 * ext[13]
    elif shape == 'SPHERE' and ext.get(13, 0) > 0:
        light.shadow_soft_size = ext[13]
    elif shape == 'POINT':
        light.shadow_soft_size = 0

    if kind == 'SPOT':
        cone = _light_parameters(refs.get(2))
        field, beam = cone.get(1), cone.get(0)
        if field is not None and 0 < field <= 180:
            light.spot_size = radians(field)
            if beam is not None:
                light.spot_blend = max(0, min(1, 1 - beam / field))

    kelvin = general.get(8)
    use_kelvin = bool(general.get(10)) and kelvin is not None and kelvin > 0
    if use_kelvin:
        light['max_temperature_kelvin'] = kelvin
        if hasattr(light, 'use_temperature'):
            light.temperature = kelvin
            light.use_temperature = True
    white = (1.0, 1.0, 1.0)
    color = white if use_kelvin else general.get(4, white)
    light.color = tuple(max(0, min(1, c * f)) for c, f in zip(color, general.get(5, white)))
    if 3 in general:
        light.use_shadow = bool(general[3])
    unit = {0: 'LUMENS', 1: 'CANDELAS', 2: 'LUX_AT'}.get(general.get(14))
    if unit:
        light['max_intensity_unit'] = unit
    if 6 in general:
        light['max_intensity'] = general[6]
    if 15 in general:
        light['max_flux_lumens'] = general[15]
    if unit == 'LUX_AT' and 13 in general:
        light['max_intensity_at_distance'] = general[13]
    if general.get(2) == 0 or general.get(6) == 0:
        light.energy = 0
    if general.get(18) and 19 in general:
        light.energy *= max(0, general[19] / 100)
    note = 'Photometric light: saved photometric units are retained as properties. Blender power is approximate.'
    if distribution == 3:
        note += ' IES distribution was skipped.'
    return light, note


def _text_plus_body(source):
    text = source.get_first(0x0100)
    characters = text.get_first(0x0210) if text is not None else None
    if characters is None or not isinstance(characters.data, bytes) or len(characters.data) < 4:
        raise ValueError('Missing saved TextPlus characters')
    raw = characters.data
    count = _UINT.unpack_from(raw)[0]
    if len(raw) != 4 + 20 * count:
        raise ValueError('Unsupported TextPlus character record layout')
    # Each record begins with a UTF-16 code unit followed by glyph styling data.
    units = b''.join(raw[offset:offset + 2] for offset in range(4, len(raw), 20))
    return units.decode('utf-16-le')


def _compact_splines(chunk):
    stack = [chunk]
    curves = []
    while stack:
        container = stack.pop()
        count_chunk = container.get_first(0x2900)
        records = container.get_first(0x290A)
        if count_chunk is None or records is None:
            stack.extend(reversed(container.children))
            continue
        count = _read_scalar(count_chunk, _UINT)
        closed = _read_scalar(container.get_first(0x290D), _UINT)
        if (count is None or count < 2 or closed not in (0, 1)
                or not isinstance(records.data, bytes) or len(records.data) != count * _KNOT.size):
            raise ValueError('Unsupported saved spline knot layout')
        knots = []
        for knot_type, line_type, _, *fields in _KNOT.iter_unpack(records.data):
            coords = fields[:9]
            if knot_type > 3 or line_type > 1 or not all(isfinite(c) for c in coords):
                raise ValueError('Invalid saved spline knot')
            knots.append((Vector(coords[:3]), Vector(coords[3:6]), Vector(coords[6:9]), line_type == 1))
        curves.append((knots, bool(closed)))
    return curves


def _rectangle_knots(width, length, radius):
    x, y = width / 2.0, length / 2.0
    radius = min(max(radius, 0.0), x, y)
    corners = [(x, y, 0), (-x, y, 0), (-x, -y, 0), (x, -y, 0)]
    points = [Vector(co) for co in corners]
    if radius == 0.0:
        return [(co, co, co, True) for co in points]
    handle_length = radius * 0.5517861843
    knots = []
    for index, corner in enumerate(points):
        incoming = (corner - points[index - 1]).normalized()
        outgoing = (points[(index + 1) % len(points)] - corner).normalized()
        start = corner - radius * incoming
        end = corner + radius * outgoing
        knots.append((start, start, start + handle_length * incoming, False))
        knots.append((end, end - handle_length * outgoing, end, True))
    return knots


def _ellipse_knots(radius_x, radius_y):
    # Four cubic quarter-arcs, scaled separately along X and Y.
    points = [Vector(co) for co in ((radius_x, 0, 0), (0, radius_y, 0),
                                   (-radius_x, 0, 0), (0, -radius_y, 0))]
    knots = []
    for index, point in enumerate(points):
        tangent = 0.5522847498307936 * points[(index + 1) % 4]
        knots.append((point, point - tangent, point + tangent, False))
    return knots


def _radial_knots(radii, smooth=False, clockwise=False):
    count = len(radii)
    step = (-1 if clockwise else 1) * 2 * pi / count
    knots = []
    for index, radius in enumerate(radii):
        angle = index * step
        x, y = radius * cos(angle), radius * sin(angle)
        point = Vector((x, y, 0))
        tangent = (4 / 3) * tan(step / 4) * Vector((-y, x, 0)) if smooth else Vector()
        knots.append((point, point - tangent, point + tangent, not smooth))
    return knots


def _spline_data(name, source, uid):
    curves = _compact_splines(source)
    note = None
    if not curves:
        for ref_index in (1, 0):
            params = _parameters(source, ref_index)
            length = _number(params, 0, 0.0)
            width = _number(params, 1, 0.0)
            if uid == _CIRCLE and length > 0.0 and set(params) == {0}:
                curves = [(_ellipse_knots(length, length), True)]
                break
            # Autodesk SDK iStdPlug.h: ELLIPSE_LENGTH = 0, ELLIPSE_WIDTH = 1.
            if uid == _ELLIPSE and length > 0.0 and width > 0.0 and set(params) <= {0, 1, 2, 3}:
                curves = [(_ellipse_knots(width / 2, length / 2), True)]
                if params.get(3):
                    note = 'Imported the outer ellipse. The inner contour was skipped.'
                break
            if uid == _RECTANGLE and length > 0.0 and width > 0.0:
                curves = [(_rectangle_knots(width, length, _number(params, 2, 0.0)), True)]
                break
            if uid == _DONUT and length > 0.0 and width > 0.0 and set(params) == {0, 1}:
                inner, outer = sorted((length, width))
                curves = [(_ellipse_knots(outer, outer), True),
                          (_radial_knots([inner] * 4, smooth=True, clockwise=True), True)]
                break
            if uid == _NGON:
                sides = params.get(1)
                if isinstance(sides, int) and 3 <= sides <= 1024 and length > 0.0:
                    circular = bool(params.get(2, 0))
                    radius = length / cos(pi / sides) if not circular and params.get(4, 1) == 0 else length
                    curves = [(_radial_knots([radius] * sides, smooth=circular), True)]
                    if params.get(3):
                        note = 'Imported the NGon without corner rounding'
                    break
            if uid == _STAR:
                points = params.get(2)
                if isinstance(points, int) and 3 <= points <= 1024 and length > 0.0 and width > 0.0:
                    curves = [(_radial_knots([width, length] * points), True)]
                    if any(params.get(index) for index in (3, 4, 5)):
                        note = 'Imported the base Star without distortion or corner rounding'
                    break
    if not curves:
        raise ValueError('No supported saved spline geometry')

    data = bpy.data.curves.new(name, 'CURVE')
    data.dimensions = '3D'
    for knots, closed in curves:
        spline = data.splines.new('BEZIER')
        spline.use_cyclic_u = closed
        spline.bezier_points.add(len(knots) - 1)
        for index, (co, left, right, straight) in enumerate(knots):
            previous_co, _, _, previous_straight = knots[index - 1]
            if previous_straight and (closed or index > 0):
                left = co.lerp(previous_co, 1 / 3)
            if straight and (closed or index < len(knots) - 1):
                right = co.lerp(knots[(index + 1) % len(knots)][0], 1 / 3)
            point = spline.bezier_points[index]
            point.co = co
            point.handle_left_type = point.handle_right_type = 'FREE'
            point.handle_left = left
            point.handle_right = right
    return data, note


def get_look_at(node):
    from . import import_max

    controller = _references(node).get(0)
    if import_max.get_guid(controller) != _LOOK_AT:
        return None
    refs = _references(controller)
    target = refs.get(0)
    position = refs.get(1)
    if target is None or position is None:
        return None
    roll_controller = refs.get(2)
    roll = roll_controller.get_first(0x2501) if roll_controller else None
    roll = roll.data[0] if roll and isinstance(roll.data, tuple) and roll.data else 0.0
    return target, import_max.get_position(position), roll if isfinite(roll) else 0.0


def finalize_camera(obj, source, target_distance=None, length_scale=1.0):
    from . import import_max

    uid = import_max.get_guid(source)
    if uid == _PHYSICAL_CAMERA:
        # Physical Camera's ParamBlock2 stores film width and focal length in mm.
        params = import_max.get_primitive_parameters(source)
        film_width = import_max.get_primitive_float(params, 4)
        focal_length = import_max.get_primitive_float(params, 5)
        if film_width > 0 and focal_length > 0:
            obj.data.sensor_width = film_width
            obj.data.lens = focal_length
            obj['max_import_note'] = 'Imported the saved Physical Camera lens and film width. Advanced optics and exposure use Blender defaults.'
        else:
            obj['max_import_note'] = 'Physical Camera lens or film width was unavailable. Used Blender camera defaults.'
        return

    params = _parameters(source, 0)
    data = obj.data
    notes = []
    field_of_view = _number(params, 0)
    valid_angle = field_of_view is not None and 0 < field_of_view < pi
    if valid_angle:
        data.angle = field_of_view
    else:
        notes.append('Missing or invalid saved field of view')

    if source.get_first(_CAMERA_ORTHOGRAPHIC) is not None:
        data.type = 'ORTHO'
        if uid == 0x1001:
            target_distance = _number(params, 1, 0.0) * length_scale
        if valid_angle and target_distance is not None and isfinite(target_distance) and target_distance > 0:
            data.ortho_scale = 2 * target_distance * tan(field_of_view / 2)
        else:
            notes.append('Missing saved view distance or angle for orthographic scale')

    if source.get_first(_CAMERA_MANUAL_CLIP) is not None:
        near_clip = _number(params, 2, 0.0) * length_scale
        far_clip = _number(params, 3, 0.0) * length_scale
        if isfinite(near_clip) and isfinite(far_clip) and 0 < near_clip < far_clip:
            data.clip_start = near_clip
            data.clip_end = far_clip
        else:
            notes.append('Missing or invalid saved manual clipping planes')
    if notes:
        obj['max_import_note'] = '; '.join(notes)


def create_scene_object(context, node, source):
    from . import import_max

    uid = import_max.get_guid(source)
    superclass = import_max.get_super_id(source)
    name = import_max.get_node_name(node)
    note = None
    if superclass == 0x40 and uid in _SPLINE_TYPES:
        data, note = _spline_data(name, source, uid)
        if uid == _TEXT:
            note = 'Imported saved text outlines as editable curves'
    elif superclass == 0x10 and uid == _TEXT_PLUS:
        body = _text_plus_body(source)
        data = bpy.data.curves.new(name, 'FONT')
        data.body = body
        note = 'Imported the saved TextPlus characters. Font, layout and extrusion use Blender defaults.'
    elif superclass == 0x20 and uid in _CAMERA_TYPES:
        data = bpy.data.cameras.new(name)
        data.sensor_fit = 'HORIZONTAL'
    elif superclass == 0x30 and uid in _PHOTOMETRIC_SHAPES:
        data, note = _photometric_light(name, source, _PHOTOMETRIC_SHAPES[uid])
    elif superclass == 0x30 and uid in _LIGHT_TYPES:
        kind = _LIGHT_TYPES[uid]
        params = _parameters(source, 0)
        data = bpy.data.lights.new(name, kind)
        color = params.get(0)
        if isinstance(color, tuple):
            data.color = tuple(max(0.0, min(channel, 1.0)) for channel in color)
        multiplier = _number(params, 1)
        if multiplier is not None:
            data['max_multiplier'] = multiplier
            data.energy *= max(0.0, multiplier)
        enabled = source.get_first(0x2580)
        if enabled is not None and enabled.data == b'\x00\x00':
            data.energy = 0.0
        if kind == 'SPOT':
            angle = _number(params, 5)
            if angle is not None and 0 < angle < 180:
                data.spot_size = radians(angle)
                hotspot = _number(params, 4)
                if hotspot is not None:
                    data.spot_blend = max(0.0, min(1.0, 1.0 - hotspot / angle))
        note = 'Standard light; intensity and falloff are approximate'
    elif superclass == 0x10 and uid == _TARGET:
        data = None
    else:
        return None

    obj = bpy.data.objects.new(name, data)
    context.view_layer.active_layer_collection.collection.objects.link(obj)
    if note is not None:
        obj['max_import_note'] = note
    return [obj]
