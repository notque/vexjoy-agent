# Game UI polish

`skills/shared-patterns/console-game-ui.md` binds and holds the hard rules. This file adds restraint and hierarchy. Use it when a game screen feels like a website or the request asks for AAA or Steam polish.

## First diagnostic question

Would a shipped game like Slay the Spire build this exact surface? If not, do not tune the palette. Find the web idiom and remove it first:

- Nested rounded containers, or a box around every item
- Gradient panels, glow, shine, or blur used to imply polish
- Badges and pills that narrate state
- Instructions for obvious actions ("Click to...", "Choose X to...", "Step 1")
- Form labels, helper text, and a subtitle under every item
- Several accent hues standing in for hierarchy

## What replaces it

- One shell or board per screen, grouped by space, rows, and dividers.
- Game objects (cards, relics, map nodes, characters) carry the visual weight. Containers stay quiet.
- Show selection by position, lift, a left accent strip, a slot fill, or a value change.
- Text is signage: one screen title of 1-3 words, object names, numbers, and mechanical labels. If the screen works without a sentence, cut it.
- Choose the material first (parchment, steel, canvas, CRT glass), then the color. A gradient needs a job: light the scene, separate foreground, or show a material.

## Corrective workflow

When the feedback is "not AAA", "not polished", or "not game-like", work in this order:

1. Take a screenshot and name the structural failures.
2. Remove nested boxes and decorative gradients.
3. Name the screen metaphor in one sentence: board, hand, poster, locker, map, shop shelf.
4. Rebuild the hierarchy with layout and state.
5. Cut the text to object names, mechanical labels, and one title.
6. Reuse game assets as objects, not as stickers inside web cards.
7. Take a new screenshot and ask the diagnostic question again.

Fix structure before color. Once the structure reads as a game, you can iterate on the palette by itself. Shinier surfaces are the usual wrong answer to "make it AAA".
