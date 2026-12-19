# Game tool scope

Load after the GAME GEOMETRY RULE in `skills/meta/do/SKILL.md` picks `game-dev`, to choose the tool for each deliverable. The `game-dev` references hold setup and commands.

| Tool | Use it for | `game-dev` reference |
|---|---|---|
| Sculta (formerly Forma) | Dimensioned solids, cuts, profiles, repeated parts, part and group pivots, transparent previews of modeled props, weighted normals, automatic UV0 and tangents, vertex colors, decal anchors, lower-detail rigid meshes | `forma.md` |
| BoneDry | Animated GLB mechanisms, procedural rigs, authored IK, supported XPBD cloth previews | `bonedry.md` |
| Clipen | Vector profiles | `nebula.md` |
| hypbr | Tileable PBR maps | `nebula.md` |
| Hullyeah | Convex hulls and LODs | `nebula.md` |
| Jolteon | Lit previews | `nebula.md` |
| Caulker | Level layout checks | `nebula.md` |
| Rootcause | Procedural nature | `nebula.md` |
| Planner | Repeated multi-engine builds | `nebula.md` |

- Use Sculta first for the deliverables in its row. Edit a copy of a static GLB only when the required attributes survive export.
- For BoneDry, start from named Sculta parts or an existing compatible GLB.
