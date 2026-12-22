// Design note 146 §8 (B146.6): the art compiler. Reads the sprite sources under `web/art` (one
// character per pixel, colours from `palette.json`; the format is in `web/art/ART.md`) and writes
// one atlas image and its metadata under `web/public/art`. A source it cannot read fails with the
// file and the line. Run as `node scripts/art.ts` (`make web-art`); the build runs it first.
//
// `compileArt` and `encodePng` are pure; reading and writing files happen in `readSources` and
// `main` only.
import { mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { crc32, deflateSync } from "node:zlib";
import type { AtlasMeta, AtlasPlace, AtlasSprite, SpriteLayer } from "../src/map/atlas.ts";

const TILE = 16;
/** Clear pixels around every frame, so a neighbour never shows at a frame's edge. */
const GAP = 1;
const ATLAS_WIDTH = 1024;

export class ArtError extends Error {}

export interface Source {
  /** As the error names it: a path relative to the art directory. */
  readonly file: string;
  readonly text: string;
}

export interface ArtSources {
  readonly palette: Source;
  /** Recolours and variants applied from outside a source, so a copied file stays unchanged. */
  readonly recolour: Source | null;
  readonly sprites: readonly Source[];
}

export interface Atlas {
  readonly width: number;
  readonly height: number;
  /** Four bytes per pixel, rows from the top. */
  readonly rgba: Uint8Array;
  readonly meta: AtlasMeta;
}

type Rgba = readonly [number, number, number, number];
type Palette = ReadonlyMap<string, Rgba>;
type Swaps = Readonly<Record<string, string>>;

interface Frame {
  readonly name: string;
  readonly line: number;
  readonly rows: readonly string[];
}

interface Sprite {
  readonly name: string;
  readonly file: string;
  readonly line: number;
  readonly width: number;
  readonly height: number;
  readonly layer: SpriteLayer;
  readonly footprint: readonly [number, number];
  readonly origin: readonly [number, number];
  readonly zbias: number;
  readonly fps: number;
  readonly variants: ReadonlyMap<string, Swaps>;
  readonly frames: readonly Frame[];
}

const LAYERS: readonly SpriteLayer[] = ["floor", "wall", "object", "overlay", "character"];
const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const HEX = /^#([0-9a-f]{6})([0-9a-f]{2})?$/i;
/** Lines of the format the map does not read: how Oddboro's office uses a prop. */
const UNREAD = new Set(["walkable", "tag", "spot", "light"]);
const DIRECTIVES = new Set([
  "sprite",
  "size",
  "layer",
  "footprint",
  "origin",
  "zbias",
  "fps",
  "variant",
  "frame",
  ...UNREAD,
]);

function quoted(key: string): string {
  return JSON.stringify(key);
}

// --- The palette -----------------------------------------------------------------------------

function parsePalette(source: Source): Palette {
  const fail = (message: string): never => {
    throw new ArtError(`${source.file}: ${message}`);
  };
  let colors: unknown;
  try {
    colors = (JSON.parse(source.text) as { colors?: unknown }).colors;
  } catch (error) {
    fail(`not JSON (${(error as Error).message})`);
  }
  if (typeof colors !== "object" || colors === null) fail('needs "colors": { "<key>": { "hex" } }');
  const palette = new Map<string, Rgba>();
  for (const [key, value] of Object.entries(colors as Record<string, unknown>)) {
    if ([...key].length !== 1 || key === "." || key === "#" || /\s/.test(key)) {
      fail(`key ${quoted(key)} must be one character, and not ".", "#" or a space`);
    }
    const hex = (value as { hex?: unknown } | null)?.hex;
    const match = typeof hex === "string" ? HEX.exec(hex) : null;
    if (!match?.[1]) {
      fail(`key ${quoted(key)}: colour ${JSON.stringify(hex)} must be #rrggbb or #rrggbbaa`);
      continue;
    }
    const rgb = Number.parseInt(match[1], 16);
    const alpha = match[2] ? Number.parseInt(match[2], 16) : 255;
    palette.set(key, [(rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255, alpha]);
  }
  return palette;
}

// --- One sprite source -----------------------------------------------------------------------

function parseSprite(source: Source, palette: Palette): Sprite {
  const fail = (line: number, message: string): never => {
    throw new ArtError(`${source.file}:${line}: ${message}`);
  };
  const lines = source.text.split(/\r?\n/);
  let name: string | null = null;
  let nameLine = 1;
  let size: readonly [number, number] | null = null;
  let layer: SpriteLayer = "object";
  let footprint: readonly [number, number] | null = null;
  let origin: readonly [number, number] | null = null;
  let zbias = 0;
  let fps = 0;
  const variants = new Map<string, Swaps>();
  const frames: Frame[] = [];
  let open: { name: string; line: number; rows: string[] } | null = null;

  const close = (line: number): void => {
    if (open && size && open.rows.length < size[1]) {
      fail(
        line,
        `frame ${quoted(open.name)} stops after ${open.rows.length} of ${size[1]} rows (it starts on line ${open.line})`,
      );
    }
    if (open) frames.push({ name: open.name, line: open.line, rows: open.rows });
    open = null;
  };

  for (const [index, raw] of lines.entries()) {
    const line = index + 1;
    const text = raw.trimEnd();
    if (text.trim() === "" || text.trimStart().startsWith("#")) continue;
    const words = text.split("#")[0]?.trim().split(/\s+/) ?? [];
    const word = words[0] ?? "";
    const isDirective = DIRECTIVES.has(word) && words.length > 1;

    const frame: { name: string; line: number; rows: string[] } | null = open;
    if (frame && size && frame.rows.length < size[1] && !isDirective) {
      const row = text.trim();
      const width = [...row].length;
      if (width !== size[0]) {
        fail(line, `this row is ${width} pixels wide; sprite ${quoted(name ?? "")} is ${size[0]}`);
      }
      for (const key of row) {
        if (key !== "." && !palette.has(key)) {
          fail(line, `${quoted(key)} is not a key of the palette`);
        }
      }
      frame.rows.push(row);
      continue;
    }

    const number = (value: string | undefined, what: string): number => {
      const parsed = Number(value);
      if (value === undefined || !Number.isInteger(parsed)) {
        fail(line, `${word}: ${what} must be a whole number`);
      }
      return parsed;
    };
    if (word !== "sprite" && name === null) {
      fail(line, `the file must name its sprite first ("sprite <name>"), before ${quoted(word)}`);
    }
    switch (word) {
      case "sprite": {
        if (name !== null) fail(line, "one sprite per file");
        const given = words[1] ?? "";
        if (!NAME.test(given)) fail(line, "a sprite's name is lowercase words joined by hyphens");
        name = given;
        nameLine = line;
        break;
      }
      case "size": {
        const width = number(words[1], "the width");
        const height = number(words[2], "the height");
        if (width < 1 || height < 1) fail(line, "size: a sprite is at least one pixel each way");
        if (frames.length > 0 || open) fail(line, "size comes before the first frame");
        size = [width, height];
        break;
      }
      case "layer": {
        const given = words[1] as SpriteLayer;
        if (!LAYERS.includes(given)) fail(line, `layer must be one of ${LAYERS.join(", ")}`);
        layer = given;
        break;
      }
      case "footprint":
        footprint = [
          number(words[1], "the width in tiles"),
          number(words[2], "the depth in tiles"),
        ];
        break;
      case "origin":
        origin = [number(words[1], "x"), number(words[2], "y")];
        break;
      case "zbias":
        zbias = number(words[1], "the nudge");
        break;
      case "fps":
        fps = number(words[1], "the rate");
        break;
      case "variant": {
        const variant = words[1] ?? "";
        if (!NAME.test(variant))
          fail(line, "a variant's name is lowercase words joined by hyphens");
        if (variants.has(variant)) fail(line, `variant ${quoted(variant)} is declared twice`);
        const swaps: Record<string, string> = {};
        for (const pair of words.slice(2)) {
          const [from, to, ...rest] = [...pair].filter((_, i) => i !== 1);
          if ([...pair][1] !== "=" || from === undefined || to === undefined || rest.length > 0) {
            fail(line, `variant: ${quoted(pair)} must read <key>=<key>`);
            continue;
          }
          if (!palette.has(to)) fail(line, `${quoted(to)} is not a key of the palette`);
          swaps[from] = to;
        }
        variants.set(variant, swaps);
        break;
      }
      case "frame": {
        close(line);
        if (!size) fail(line, "size comes before the first frame");
        const given = words[1] ?? "";
        if (frames.some((f) => f.name === given)) {
          fail(line, `frame ${quoted(given)} is declared twice`);
        }
        open = { name: given, line, rows: [] };
        break;
      }
      default:
        if (!UNREAD.has(word)) fail(line, `${quoted(word)} is not a line of the format`);
    }
  }
  const last: { name: string; line: number; rows: string[] } | null = open;
  close(last ? last.line : lines.length);
  if (name === null) return fail(1, 'the file names no sprite ("sprite <name>")');
  if (size === null) return fail(nameLine, `sprite ${quoted(name)} has no size`);
  if (frames.length === 0) return fail(nameLine, `sprite ${quoted(name)} has no frame`);
  const [width, height]: readonly [number, number] = size;
  const foot = footprint ?? ([Math.max(1, Math.ceil(width / TILE)), 1] as const);
  return {
    name,
    file: source.file,
    line: nameLine,
    width,
    height,
    layer,
    footprint: foot,
    origin: origin ?? [0, height - TILE * foot[1]],
    zbias,
    fps,
    variants,
    frames,
  };
}

// --- Recolours from outside the sources --------------------------------------------------------

interface Recolours {
  readonly recolour: ReadonlyMap<string, Swaps>;
  readonly variants: ReadonlyMap<string, ReadonlyMap<string, Swaps>>;
}

function parseRecolours(
  source: Source | null,
  palette: Palette,
  sprites: ReadonlyMap<string, Sprite>,
): Recolours {
  if (source === null) return { recolour: new Map(), variants: new Map() };
  const fail = (message: string): never => {
    throw new ArtError(`${source.file}: ${message}`);
  };
  let parsed: {
    recolour?: Record<string, Swaps>;
    variants?: Record<string, Record<string, Swaps>>;
  };
  try {
    parsed = JSON.parse(source.text) as typeof parsed;
  } catch (error) {
    return fail(`not JSON (${(error as Error).message})`);
  }
  const swapsOf = (where: string, swaps: Swaps): Swaps => {
    for (const [from, to] of Object.entries(swaps)) {
      if ([...from].length !== 1) fail(`${where}: ${quoted(from)} must be one palette key`);
      if (!palette.has(to)) fail(`${where}: ${quoted(to)} is not a key of the palette`);
    }
    return swaps;
  };
  const known = (name: string): void => {
    if (!sprites.has(name)) fail(`sprite ${quoted(name)} is declared by no source`);
  };
  const recolour = new Map<string, Swaps>();
  for (const [name, swaps] of Object.entries(parsed.recolour ?? {})) {
    known(name);
    recolour.set(name, swapsOf(`recolour of ${quoted(name)}`, swaps));
  }
  const variants = new Map<string, ReadonlyMap<string, Swaps>>();
  for (const [name, byVariant] of Object.entries(parsed.variants ?? {})) {
    known(name);
    const own = sprites.get(name)?.variants;
    const added = new Map<string, Swaps>();
    for (const [variant, swaps] of Object.entries(byVariant)) {
      if (!NAME.test(variant))
        fail(`variant ${quoted(variant)} of ${quoted(name)}: lowercase words`);
      if (own?.has(variant)) {
        fail(`variant ${quoted(variant)} of ${quoted(name)} is already declared by its source`);
      }
      added.set(variant, swapsOf(`variant ${quoted(variant)} of ${quoted(name)}`, swaps));
    }
    variants.set(name, added);
  }
  return { recolour, variants };
}

// --- The atlas ---------------------------------------------------------------------------------

/** A key after a variant's swaps, then the sprite's recolour: the variant picks among the
 * source's colours, the recolour says how this floor shows them. */
function shown(key: string, variant: Swaps, recolour: Swaps): string {
  const swapped = variant[key] ?? key;
  return recolour[swapped] ?? swapped;
}

export function compileArt(sources: ArtSources): Atlas {
  const palette = parsePalette(sources.palette);
  const sprites = new Map<string, Sprite>();
  for (const source of [...sources.sprites].sort((a, b) => (a.file < b.file ? -1 : 1))) {
    const sprite = parseSprite(source, palette);
    const first = sprites.get(sprite.name);
    if (first) {
      throw new ArtError(
        `${source.file}:${sprite.line}: sprite ${quoted(sprite.name)} is already declared by ${first.file}`,
      );
    }
    sprites.set(sprite.name, sprite);
  }
  const recolours = parseRecolours(sources.recolour, palette, sprites);

  // Every frame of every sprite and variant, in name order, onto shelves: tallest sprites first
  // so a shelf wastes little.
  interface Cell {
    readonly sprite: Sprite;
    readonly frame: Frame;
    readonly variant: string | null;
    readonly swaps: Swaps;
  }
  const names = [...sprites.keys()].sort();
  const variantsOf = (sprite: Sprite): ReadonlyMap<string, Swaps> =>
    new Map(
      [...sprite.variants, ...(recolours.variants.get(sprite.name) ?? [])].sort(([a], [b]) =>
        a < b ? -1 : 1,
      ),
    );
  const cells: Cell[] = names.flatMap((name) => {
    const sprite = sprites.get(name) as Sprite;
    const looks: (readonly [string | null, Swaps])[] = [[null, {}], ...variantsOf(sprite)];
    return looks.flatMap(([variant, swaps]) =>
      sprite.frames.map((frame) => ({ sprite, frame, variant, swaps })),
    );
  });
  const order = cells
    .map((cell, index) => ({ cell, index }))
    .sort((a, b) => b.cell.sprite.height - a.cell.sprite.height || a.index - b.index);

  const places = new Map<Cell, AtlasPlace>();
  let x = GAP;
  let y = GAP;
  let shelf = 0;
  for (const { cell } of order) {
    const { width, height } = cell.sprite;
    if (width + 2 * GAP > ATLAS_WIDTH) {
      throw new ArtError(
        `${cell.sprite.file}:${cell.sprite.line}: ${width} pixels is wider than the atlas`,
      );
    }
    if (x + width + GAP > ATLAS_WIDTH) {
      x = GAP;
      y += shelf + GAP;
      shelf = 0;
    }
    places.set(cell, { x, y });
    x += width + GAP;
    shelf = Math.max(shelf, height);
  }
  const height = y + shelf + GAP;
  const rgba = new Uint8Array(ATLAS_WIDTH * height * 4);
  for (const [cell, place] of places) {
    const recolour = recolours.recolour.get(cell.sprite.name) ?? {};
    for (const [dy, row] of cell.frame.rows.entries()) {
      for (const [dx, key] of [...row].entries()) {
        if (key === ".") continue;
        const colour = palette.get(shown(key, cell.swaps, recolour));
        if (!colour) continue; // every key was checked when its source was read
        rgba.set(colour, ((place.y + dy) * ATLAS_WIDTH + place.x + dx) * 4);
      }
    }
  }

  const meta: Record<string, AtlasSprite> = {};
  for (const name of names) {
    const sprite = sprites.get(name) as Sprite;
    const frames: Record<string, AtlasPlace> = {};
    for (const [cell, place] of places) {
      if (cell.sprite !== sprite) continue;
      frames[cell.variant === null ? cell.frame.name : `${cell.frame.name}@${cell.variant}`] =
        place;
    }
    meta[name] = {
      layer: sprite.layer,
      width: sprite.width,
      height: sprite.height,
      footprint: sprite.footprint,
      origin: sprite.origin,
      zbias: sprite.zbias,
      fps: sprite.fps,
      variants: [...variantsOf(sprite).keys()],
      frames: Object.fromEntries(Object.entries(frames).sort(([a], [b]) => (a < b ? -1 : 1))),
    };
  }
  return {
    width: ATLAS_WIDTH,
    height,
    rgba,
    meta: { tile: TILE, width: ATLAS_WIDTH, height, sprites: meta },
  };
}

// --- PNG ---------------------------------------------------------------------------------------

function chunk(type: string, data: Uint8Array): Buffer {
  const body = Buffer.concat([Buffer.from(type, "latin1"), data]);
  const out = Buffer.alloc(body.length + 8);
  out.writeUInt32BE(data.length, 0);
  body.copy(out, 4);
  out.writeUInt32BE(crc32(body), body.length + 4);
  return out;
}

/** An 8-bit RGBA PNG with one image chunk: the same bytes for the same pixels. */
export function encodePng(width: number, height: number, rgba: Uint8Array): Buffer {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6, 0, 0, 0], 8);
  const stride = width * 4 + 1;
  const raw = Buffer.alloc(stride * height);
  for (let row = 0; row < height; row++) {
    raw.set(rgba.subarray(row * width * 4, (row + 1) * width * 4), row * stride + 1);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", new Uint8Array(0)),
  ]);
}

// --- The shell ---------------------------------------------------------------------------------

function pxFiles(dir: string): string[] {
  return readdirSync(dir)
    .sort()
    .flatMap((name) => {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) return pxFiles(path);
      return name.endsWith(".px") ? [path] : [];
    });
}

/** The sources under an art directory: `palette.json`, `recolour.json` and every `.px` file. */
export function readSources(artDir: string): ArtSources {
  const read = (path: string): Source => ({
    file: relative(artDir, path).split(sep).join("/"),
    text: readFileSync(path, "utf8"),
  });
  return {
    palette: read(join(artDir, "palette.json")),
    recolour: read(join(artDir, "recolour.json")),
    sprites: pxFiles(artDir).map(read),
  };
}

function main(): void {
  const web = join(dirname(fileURLToPath(import.meta.url)), "..");
  const out = join(web, "public", "art");
  try {
    const atlas = compileArt(readSources(join(web, "art")));
    mkdirSync(out, { recursive: true });
    writeFileSync(join(out, "atlas.png"), encodePng(atlas.width, atlas.height, atlas.rgba));
    writeFileSync(join(out, "atlas.json"), `${JSON.stringify(atlas.meta)}\n`);
    const count = Object.keys(atlas.meta.sprites).length;
    console.log(`art: ${count} sprites, ${atlas.width} by ${atlas.height} pixels, in public/art`);
  } catch (error) {
    if (!(error instanceof ArtError)) throw error;
    console.error(`art: ${error.message}`);
    process.exitCode = 1;
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) main();
