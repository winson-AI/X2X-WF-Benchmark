"""Project explicitly located gestures at the device boundary, once per end."""
import math

import geometry_contract as geo


def resolve_space(block, end):
    if not isinstance(block, dict):
        raise ValueError('expected captureSpace')
    if 'rawViewport' not in block:
        if set(block) != {'source', 'target'}:
            raise ValueError('captureSpace requires both ends')
        block = block[end]
    return geo.validate_space(block)


def project(step, end, cs):
    """Return a device command. Retain the original action separately as evidence."""
    action = step.get('action')
    if action not in ('tap', 'swipe', 'text'):
        raise ValueError('unsupported device action')
    if ('args' in step) == ('argsByEnd' in step):
        raise ValueError('expected args or argsByEnd')
    args = step.get('args')
    if 'argsByEnd' in step:
        by_end = step['argsByEnd']
        if not isinstance(by_end, dict) or set(by_end) != {'source', 'target'}:
            raise ValueError('argsByEnd requires both ends')
        args = by_end[end]
    if not isinstance(args, list):
        raise ValueError('expected argument array')
    command = {k: step[k] for k in ('action', 'atMs', 'stepId') if k in step}
    if 'stepId' in step and (not isinstance(step['stepId'], str) or not step['stepId'].strip()):
        raise ValueError('invalid stepId')
    if action == 'text':
        if len(args) != 1 or not isinstance(args[0], str):
            raise ValueError('invalid text input')
        return dict(command, args=args)
    if len(args) != (2 if action == 'tap' else 5):
        raise ValueError('invalid gesture arguments')
    space = step.get('coordinateSpace', 'raw-screen')
    unit = step.get('unit')
    area = cs['contentBounds']
    rotation = step.get('rotation', 0)
    if space == 'raw-screen':
        if unit not in (None, 'px') or rotation:
            raise ValueError('device input requires unrotated px')
        source = cs['rawViewport']
        dest = [0, 0, *source]
    elif space == 'app-content' and unit in (None, 'px'):
        source, dest = cs['contentViewport'], area
    elif space == 'normalized' and unit in (None, 'ratio'):
        source, dest = [1, 1], area
    elif space == 'logical' and unit in ('logical', 'dp', 'vp', 'pt', 'css-px'):
        source, dest = geo.viewport(step.get('logicalViewport')), area
    else:
        raise ValueError('incompatible gesture space and unit')
    values = []
    x0, y0, right, bottom = geo.ltrb(area)
    for i in range(0, 2 if action == 'tap' else 4, 2):
        point = args[i:i+2]
        p = geo.map_point(point, source, dest, rotation=rotation)
        if not all(0 <= value < limit for value, limit in zip(point, source)):
            raise ValueError('gesture outside input viewport')
        if space == 'raw-screen' and not all(type(v) is int for v in point):
            raise ValueError('raw device input requires integer pixels')
        # A mapped point belongs to its containing half-open pixel. Reversing
        # an axis maps its zero edge exactly to the opposite outer edge.
        x, y = map(math.floor, p)
        if x == right and ((rotation == 90 and point[1] == 0) or (rotation == 180 and point[0] == 0)):
            x -= 1
        if y == bottom and ((rotation == 270 and point[0] == 0) or (rotation == 180 and point[1] == 0)):
            y -= 1
        if not x0 <= x < right or not y0 <= y < bottom:
            raise ValueError('gesture outside capture area')
        values.extend([x, y])
    if action == 'swipe':
        if type(args[4]) is not int or args[4] < 0:
            raise ValueError('invalid swipe duration in ms')
        values.append(args[4])
    return dict(command, args=values)


def device_request(item, end, size, block, builtin):
    cs = (resolve_space(block, end) if block is not None else
          geo.capture_space(size, [0, 0, *size], mode='full-screen', pre_cropped=False))
    if cs['rawViewport'] != size or cs['preCropped']:
        raise ValueError('device capture requires actual raw viewport')
    result = dict(item)
    if block is not None:
        result['captureSpace'] = cs
    if builtin and item.get('interactions'):
        result['inputActions'] = item['interactions']
        result['interactions'] = [project(step, end, cs) for step in item['interactions']]
    return result
