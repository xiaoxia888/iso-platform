"""Order object anchors along IDF connectivity, with coordinate fallback."""
from collections import defaultdict
from app.domain.geometry import point_key, segment_distance


def topology_ranks(model, rows):
    graph=defaultdict(list)
    points=[tuple(r['xyz_mm']) for r in rows]
    for part in model.components:
        if part.kind in {'support','bolt','weld'}:continue
        for leg,(a,b) in enumerate(part.segments):
            controls={0.:a,1.:b}
            for point in points:
                gap,fraction=segment_distance(point,a,b)
                if gap<.15 and 0<fraction<1:controls[fraction]=point
            ordered=[controls[k] for k in sorted(controls)]
            for index,(left,right) in enumerate(zip(ordered,ordered[1:])):
                ka,kb=point_key(left,2),point_key(right,2)
                if ka==kb:continue
                edge=(part.id,leg,index)
                graph[ka].append((part.line,leg,index,kb,edge))
                graph[kb].append((part.line,leg,index,ka,edge))
    starts=sorted(graph,key=lambda p:(len(graph[p])!=1,min(e[:3] for e in graph[p]),p))
    rank={};seen=set()
    for start in starts:
        stack=[start]
        while stack:
            point=stack.pop()
            if point not in rank:rank[point]=len(rank)
            for *_,other,edge in sorted(graph[point],reverse=True):
                if edge not in seen:seen.add(edge);stack.append(other)
    return rank


def object_sort(row,ranks):
    x,y,z=row['xyz_mm'];rank=ranks.get(point_key(row['xyz_mm'],2))
    return (0,rank,row['source_line']) if rank is not None else (1,z,x,y,row['object_id'])
