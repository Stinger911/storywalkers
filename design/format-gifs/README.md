# Format illustrations (topic step)

`frontend/public/start/anim/{talking_head,no_face,dynaic_shooting}.gif` replace the topic-step
illustration once a video format is picked (live, talking head, voiceover). They are built from
`ill2_2.gif` so they match the ten main illustrations exactly:

- same scene, frames, motion and timing as `ill2_2.gif` (788×342, 181 frames, 30/40 ms delays, loops)
- same 256-colour palette as `ill2_2.gif`; only the six floating cards change
- each card's old icon is replaced by a format icon that follows the card's own per-frame movement
  (tracked with OpenCV ECC); the girl's hair stays in front of the cards

Icons come from the sheets here (`icons_<name>.webp`, lossless, 3×2 grid, generated in the scene's ink style;
order: top row left→right, then bottom row → cards landscape, gamepad, dumbbell, camera, chart, cat).

Rebuild after changing a sheet or `ill2_2.gif`:

    design/format-gifs/build.sh

It checks that every output has `ill2_2`'s frame count, delays and palette and that nothing below
the cards (the desk) changed, and exits non-zero otherwise.
