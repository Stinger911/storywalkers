# Format illustrations (topic step)

`frontend/public/start/anim/{talking_head,no_face,dynaic_shooting}.gif` replace the topic-step
illustration once a video format is picked (live, talking head, voiceover). They are built from
`ill2_2.gif` so they match the ten main illustrations exactly:

- same scene, frames, motion and timing as `ill2_2.gif` (788×342, 181 frames, 30/40 ms delays, loops)
- same colours as `ill2_2.gif` (it only uses 4: white, black, grey, red); only the six floating
  cards change
- each card's old icon is replaced by a format icon that follows the card's own per-frame movement
  (tracked with OpenCV ECC); the girl's hair stays in front of the cards

Icons come from the sheets here (`icons_<name>.webp`, lossless, 3×2 grid, generated in the scene's ink style;
order: top row left→right, then bottom row → cards landscape, gamepad, dumbbell, camera, chart, cat).

## Size

Two lossless steps keep the files small:

- icons move rigidly, snapped to whole pixels and 1° steps (`snap()`), so they don't re-sample and
  flicker every frame;
- `gifsicle -O3` stores only each frame's changed pixels and a 4-colour table instead of 256.

Lossy GIF compression (`gifsicle --lossy`) does nothing on a 4-colour image, and animated WebP came
out larger. What's left is the scene's own motion; halving the frame rate would cut about a third
more, but the format GIF replaces `ill2_2` in the same box, so it would visibly play choppier.

## Rebuild

After changing a sheet or `ill2_2.gif` (needs `gifsicle` and `uv`):

    design/format-gifs/build.sh

It checks that every output has `ill2_2`'s frame count, delays, loop and colours, decodes to exactly
its unoptimized render, and that nothing below the cards (the desk) changed; it exits non-zero
otherwise.
