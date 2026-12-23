# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesh soundness counts for a plain vertex and face list (pure Python): what Export Correction Bundle and a baked
piece's review metrics record. The original construction recipes that lived here went with Create Piece."""
from collections import defaultdict
import math


def audit(vertices, faces):
    edges=defaultdict(list)
    degenerate,duplicates,winding=[],[],[]
    seen=set()
    aspects=[]
    for fi,f in enumerate(faces):
        key=tuple(sorted(f))
        if key in seen: duplicates.append(fi)
        seen.add(key)
        points=[vertices[i] for i in f]
        n=[0.,0.,0.]
        for a,b in zip(points,points[1:]+points[:1]):
            n[0]+=(a[1]-b[1])*(a[2]+b[2]);n[1]+=(a[2]-b[2])*(a[0]+b[0]);n[2]+=(a[0]-b[0])*(a[1]+b[1])
        lengths=[]
        for a,b in zip(f,f[1:]+f[:1]):
            edges[tuple(sorted((a,b)))].append((fi,a,b))
            lengths.append(math.dist(vertices[a],vertices[b]))
        if len(set(f)) < 3 or sum(v*v for v in n)<1e-16 or min(lengths)<1e-8:
            degenerate.append(fi)
        elif len(f)==4:
            aspects.append(max(lengths)/min(lengths))
    for key,users in edges.items():
        if len(users)==2 and users[0][1:]==users[1][1:]: winding.append(key)
    aspects.sort()
    return {'vertices':len(vertices),'faces':len(faces),'triangles':sum(len(f)-2 for f in faces),
            'degenerate_faces':len(degenerate),'duplicate_faces':len(duplicates),
            'nonmanifold_edges':sum(len(v)>2 for v in edges.values()),
            'inconsistent_edges':len(winding),'boundary_edges':sum(len(v)==1 for v in edges.values()),
            'quad_aspect_p90':round(aspects[min(len(aspects)-1,int(.9*len(aspects)))],3) if aspects else None}


def signed_area(points):
    """Signed area of a polygon seen from above (x, y of each point; tuples or Vectors): positive anticlockwise."""
    return 0.5 * sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
                     for i in range(len(points)))


def cross2(o, a, b):
    """z of (a - o) × (b - o) seen from above: positive when o, a, b turn anticlockwise."""
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
