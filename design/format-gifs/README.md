# Format illustrations (topic step)

`frontend/public/start/anim/{dynaic_shooting,talking_head,no_face}.gif` replace the topic-step
illustration once a video format is picked (live, talking head, voiceover). They are the original
format scenes redrawn in the style of the ten main illustrations (`ill*.gif`):

- 788×342, the same 4 colours as the main set (white, black, grey anti-aliasing, red `#F90606`)
- the same girl (black bun, black top), thin ink, lots of white
- a 6 s loop: each scene holds, then dissolves into the next in 0.35 s (5 blend frames; the
  blends use exact mixes of the 4 colours, no dithering)

Key frames in `keys/`:

- `dynaic_shooting`: 4 scenes (gimbal in the mountains, snowboard with an action camera, city
  selfie, tripod at a viewpoint)
- `talking_head`: one desk, 4 poses (talking, eyes closed, hand gesture, smiling)
- `no_face`: one desk, 5 states of the player (timer 00:02 → 00:10, waveform, progress)

## Rebuild

After changing a key frame or the timing (needs `gifsicle` and `uv`):

    design/format-gifs/build.sh

`assemble.py` checks that every optimized GIF decodes to exactly its frames, delays and loop.

## Where the key frames come from

The scenes were redrawn with an image model from the previous GIFs' frames, with `ill2_2` / `ill4_2`
frames as style references. `make_keys.py` turned those full-size redraws (not kept here, ~1 MB each)
into `keys/`:

- it fits each redraw to the 788×342 frame and maps it to the 4 colours;
- for `talking_head` it aligns each pose to the first one and takes only the girl, so the desk
  never changes;
- for `no_face` it draws the waveform, timer and progress bar.

To change a scene, edit or replace its key frame (any 788×342 PNG in those 4 colours) and rebuild.
