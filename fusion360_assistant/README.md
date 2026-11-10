# Constraint-aware AI assistant for Fusion 360 (MSc prototype)

> The AI proposes. Deterministic checks decide. The engineer approves.

Status: **build step 1 of 8**: the demo bracket script. The other folders are empty placeholders for later steps.

## Step 1: build the demo bracket

1. In Fusion 360, open **Utilities → Add-Ins → Scripts and Add-Ins**.
2. Click **+** next to *My Scripts* and select the folder `scripts/build_demo_bracket/`.
3. Select `build_demo_bracket` and click **Run**.

The script opens a new design and builds:

| Item | Detail |
|---|---|
| Base | 80 × 40 × 8 mm plate; bottom face = `mating_face` (LOCKED_INTERFACE) |
| Upright | 10 mm wall at X = 0, 60 mm above the base; top face = `upright_top` (CLEARANCE_FACE) |
| Fillets | `fillet_radius` = 2 mm on the two long top edges of the upright |
| Holes | Ø6.6 mm at X = 65 and X = 35, Y = 20; `hole_1`, `hole_2` (LOCKED_INTERFACE) |
| Neighbour | separate component, 40 × 40 × 10 mm block, bottom at Z = `neighbour_z` = 78 mm; `neighbour_bottom` (NEIGHBOUR_FACE) |

Expected clearance: 78 − (8 + 60) = **10.000 mm**.

User parameters: `base_length`, `base_width`, `base_thickness`, `hole_spacing`, `hole_edge_offset`, `hole_diameter`, `upright_height`, `upright_thickness`, plus `fillet_radius` and `neighbour_z`.

Each tagged face has two attributes in group `intent`: `role` and `id`.

When it finishes, the script shows a summary and writes `scripts/build_demo_bracket/build_result.json` with the parameters, face fingerprints in mm, clearance, volume, mass, the bounding box, how far each sketch is constrained, and timeline health.

### Deviations from the brief
- The script sits in its own folder with a `.manifest`, as Fusion needs (`scripts/build_demo_bracket/build_demo_bracket.py`).
- Two extra user parameters were added: `fillet_radius` and `neighbour_z`. `neighbour_z` belongs in the locked list of the intent spec.
