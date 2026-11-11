"""Build the demo L-bracket and the neighbouring part in a new Fusion 360 design.

Build step 1 of the constraint-aware assistant prototype.

What it creates (all values in mm, driven by named user parameters):
  - Base plate (base_length x base_width x base_thickness) on the XY plane.
    Its bottom face (Z = 0) is the MATING FACE.
  - Upright wall (upright_thickness x base_width), standing at X = 0,
    top at Z = base_thickness + upright_height.
  - Fillets (fillet_radius) on the two long top edges of the upright.
  - Two through holes (hole_diameter), positioned from the sketch origin:
        hole_1 centre X = base_length - hole_edge_offset
        hole_2 centre X = base_length - hole_edge_offset - hole_spacing
        both at   Y = base_width / 2
  - A separate "Neighbour" component: a 40 x 40 x 10 mm block whose bottom
    face sits at Z = neighbour_z, directly above the upright.

Intent attributes (group "intent"):
  role = LOCKED_INTERFACE  ids: hole_1, hole_2, mating_face
  role = CLEARANCE_FACE    id:  upright_top
  role = NEIGHBOUR_FACE    id:  neighbour_bottom

Fusion API notes:
  * Internal length unit is CENTIMETRES. Sketch coordinates, centroids,
    radii and measurement results are all in cm. We convert to mm only when
    reporting (CM_TO_MM).
  * Geometry is drawn at approximate positions first, then sketch dimensions
    are added and their expressions set to the user parameters, so the
    parameters drive the geometry.
  * BRep objects (bodies, faces) can become stale after a later feature is
    added, so they are fetched again after each feature.
"""

import json
import os
import traceback

import adsk.core
import adsk.fusion

CM_TO_MM = 10.0
TOL_CM = 1e-6

# name -> (expression, comment). Order matters: later ones may reference earlier ones.
USER_PARAMETERS = [
    ("base_length", "80 mm", "Base plate length along X (locked)"),
    ("base_width", "40 mm", "Base plate width along Y (locked)"),
    ("base_thickness", "8 mm", "Base plate thickness along Z"),
    ("hole_spacing", "30 mm", "Centre distance between hole_1 and hole_2 (locked)"),
    ("hole_edge_offset", "15 mm", "Distance from base far edge to hole_1 centre (locked)"),
    ("hole_diameter", "6.6 mm", "Through-hole diameter, M6 clearance (locked)"),
    ("upright_height", "60 mm", "Upright wall height above the base (editable 40..80)"),
    ("upright_thickness", "10 mm", "Upright wall thickness along X (editable 6..15)"),
    ("fillet_radius", "2 mm", "Fillet on the long top edges of the upright"),
    ("neighbour_z", "78 mm", "Z of the neighbouring part's bottom face (not part of the bracket)"),
]


def run(context):
    ui = None
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = adsk.fusion.Design.cast(app.activeProduct)
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType
        design.fusionUnitsManager.distanceDisplayUnits = (
            adsk.fusion.DistanceUnits.MillimeterDistanceUnits
        )
        root = design.rootComponent

        _add_user_parameters(design)
        v = _param_values_cm(design)

        _build_base(root, v)
        _build_upright(root, v)
        _build_fillets(root)
        _build_holes(root, v)
        bracket = root.bRepBodies.item(0)
        bracket.name = "Bracket"

        neighbour_occ = _build_neighbour(root)

        _tag_faces(root, neighbour_occ)
        result = _summary(app, design, root, neighbour_occ)

        out_path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "build_result.json")
        with open(out_path, "w") as f:
            json.dump(result, f, indent=2)

        ui.messageBox(
            "Demo bracket built.\n\n"
            "Clearance upright_top -> neighbour_bottom: {:.3f} mm\n"
            "Tagged entities: {}\n"
            "Unhealthy timeline items: {}\n\n"
            "Full result written to:\n{}".format(
                result["clearance_mm"],
                ", ".join(sorted(result["tags"].keys())),
                len(result["unhealthy_timeline"]),
                out_path,
            )
        )
    except Exception:
        if ui:
            ui.messageBox("Failed:\n{}".format(traceback.format_exc()))


# ---------------------------------------------------------------- parameters

def _add_user_parameters(design):
    params = design.userParameters
    for name, expr, comment in USER_PARAMETERS:
        params.add(name, adsk.core.ValueInput.createByString(expr), "mm", comment)


def _param_values_cm(design):
    # Parameter.value is always in internal units (cm) for lengths.
    return {p.name: p.value for p in design.userParameters}


# ---------------------------------------------------------------- sketch helpers

def _p(x, y):
    return adsk.core.Point3D.create(x, y, 0)


def _find_point(lines, x, y):
    """Return the rectangle corner SketchPoint at (x, y) in cm.

    We search by coordinate instead of relying on the order of the lines
    returned by addTwoPointRectangle, which is not documented.
    """
    for line in lines:
        for sp in (line.startSketchPoint, line.endSketchPoint):
            g = sp.geometry
            if abs(g.x - x) < TOL_CM and abs(g.y - y) < TOL_CM:
                return sp
    raise RuntimeError("Rectangle corner ({}, {}) cm not found".format(x, y))


def _constrained_rectangle(sketch, width_cm, height_cm, width_expr, height_expr):
    """Rectangle with one corner fixed on the sketch origin and both sides dimensioned."""
    lines = sketch.sketchCurves.sketchLines.addTwoPointRectangle(_p(0, 0), _p(width_cm, height_cm))
    p00 = _find_point(lines, 0, 0)
    pw0 = _find_point(lines, width_cm, 0)
    p0h = _find_point(lines, 0, height_cm)

    sketch.geometricConstraints.addCoincident(p00, sketch.originPoint)
    dims = sketch.sketchDimensions
    d_w = dims.addDistanceDimension(
        p00, pw0, adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation,
        _p(width_cm / 2, -1.0))
    d_w.parameter.expression = width_expr
    d_h = dims.addDistanceDimension(
        p00, p0h, adsk.fusion.DimensionOrientations.VerticalDimensionOrientation,
        _p(-1.0, height_cm / 2))
    d_h.parameter.expression = height_expr
    return sketch.profiles.item(0)


def _extrude(root, profiles, distance_expr, operation, name):
    extrudes = root.features.extrudeFeatures
    ext_in = extrudes.createInput(profiles, operation)
    ext_in.setDistanceExtent(False, adsk.core.ValueInput.createByString(distance_expr))
    feat = extrudes.add(ext_in)
    feat.name = name
    return feat


# ---------------------------------------------------------------- features

def _build_base(root, v):
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = "Sk_Base"
    prof = _constrained_rectangle(sk, v["base_length"], v["base_width"], "base_length", "base_width")
    _extrude(root, prof, "base_thickness",
             adsk.fusion.FeatureOperations.NewBodyFeatureOperation, "Base")


def _build_upright(root, v):
    # Footprint starts at Z = 0 and overlaps the base, so the join merges cleanly.
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = "Sk_Upright"
    prof = _constrained_rectangle(sk, v["upright_thickness"], v["base_width"],
                                  "upright_thickness", "base_width")
    _extrude(root, prof, "base_thickness + upright_height",
             adsk.fusion.FeatureOperations.JoinFeatureOperation, "Upright")


def _planar_faces(body):
    return [f for f in body.faces
            if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType]


def _top_face(body):
    return max(_planar_faces(body), key=lambda f: f.centroid.z)


def _bottom_face(body):
    return min(_planar_faces(body), key=lambda f: f.centroid.z)


def _build_fillets(root):
    body = root.bRepBodies.item(0)
    top = _top_face(body)
    edges = adsk.core.ObjectCollection.create()
    for e in top.edges:
        a, b = e.startVertex.geometry, e.endVertex.geometry
        if abs(a.x - b.x) < TOL_CM:  # edge runs along Y = a long top edge
            edges.add(e)
    if edges.count != 2:
        raise RuntimeError("Expected 2 long top edges on the upright, found {}".format(edges.count))

    fillets = root.features.filletFeatures
    f_in = fillets.createInput()
    radius = adsk.core.ValueInput.createByString("fillet_radius")
    # API changed: newer Fusion uses edgeSetInputs.addConstantRadiusEdgeSet;
    # older builds have FilletFeatureInput.addConstantRadiusEdgeSet. Try both.
    if hasattr(f_in, "edgeSetInputs"):
        f_in.edgeSetInputs.addConstantRadiusEdgeSet(edges, radius, True)
    else:
        f_in.addConstantRadiusEdgeSet(edges, radius, True)
    feat = fillets.add(f_in)
    feat.name = "Upright_Fillets"


def _build_holes(root, v):
    # Design intent, with the minimum set of constraints:
    #   hole_1: X = base_length - hole_edge_offset, Y = base_width / 2 (from origin)
    #   hole_2: same Y as hole_1 (horizontal constraint), hole_spacing to the left
    #   both:   hole_diameter (hole_2 via an equal constraint)
    # A first version gave each hole its own X and Y dimensions from the origin;
    # Fusion rejected one of them with VCS_SKETCH_OVER_CONSTRAINTS.
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = "Sk_Holes"
    dims = sk.sketchDimensions
    cons = sk.geometricConstraints
    H = adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation
    V = adsk.fusion.DimensionOrientations.VerticalDimensionOrientation
    y = v["base_width"] / 2
    r = v["hole_diameter"] / 2
    x1 = v["base_length"] - v["hole_edge_offset"]
    x2 = x1 - v["hole_spacing"]

    circles = sk.sketchCurves.sketchCircles
    c1 = circles.addByCenterRadius(_p(x1, y), r)
    c2 = circles.addByCenterRadius(_p(x2, y), r)
    p1, p2 = c1.centerSketchPoint, c2.centerSketchPoint

    def step(label, fn):
        # Name the failing step: Fusion's sketch errors do not say which entity.
        try:
            return fn()
        except RuntimeError as e:
            raise RuntimeError("Sk_Holes step '{}' failed: {}".format(label, e))

    def dim(label, a, b, orient, text_pt, expr):
        d = step(label, lambda: dims.addDistanceDimension(a, b, orient, text_pt))
        step(label + " expression", lambda: setattr(d.parameter, "expression", expr))

    step("hole_2 level with hole_1", lambda: cons.addHorizontalPoints(p1, p2))
    dim("hole_1 X", sk.originPoint, p1, H, _p(x1, -1.5), "base_length - hole_edge_offset")
    dim("hole_1 Y", sk.originPoint, p1, V, _p(x1 + 1.0, y / 2), "base_width / 2")
    dim("hole_spacing", p2, p1, H, _p((x1 + x2) / 2, y + 1.5), "hole_spacing")
    d_d = step("hole_1 diameter",
               lambda: dims.addDiameterDimension(c1, _p(x1 + r + 0.5, y + r + 0.5)))
    d_d.parameter.expression = "hole_diameter"
    step("hole_2 equal to hole_1", lambda: cons.addEqual(c1, c2))

    profs = adsk.core.ObjectCollection.create()
    for i in range(sk.profiles.count):
        profs.add(sk.profiles.item(i))
    _extrude(root, profs, "base_thickness",
             adsk.fusion.FeatureOperations.CutFeatureOperation, "Holes")


def _build_neighbour(root):
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = "Neighbour"

    planes = comp.constructionPlanes
    pl_in = planes.createInput()
    pl_in.setByOffset(comp.xYConstructionPlane, adsk.core.ValueInput.createByString("neighbour_z"))
    plane = planes.add(pl_in)
    plane.name = "Neighbour_Plane"

    sk = comp.sketches.add(plane)
    sk.name = "Sk_Neighbour"
    # Literal sizes on purpose: the neighbour must not depend on bracket parameters.
    prof = _constrained_rectangle(sk, 4.0, 4.0, "40 mm", "40 mm")
    extrudes = comp.features.extrudeFeatures
    ext_in = extrudes.createInput(prof, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    ext_in.setDistanceExtent(False, adsk.core.ValueInput.createByString("10 mm"))
    feat = extrudes.add(ext_in)
    feat.name = "Neighbour_Block"
    comp.bRepBodies.item(0).name = "Neighbour"
    return occ


# ---------------------------------------------------------------- tagging

def _tag(entity, role, entity_id):
    # One attribute per (group, name) per entity. "role" is what
    # design.findAttributes("intent", "role") looks up; "id" names the entity.
    entity.attributes.add("intent", "role", role)
    entity.attributes.add("intent", "id", entity_id)


def _tag_faces(root, neighbour_occ):
    bracket = root.bRepBodies.item(0)

    holes = []
    for f in bracket.faces:
        if f.geometry.surfaceType != adsk.core.SurfaceTypes.CylinderSurfaceType:
            continue
        cyl = f.geometry  # adsk.core.Cylinder
        if abs(abs(cyl.axis.z) - 1.0) < 1e-6:  # axis along Z -> hole, not a fillet
            holes.append((cyl.origin.x, f))
    if len(holes) != 2:
        raise RuntimeError("Expected 2 hole faces, found {}".format(len(holes)))
    holes.sort(key=lambda t: t[0], reverse=True)  # hole_1 is nearest the far edge
    _tag(holes[0][1], "LOCKED_INTERFACE", "hole_1")
    _tag(holes[1][1], "LOCKED_INTERFACE", "hole_2")

    _tag(_bottom_face(bracket), "LOCKED_INTERFACE", "mating_face")
    _tag(_top_face(bracket), "CLEARANCE_FACE", "upright_top")

    # Tag the native face of the component body (attributes live on the
    # native entity). For measuring in the root context we use a proxy.
    nb_body = neighbour_occ.component.bRepBodies.item(0)
    _tag(_bottom_face(nb_body), "NEIGHBOUR_FACE", "neighbour_bottom")


# ---------------------------------------------------------------- summary

def _mm(v):
    return round(v * CM_TO_MM, 4)


def _pt_mm(p):
    return [_mm(p.x), _mm(p.y), _mm(p.z)]


def _fingerprint(face):
    g = face.geometry
    if g.surfaceType == adsk.core.SurfaceTypes.CylinderSurfaceType:
        return {"type": "cylinder", "axis_origin_mm": _pt_mm(g.origin),
                "axis_direction": [g.axis.x, g.axis.y, g.axis.z],
                "radius_mm": _mm(g.radius)}
    # Use the evaluator for the outward normal; Plane.normal may point inward.
    _, n = face.evaluator.getNormalAtPoint(face.pointOnFace)
    return {"type": "plane", "point_mm": _pt_mm(face.pointOnFace),
            "normal": [n.x, n.y, n.z], "area_mm2": round(face.area * 100.0, 4)}


def _summary(app, design, root, neighbour_occ):
    tags = {}
    faces_by_id = {}
    for attr in design.findAttributes("intent", "id"):
        ent = attr.parent
        role = ent.attributes.itemByName("intent", "role").value
        tags[attr.value] = {"role": role, "fingerprint": _fingerprint(ent)}
        faces_by_id[attr.value] = ent

    top = faces_by_id["upright_top"]
    nb = faces_by_id["neighbour_bottom"].createForAssemblyContext(neighbour_occ)
    clearance_cm = app.measureManager.measureMinimumDistance(top, nb).value

    bracket = root.bRepBodies.item(0)
    props = bracket.physicalProperties
    bb = bracket.boundingBox

    unhealthy = []
    for item in design.timeline:
        ent = item.entity
        state = getattr(ent, "healthState", None)
        if state is not None and state != adsk.fusion.FeatureHealthStates.HealthyFeatureHealthState:
            unhealthy.append({"name": getattr(ent, "name", "?"), "state": int(state)})

    sketches = {}
    for sk in root.sketches:
        sketches[sk.name] = all(c.isFullyConstrained for c in sk.sketchCurves)

    return {
        "units": "mm",
        "parameters": {p.name: {"expression": p.expression, "value_mm": _mm(p.value),
                                "comment": p.comment} for p in design.userParameters},
        "tags": tags,
        "clearance_mm": _mm(clearance_cm),
        "bracket": {
            "volume_mm3": round(props.volume * 1000.0, 3),
            "mass_kg": round(props.mass, 6),
            "bbox_min_mm": _pt_mm(bb.minPoint),
            "bbox_max_mm": _pt_mm(bb.maxPoint),
            "is_solid": bracket.isSolid,
        },
        "sketches_fully_constrained": sketches,
        "unhealthy_timeline": unhealthy,
    }
