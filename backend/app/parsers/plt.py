"""Strict native PDMS big-endian pen stream decoder, in paper millimetres."""
import struct

from app.domain.models import InputError, Plot


def parse_plt(data: bytes, *, stroke=None) -> Plot:
    if len(data) < 22 or len(data) % 2 or len(data) > 80*1024*1024:
        raise InputError('PLT 长度无效，当前仅支持 PDMS 原生二进制 PLT。')
    words = struct.unpack(f'>{(len(data)-16)//2}H', data[16:])
    paths, segments, path = [], [], []
    point = (0, 0)
    width = height = None
    index = count = 0
    ended = False
    previous = None

    def take(size):
        nonlocal index
        if index+size > len(words):
            raise InputError(f'PLT 指令在字节 {16+2*index} 被截断。')
        result = words[index:index+size]
        index += size
        return result

    while index < len(words):
        location = 16+2*index
        operation, = take(1)
        count += 1
        old, draw, moved = point, False, False
        if operation == 11:
            height, width = take(2)
        elif operation == 7:
            if take(2) != (0, 0):
                raise InputError(f'PLT 字节 {location} 含未支持的属性指令。')
        elif operation in (0, 10) or (operation == 2 and previous == 7):
            pass
        elif operation in (3, 4):
            point = tuple(take(2))
            draw, moved = operation == 4, operation == 3
        elif operation == 5:
            x, = take(1)
            point, draw = (x, point[1]), True
        elif operation == 6:
            y, = take(1)
            point, draw = (point[0], y), True
        elif 10201 <= operation <= 30602:
            draw = operation >= 20402
            delta = operation-(25502 if draw else 15301)
            dx = (delta+50)//101
            dy = delta-dx*101
            point = (point[0]+dx, point[1]+dy)
            moved = not draw
        elif operation == 1:
            ended = True
            break
        else:
            raise InputError(f'PLT 字节 {location} 的指令 {operation} 尚未支持，停止还原以避免漏画。')
        if moved:
            if len(path) > 1:
                paths.append(path)
            path = [tuple(value/10 for value in point)]
        elif draw and old != point:
            a, b = tuple(value/10 for value in old), tuple(value/10 for value in point)
            if stroke is not None:
                stroke(location, 16+2*index, a, b, point)
            if not path:
                path = [a]
            path.append(b)
            segments.append((a, b))
        previous = operation
    if len(path) > 1:
        paths.append(path)
    if not ended or not width or not height or any(word != 15301 for word in words[index:]):
        raise InputError('PLT 缺少图幅、结束指令或包含未识别的尾部数据。')
    return Plot(width/10, height/10, paths, segments, count)
