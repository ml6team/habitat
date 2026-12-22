# The map's art

Every picture on the map is a `.px` text file in this directory: one character is one pixel, and every colour comes from `palette.json`. `make web-art` compiles them into one atlas image and its metadata under `web/public/art/`. The atlas is built, never committed: the sources are the art. Design note 146 §8 decides this; this page is how to work with it.

## What is here

| Path | Holds | Whose |
|---|---|---|
| `palette.json` | every colour, by its one-character key | Habitat's, derived from Oddboro's palette |
| `recolour.json` | how this floor shows a copied sprite, and variants added from outside a source | Habitat's |
| `habitat/` | the case file, the in-tray, the lab, one prop per business function | Habitat's, MIT with the code |
| `oddboro/` | floors, the wall, desks, chairs, plants, lounge furniture, two staff bodies | copied from [Oddboro](https://github.com/New-Altitude/Oddboro), Copyright 2026 New Altitude, Inc., Apache License 2.0 |

Files under `oddboro/` are byte for byte their source at the commit in `oddboro/SOURCE.json`, which lists each with its SHA-256; a test fails when one changes. Do not edit them. To change how one looks here, add a recolour. To change its drawing, copy it into `habitat/` under a new sprite name, say in its first comment line where it came from and that it was changed, and draw there.

## Commands

```sh
make web-art      # compile; errors name the file and the line
make web-check    # the compiler's tests run with the rest
```

## The grid and the camera

- One tile is 16 by 16 pixels. Everything aligns to it.
- The camera looks down at about three quarters: you see the tops of things and their south-facing fronts. The back wall shows a face two tiles high.
- Light comes from the upper left. Shade the right and bottom edges.
- Outline in ink (`k`), one pixel, closed.

## A file

```
# Comments start with #. Say what the thing is.
sprite fn-sales           # unique, lowercase words joined by hyphens; one sprite per file
size 16 32                # width and height in pixels; before the first frame
layer object              # floor | wall | object | overlay | character (default object)
footprint 1 1             # tiles it stands on (default: as wide as the picture, one deep)
origin 0 16               # the pixel that sits on the footprint's top-left corner
                          # (default: the footprint at the foot of the picture)
zbias 0                   # a nudge to paint order inside a row; higher paints later
fps 4                     # frames per second when its frames animate
variant rust 6=R T=r      # a recoloured copy: every 6 drawn as R, every T as r

frame default             # one or more frames, each exactly <height> rows of <width> characters
................
```

- `.` is transparent. Every other character must be a key of the palette.
- Things paint back to front by the bottom edge of their footprint, so a figure south of a desk draws over it.
- The compiler also accepts `walkable`, `tag`, `spot` and `light` lines, which Oddboro's office reads and the map does not.
- The build fails, naming the file and the line, on a row of the wrong width, a character the palette lacks, a sprite with no frame, a frame that stops early or is declared twice, a line that is not of the format, and a sprite declared by two files (B146.6).

## The palette's roles

Colour has jobs on the map (note 146 §7). Draw with the keys of the job.

| Job | Keys | Use |
|---|---|---|
| Outline | `k`, soft `K` | every outline; `K` for inner lines |
| Paper | `=` | sheets, screens' paper, a white desk top |
| Walls | `P p q Q` | the white wall, light to deep; also the white desk's shades |
| Metal | `m M 5` | trim, legs, racks, cabinets |
| Agents and the process | `t T 6 7` | an agent's top and chair, the process line |
| A person, and what waits for one | `y Y 9` | a case file, a person's route |
| A change | `r R 8` | a new step, a step on trial |
| Screens and lights | `g G`, `l L` | lit pixels only |
| Plants and soft furniture | `s S 0` | plants, the lounge |

Green and coral for outcomes are drawn by the page, not in sprites. Every sprite draws from the one palette. Do not add a colour for one sprite: reuse a key, or add a key every sprite may use, with its job in this table.

## Recolours and variants

`recolour.json` has two parts:

```json
{
  "recolour": { "desk": { "o": "=", "O": "p" } },
  "variants": { "staff": { "agent": { "z": "T", "Z": "6" } } }
}
```

- `recolour` changes how a sprite is shown on this floor, in every frame and variant. The white walls' metal trim and the white desks are recolours of Oddboro's sprites.
- `variants` adds named looks to a sprite without touching its source. A variant picks among the source's colours first; the sprite's recolour applies after it.

## Adding a function's prop

1. Copy a prop in `habitat/` to `fn-<function>.px`, the function's id with hyphens (`fn-customer-service`).
2. Keep `size 16 32`, `footprint 1 1`, `origin 0 16`: every prop has the same size and stands on the same tile of its zone (B146.22).
3. Draw one object that stands for the function, readable at four screen pixels per pixel from the back of a room. No letters.
4. Add the function to `BUSINESS_FUNCTIONS` in `web/src/floor/contract.ts`; the set is decided in a design note, not here.

## Checking a sprite

Look at a new sprite on a rendered floor, beside its neighbours, at the close-up's scale and the whole floor's. A sprite that reads well alone on a checkerboard can vanish on carpet. `mockups/146-map/` in the design docs holds the frames the look was approved from.
