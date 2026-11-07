// A synthetic thumbnail atlas for the perf harness: one PNG texture of
// flat-coloured tiles plus the `atlas_metadata.json` shape the server packs
// (`atlas_0` → `<id>.png` → fractional rect). Encoded here with node's zlib
// so the harness adds no dependency. Served by mock-api.mjs when asked for.
import zlib from 'node:zlib';

const CRC_TABLE = new Int32Array(256);
for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    CRC_TABLE[n] = c;
}
function crc32(buf) {
    let c = -1;
    for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
    return (c ^ -1) >>> 0;
}
function chunk(type, data) {
    const len = Buffer.alloc(4);
    len.writeUInt32BE(data.length);
    const body = Buffer.concat([Buffer.from(type, 'ascii'), data]);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(body));
    return Buffer.concat([len, body, crc]);
}

/** RGBA pixels → PNG bytes (8-bit, colour type 6, no interlace). */
export function encodePng(width, height, rgba) {
    const stride = width * 4;
    const raw = Buffer.alloc((stride + 1) * height);
    for (let y = 0; y < height; y++) {
        raw[y * (stride + 1)] = 0; // filter: none
        rgba.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
    }
    const ihdr = Buffer.alloc(13);
    ihdr.writeUInt32BE(width, 0);
    ihdr.writeUInt32BE(height, 4);
    ihdr[8] = 8; // bit depth
    ihdr[9] = 6; // RGBA
    ihdr[10] = 0;
    ihdr[11] = 0;
    ihdr[12] = 0;
    return Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        chunk('IHDR', ihdr),
        chunk('IDAT', zlib.deflateSync(raw, { level: 6 })),
        chunk('IEND', Buffer.alloc(0)),
    ]);
}

/**
 * One atlas texture holding a `tile`×`tile` px tile for each of the first
 * `size/tile`² ids, and the metadata the client turns into icon mappings.
 */
export function buildSyntheticAtlas(ids, { size = 1024, tile = 16 } = {}) {
    const perRow = Math.floor(size / tile);
    const capacity = perRow * perRow;
    const used = ids.slice(0, capacity);
    const rgba = Buffer.alloc(size * size * 4);
    const entries = {};
    used.forEach((id, i) => {
        const col = i % perRow;
        const row = Math.floor(i / perRow);
        const r = (id * 37) & 0xff;
        const g = (id * 91) & 0xff;
        const b = (id * 157) & 0xff;
        for (let y = 0; y < tile; y++) {
            for (let x = 0; x < tile; x++) {
                const o = ((row * tile + y) * size + col * tile + x) * 4;
                rgba[o] = r;
                rgba[o + 1] = g;
                rgba[o + 2] = b;
                rgba[o + 3] = 255;
            }
        }
        entries[`${id}.png`] = {
            x: (col * tile) / size,
            y: (row * tile) / size,
            width: tile / size,
            height: tile / size,
            original_width: tile,
            original_height: tile,
        };
    });
    return {
        png: encodePng(size, size, rgba),
        width: size,
        height: size,
        tiles: used.length,
        metadata: { atlas_0: entries },
    };
}
