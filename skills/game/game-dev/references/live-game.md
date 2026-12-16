# Live game development

Apply these defaults from the first playable build. For existing games, keep the project's engine, asset pipeline and authority model. Apply the relevant checks to the work in scope. Leave unrelated systems alone.

## Start with one playable room

- Create or update a one-screen root `AGENTS.md`. Preserve existing instructions. Map source, scenes, generated assets, behaviors, HUD and tests. Document engine APIs, units, axes, handedness, pivots and local versus world space. Include working commands to run, reload, inspect, test and build for release.
- Build one room or encounter with input, feedback and a restart. Play it. Change one thing per pass, replay the same checkpoint and compare the result before expanding. Record what changed and what the player can observe.
- **Before a major refactor, present a step-by-step plan and wait for explicit approval.** This includes replacing the game loop, scene format, physics integration or replication model. Show affected systems, migration, rollback and tests. Continue independent work. Routine tuning and small fixes do not need this gate.

## Keep the session alive

1. Watch script and scene sources in development. Use engine hot reload or a project-approved plugin. Keep authored layouts and properties in diffable text such as JSON, YAML or engine-native text scenes with stable IDs. For binary levels, use supported editor APIs and a diffable placement manifest where useful. Keep one source of truth.
2. Isolate each behavior in a small module such as `update(ctx, dt)`. Keep UI separate. Own durable state outside replaceable code. Validate changes before applying a scene diff or swapping the affected module. Unsubscribe old listeners and dispose replaced resources. Keep the last working version and surface errors on failure.
3. Retain player position, camera, room, progress and active input bindings across edits. Where a restart is unavoidable, restore a versioned development checkpoint and disclose the limitation. Test two consecutive edits at the same spot and a malformed edit. Check for duplicate ticks, sounds and handlers.

## Inspect and edit the running scene

- Provide a development-only local CLI or loopback HTTP/WebSocket inspector. Query by tag or ID and return room, transforms, loaded world bounds, recent runtime errors and frame times. Prefer read-only queries. Restrict network access to authenticated local tools and validate origins. Exclude the inspector, editor bindings and write paths from release builds.
- For spatial games, bind a configurable toggle such as Tab+G to an editor overlay. Suspend gameplay input, unlock free flight or 2D pan, and support picking, dragging, rotation, resizing and undo. Restore the camera and controls on exit. Keep editing isolated from live multiplayer sessions.
- On explicit save, map stable IDs back to authored objects, convert to parent-local space and validate the diff. Refuse stale writes. Save atomically through the project editor or a scoped local writer. Reload from disk and compare transforms.
- Before placing a loaded GLB, apply scale, rotation and parent transforms. For a flat Y-up stack, shift world Y by `support.maxY - prop.minY` using measured world bounds. Check the footprint and nearby colliders. Use a surface hit and contact normal on slopes or irregular geometry. Verify contact after reload.

## Protect responsiveness

- Generate distance LODs for complex meshes during import. Check silhouettes and transitions. Cache immutable static collision shapes by asset revision, scale and cooking settings. Invalidate on edits and release unused entries. Profile cold and repeated room entry.
- Set a frame-time budget per device class. Measure sustained frame times and spikes. On sustained overload reduce particle cadence, then shadow distance, bloom, then render resolution. Maintain a tested resolution floor for thin lines and legible text. Keep HUD resolution stable. Recover in reverse with headroom and cooldown to prevent oscillation. Profile CPU stalls separately. Measure GPU and CPU cost with the game performance audit in `game-perf-audit.md`.
- Sample local input immediately and predict movement where appropriate. Attach spatial emitters to moving entities and update the listener with the camera. Verify footsteps and loops track motion and stop on despawn.
- Adapt prompts to active input on hybrid devices. Offer thumb-sized touch targets and virtual sticks where needed, respecting safe areas. Separate pointer IDs, cancel taps after scrolling or dragging and clear stuck input on cancellation or focus loss. Test simultaneous move and action, scroll without activation and switching back to controller.

## Design for multiple players from the first room

- Give each gameplay entity a stable room-scoped ID and patchable state. Route changes through a validated operation such as `patchObjectState(room, id, revision, delta)`. Keep presentation local. An offline game can use an in-process authority with the same contract.
- For online play, isolate room instances even when they share a level. The server checks membership, ownership, allowed changes and revisions. Predict local movement, reconcile authoritative snapshots and resync stale clients. Keep rewards, scores and shared outcomes authoritative.
- Simulate full physics near the union of active players. Sleep inactive zones after a grace period and wake ahead of entry. Preserve timers and gameplay-critical interactions across boundaries. Verify a distant second player keeps their zone awake.
- Test two clients in one room, another instance of the same map, late join, reconnect, stale patches and sleep/wake. Confirm shared changes converge and no state crosses instances.

## Evidence before handoff

Report the playable checkpoint, reload result, inspection or placement evidence, target and measured frame times, input devices and room tests exercised. Confirm a release build exposes no editor controls or debug endpoint. Mark unavailable hardware, unsupported reload paths and unrun checks explicitly.
