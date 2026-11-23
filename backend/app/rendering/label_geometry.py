"""Shared label outlines and leader attachment for PDF and SVG."""
import math
from app.rendering.fonts import LABEL_HEIGHT_MM,label_metrics


def outline(row):
    _, width = label_metrics(row['number'])
    if row.get('object_type', 'weld') != 'weld':
        return 'rectangle', width, LABEL_HEIGHT_MM
    if row.get('classification') == 'field':
        return 'diamond', max(8., width*1.5), max(8., LABEL_HEIGHT_MM*1.6)
    return 'ellipse', width, LABEL_HEIGHT_MM


def leader(root,center,box,shape):
    dx,dy=root[0]-center[0],root[1]-center[1]
    rx,ry=(box[2]-box[0])/2,(box[3]-box[1])/2
    x, y = abs(dx/rx), abs(dy/ry)
    if shape == 'diamond':
        scale = 1/(x+y)
    elif shape == 'rectangle':
        scale = 1/max(x, y)
    else:
        scale = 1/math.hypot(x, y)
    return [list(root),[center[0]+dx*scale,center[1]+dy*scale]]


def diamond(center,box):
    x,y=center;left,bottom,right,top=box
    return [(x,top),(right,y),(x,bottom),(left,y)]
