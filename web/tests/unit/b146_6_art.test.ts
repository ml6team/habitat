// Design note 146 §8 (B146.6): the art is authored in files and compiled into one atlas; a source
// the compiler cannot read fails the build and names the file and the line. Binds
// web/features/146-art.feature.
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { inflateSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import {
  ArtError,
  type ArtSources,
  compileArt,
  encodePng,
  readSources,
  type Source,
} from "../../scripts/art.ts";
import { BUSINESS_FUNCTIONS } from "../../src/floor/contract";
import { type AtlasMeta, frameKey, propOfFunction } from "../../src/map/atlas";

const WEB = join(__dirname, "..", "..");
const REPO = join(WEB, "..");
const ART = join(WEB, "art");

const PALETTE: Source = {
  file: "palette.json",
  text: JSON.stringify({
    name: "test",
    colors: {
      k: { hex: "#000000", name: "ink" },
      r: { hex: "#ff0000", name: "red" },
      g: { hex: "#00ff00", name: "green" },
      s: { hex: "#00000080", name: "shadow" },
    },
  }),
};

function sprite(file: string, lines: readonly string[]): Source {
  return { file, text: `${lines.join("\n")}\n` };
}

const DOT = sprite("dot.px", [
  "# a comment",
  "sprite dot",
  "size 4 2",
  "layer object",
  "variant green r=g",
  "",
  "frame default",
  "kr.k",
  "ksrk",
  "frame other",
  "....",
  "rrrr",
]);

function sources(
  sprites: readonly Source[],
  recolour: Record<string, unknown> | null = null,
): ArtSources {
  return {
    palette: PALETTE,
    recolour: recolour ? { file: "recolour.json", text: JSON.stringify(recolour) } : null,
    sprites,
  };
}

function failure(run: () => unknown): string {
  try {
    run();
  } catch (error) {
    expect(error).toBeInstanceOf(ArtError);
    return (error as Error).message;
  }
  throw new Error("the art compiled");
}

function pixel(
  atlas: { readonly width: number; readonly rgba: Uint8Array },
  x: number,
  y: number,
): number[] {
  const at = (y * atlas.width + x) * 4;
  return [...atlas.rgba.slice(at, at + 4)];
}

describe("B146.6 a source the compiler cannot read fails the build, by file and line", () => {
  it("fails on a row of the wrong width", () => {
    const bad = sprite("bad.px", ["sprite bad", "size 4 2", "frame default", "krrk", "krk"]);
    const message = failure(() => compileArt(sources([bad])));
    expect(message).toMatch(/^bad\.px:5: /);
    expect(message).toContain("3");
    expect(message).toContain("4");
  });

  it("fails on a character the palette does not define", () => {
    const bad = sprite("bad.px", ["sprite bad", "size 4 2", "frame default", "krrk", "kr?k"]);
    const message = failure(() => compileArt(sources([bad])));
    expect(message).toMatch(/^bad\.px:5: /);
    expect(message).toContain('"?"');
  });

  it("fails on a sprite with no frame", () => {
    const bad = sprite("bad.px", ["# nothing drawn", "sprite bad", "size 4 2"]);
    expect(failure(() => compileArt(sources([bad])))).toMatch(/^bad\.px:2: .*frame/);
  });

  it("fails on a frame that ends before its last row, at the end of the file", () => {
    const bad = sprite("bad.px", ["sprite bad", "size 4 2", "frame default", "krrk"]);
    const message = failure(() => compileArt(sources([bad])));
    expect(message).toMatch(/^bad\.px:3: /);
    expect(message).toContain("default");
  });

  it("fails on a frame that ends before its last row, at the next frame", () => {
    const bad = sprite("bad.px", [
      "sprite bad",
      "size 4 2",
      "frame default",
      "krrk",
      "frame other",
      "krrk",
      "krrk",
    ]);
    expect(failure(() => compileArt(sources([bad])))).toMatch(/^bad\.px:5: .*default/);
  });

  it("fails on a frame declared twice", () => {
    const bad = sprite("bad.px", [
      "sprite bad",
      "size 4 1",
      "frame default",
      "krrk",
      "frame default",
      "krrk",
    ]);
    expect(failure(() => compileArt(sources([bad])))).toMatch(/^bad\.px:5: .*default/);
  });

  it("fails on a line it does not know, and on a file with no sprite", () => {
    const unknown = sprite("bad.px", ["sprite bad", "size 4 1", "colour red"]);
    expect(failure(() => compileArt(sources([unknown])))).toMatch(/^bad\.px:3: .*colour/);
    const nameless = sprite("bad.px", ["size 4 1", "frame default", "krrk"]);
    expect(failure(() => compileArt(sources([nameless])))).toMatch(/^bad\.px:1: /);
  });

  it("fails on a variant that swaps to a key the palette does not define", () => {
    const bad = sprite("bad.px", [
      "sprite bad",
      "size 4 1",
      "variant odd r=?",
      "frame default",
      "krrk",
    ]);
    const message = failure(() => compileArt(sources([bad])));
    expect(message).toMatch(/^bad\.px:3: /);
    expect(message).toContain('"?"');
  });

  it("fails on a recolour that names a sprite no source declares, or an unknown key", () => {
    const missing = failure(() => compileArt(sources([DOT], { recolour: { desk: { r: "g" } } })));
    expect(missing).toMatch(/^recolour\.json: /);
    expect(missing).toContain("desk");
    const key = failure(() => compileArt(sources([DOT], { recolour: { dot: { r: "?" } } })));
    expect(key).toMatch(/^recolour\.json: /);
    expect(key).toContain('"?"');
    const variant = failure(() =>
      compileArt(sources([DOT], { variants: { desk: { teal: { r: "g" } } } })),
    );
    expect(variant).toContain("desk");
  });

  it("fails on two sources that declare the same sprite, naming both", () => {
    const again = { file: "props/dot.px", text: DOT.text };
    const message = failure(() => compileArt(sources([DOT, again])));
    expect(message).toContain("dot.px");
    expect(message).toContain("props/dot.px");
  });

  it("fails on a palette whose key is not one character, or whose colour is not a hex", () => {
    const long = {
      file: "palette.json",
      text: JSON.stringify({ colors: { kk: { hex: "#000000" } } }),
    };
    expect(failure(() => compileArt({ palette: long, recolour: null, sprites: [DOT] }))).toMatch(
      /^palette\.json: .*kk/,
    );
    const hex = { file: "palette.json", text: JSON.stringify({ colors: { k: { hex: "black" } } }) };
    expect(failure(() => compileArt({ palette: hex, recolour: null, sprites: [DOT] }))).toMatch(
      /^palette\.json: .*black/,
    );
  });
});

describe("The sources compile into one atlas (note 146 §8)", () => {
  const atlas = compileArt(
    sources([DOT], {
      recolour: {},
      variants: { dot: { inked: { r: "k" } } },
    }),
  );
  const dot = atlas.meta.sprites.dot;

  it("gives every frame of every sprite and variant its own place, none overlapping", () => {
    expect(dot).toBeDefined();
    if (!dot) return;
    expect(dot.variants).toEqual(["green", "inked"]);
    const keys = Object.keys(dot.frames).sort();
    expect(keys).toEqual(
      ["default", "default@green", "default@inked", "other", "other@green", "other@inked"].sort(),
    );
    const places = Object.values(dot.frames);
    for (const [i, a] of places.entries()) {
      expect(a.x + dot.width).toBeLessThanOrEqual(atlas.width);
      expect(a.y + dot.height).toBeLessThanOrEqual(atlas.height);
      for (const b of places.slice(i + 1)) {
        const apart =
          a.x + dot.width <= b.x ||
          b.x + dot.width <= a.x ||
          a.y + dot.height <= b.y ||
          b.y + dot.height <= a.y;
        expect(apart).toBe(true);
      }
    }
  });

  it("paints each pixel in the palette's colour, a dot transparent, alpha kept", () => {
    const at = dot?.frames[frameKey("default")];
    expect(at).toBeDefined();
    if (!at) return;
    expect(pixel(atlas, at.x, at.y)).toEqual([0, 0, 0, 255]);
    expect(pixel(atlas, at.x + 1, at.y)).toEqual([255, 0, 0, 255]);
    expect(pixel(atlas, at.x + 2, at.y)).toEqual([0, 0, 0, 0]);
    expect(pixel(atlas, at.x + 1, at.y + 1)).toEqual([0, 0, 0, 128]);
  });

  it("paints a variant with its swaps, from the source and from the recolour file", () => {
    const green = dot?.frames[frameKey("default", "green")];
    const inked = dot?.frames[frameKey("default", "inked")];
    expect(green && inked).toBeTruthy();
    if (!green || !inked) return;
    expect(pixel(atlas, green.x + 1, green.y)).toEqual([0, 255, 0, 255]);
    expect(pixel(atlas, green.x, green.y)).toEqual([0, 0, 0, 255]);
    expect(pixel(atlas, inked.x + 1, inked.y)).toEqual([0, 0, 0, 255]);
  });

  it("recolours a sprite's every frame and variant through the recolour file", () => {
    const recoloured = compileArt(sources([DOT], { recolour: { dot: { k: "g" } } }));
    const at = recoloured.meta.sprites.dot?.frames[frameKey("default", "green")];
    expect(at).toBeDefined();
    if (!at) return;
    expect(pixel(recoloured, at.x, at.y)).toEqual([0, 255, 0, 255]);
    expect(pixel(recoloured, at.x + 1, at.y)).toEqual([0, 255, 0, 255]);
  });

  it("records what the scene needs of a sprite: layer, size, footprint, origin, paint order", () => {
    const desk = sprite("desk.px", [
      "sprite desk",
      "size 32 32",
      "layer object",
      "footprint 2 1",
      "origin 0 16",
      "zbias 1",
      "fps 4",
      "walkable",
      "tag desk work",
      "spot seat 1 1 up work sit",
      "light 23 5 28 #63dccf 0.5",
      "frame default",
      ...Array.from({ length: 32 }, () => "k".repeat(32)),
    ]);
    const tall = sprite("tall.px", [
      "sprite tall",
      "size 20 40",
      "frame default",
      ...Array.from({ length: 40 }, () => "r".repeat(20)),
    ]);
    const meta: AtlasMeta = compileArt(sources([desk, tall])).meta;
    expect(meta.tile).toBe(16);
    expect(meta.sprites.desk).toMatchObject({
      layer: "object",
      width: 32,
      height: 32,
      footprint: [2, 1],
      origin: [0, 16],
      zbias: 1,
      fps: 4,
    });
    // The defaults of the format: as wide as the picture and one tile deep, the footprint at
    // the picture's foot.
    expect(meta.sprites.tall).toMatchObject({
      layer: "object",
      footprint: [2, 1],
      origin: [0, 24],
      zbias: 0,
      fps: 0,
    });
  });

  it("gives the same atlas for the same sources, byte for byte, as a PNG that reads back", () => {
    const again = compileArt(
      sources([DOT], { recolour: {}, variants: { dot: { inked: { r: "k" } } } }),
    );
    const png = encodePng(atlas.width, atlas.height, atlas.rgba);
    expect(Buffer.compare(png, encodePng(again.width, again.height, again.rgba))).toBe(0);
    expect(JSON.stringify(again.meta)).toBe(JSON.stringify(atlas.meta));
    expect([...png.subarray(0, 8)]).toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    expect(png.readUInt32BE(16)).toBe(atlas.width);
    expect(png.readUInt32BE(20)).toBe(atlas.height);
    // One IDAT chunk after the 13-byte header chunk: 8-bit RGBA rows, each behind a filter byte.
    const length = png.readUInt32BE(33);
    expect(png.subarray(37, 41).toString("latin1")).toBe("IDAT");
    const raw = inflateSync(png.subarray(41, 41 + length));
    expect(raw.length).toBe(atlas.height * (atlas.width * 4 + 1));
    const at = dot?.frames[frameKey("default")];
    if (!at) return;
    const row = at.y * (atlas.width * 4 + 1);
    expect(raw[row]).toBe(0);
    expect([...raw.subarray(row + 1 + (at.x + 1) * 4, row + 5 + (at.x + 1) * 4)]).toEqual([
      255, 0, 0, 255,
    ]);
  });
});

describe("The atlas holds what the map draws (note 146 §8)", () => {
  const atlas = compileArt(readSources(ART));
  const names = Object.keys(atlas.meta.sprites);

  it("holds Habitat's own: the case file, the in-tray and the lab", () => {
    expect(names).toEqual(
      expect.arrayContaining(["case-file", "tray", "lab-rack", "lab-bench", "lab-pegboard"]),
    );
  });

  it("holds one prop for each of the twelve functions, all of one size and one origin", () => {
    expect(BUSINESS_FUNCTIONS).toHaveLength(12);
    const props = BUSINESS_FUNCTIONS.map((id) => atlas.meta.sprites[propOfFunction(id)]);
    for (const [i, prop] of props.entries()) {
      expect(prop, BUSINESS_FUNCTIONS[i]).toBeDefined();
      expect(prop).toMatchObject({ width: 16, height: 32, footprint: [1, 1], origin: [0, 16] });
    }
    expect(names.filter((name) => name.startsWith("fn-"))).toHaveLength(12);
  });

  it("holds the starting set: floors, the wall, desks, chairs, plants and two staff bodies", () => {
    expect(names).toEqual(
      expect.arrayContaining([
        "floor-carpet",
        "floor-sidewalk",
        "floor-rubber",
        "wall-plaster-face",
        "wall-plaster-window",
        "wall-plaster-cap",
        "desk",
        "chair",
        "owner-desk",
        "plant-tall",
        "lobby-couch",
        "staff",
        "staff-b",
      ]),
    );
    for (const body of ["staff", "staff-b"]) {
      const frames = Object.keys(atlas.meta.sprites[body]?.frames ?? {});
      expect(frames).toEqual(
        expect.arrayContaining([
          "idle-down-0",
          "idle-up-0",
          "walk-side-1",
          "sit-up-0",
          "sit-down-0",
        ]),
      );
    }
  });

  it("fits a texture every browser can load", () => {
    expect(atlas.width).toBeLessThanOrEqual(2048);
    expect(atlas.height).toBeLessThanOrEqual(2048);
  });
});

describe("The starting set carries its notices (note 146 §8)", () => {
  const dir = join(ART, "oddboro");
  const source = JSON.parse(readFileSync(join(dir, "SOURCE.json"), "utf8")) as {
    readonly repository: string;
    readonly commit: string;
    readonly files: Readonly<Record<string, string>>;
  };

  it("keeps each copied sprite unchanged from its source at the recorded commit", () => {
    expect(source.commit).toMatch(/^[0-9a-f]{40}$/);
    const copied = readSources(ART)
      .sprites.map((s) => s.file)
      .filter((file) => file.startsWith("oddboro/"))
      .map((file) => file.slice("oddboro/".length))
      .sort();
    expect(Object.keys(source.files).sort()).toEqual(copied);
    for (const [file, sha256] of Object.entries(source.files)) {
      const found = createHash("sha256")
        .update(readFileSync(join(dir, file)))
        .digest("hex");
      expect(found, file).toBe(sha256);
    }
  });

  it("keeps the source's licence and notice beside them, and lists them in the notices", () => {
    expect(existsSync(join(dir, "LICENSE"))).toBe(true);
    expect(readFileSync(join(dir, "NOTICE"), "utf8")).toContain("New Altitude, Inc.");
    const notices = readFileSync(join(REPO, "THIRD_PARTY_NOTICES"), "utf8");
    expect(notices).toContain("web/art/oddboro");
    expect(notices).toContain(source.commit);
  });
});
