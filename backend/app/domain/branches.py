"""Shared identification of tube-wall branch fittings across model and engine."""
import math

WALL_KINDS = frozenset({'olet', 'seton', 'boss', 'pad', 'tap'})


def is_wall_branch(component):
    return component.kind == 'olet' or (component.skey.upper() in {'TESO', 'TERF', 'TSSO', 'TSRF', 'TESR', 'RPBW', 'RPSW', 'HCSW'} and
        bool(component.segments) and
        bool(component.run_ports) and all(math.dist(point, component.segments[0][1]) < .15 for point in component.run_ports))
