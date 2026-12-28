/* A QR code of a short text, as the path of an SVG. Byte mode, error correction M, versions 1 to 10 (up to 213
   bytes): enough for any link of the site. 404.html draws the address of a shared link with it, so a computer
   can hand the link to a phone; the code is computed here and nothing leaves the browser.
   SofiaQR.matrix(text[, mask]) → rows of 0/1, or null when the text does not fit; SofiaQR.path(text) → { size, d }. */
(function (root) {
  'use strict';

  /* Powers and logarithms of GF(256), polynomial x^8 + x^4 + x^3 + x^2 + 1. */
  var EXP = [], LOG = [];
  for (var e = 0, x = 1; e < 255; e++) { EXP[e] = x; LOG[x] = e; x <<= 1; if (x & 0x100) x ^= 0x11d; }
  for (e = 255; e < 510; e++) EXP[e] = EXP[e - 255];

  /* Level M, by version: correction codewords per block, then pairs of (blocks, data codewords per block). */
  var BLOCKS = [null, [10, 1, 16], [16, 1, 28], [26, 1, 44], [18, 2, 32], [24, 2, 43], [16, 4, 27], [18, 4, 31],
    [22, 2, 38, 2, 39], [22, 3, 36, 2, 37], [26, 4, 43, 1, 44]];
  /* Centres of the alignment patterns, by version. */
  var ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50]];

  function utf8(text) {
    var s = unescape(encodeURIComponent(String(text))), out = [];
    for (var i = 0; i < s.length; i++) out.push(s.charCodeAt(i));
    return out;
  }

  function dataCodewords(v) {
    var b = BLOCKS[v], n = 0;
    for (var i = 1; i < b.length; i += 2) n += b[i] * b[i + 1];
    return n;
  }

  /* The smallest version whose data codewords hold the mode (4 bits), the count (8 bits, 16 from version 10) and the bytes. */
  function versionFor(length) {
    for (var v = 1; v <= 10; v++) {
      if (4 + (v < 10 ? 8 : 16) + 8 * length <= 8 * dataCodewords(v)) return v;
    }
    return 0;
  }

  /* Remainder of data · x^n by the generator of n correction codewords. */
  function correction(data, n) {
    var gen = [1], i, j;
    for (i = 0; i < n; i++) {
      gen.push(0);
      for (j = gen.length - 1; j > 0; j--) gen[j] = gen[j - 1] ^ (gen[j] ? EXP[LOG[gen[j]] + i] : 0);
      gen[0] = gen[0] ? EXP[LOG[gen[0]] + i] : 0;
    }
    /* gen holds the coefficients from x^0 up; the division walks them from the highest. */
    var rem = [];
    for (i = 0; i < n; i++) rem.push(0);
    for (i = 0; i < data.length; i++) {
      var f = data[i] ^ rem.shift();
      rem.push(0);
      if (f) for (j = 0; j < n; j++) rem[j] ^= EXP[LOG[gen[n - 1 - j]] + LOG[f]];
    }
    return rem;
  }

  /* Every codeword of the symbol, data and correction interleaved by block. */
  function codewords(bytes, v) {
    var total = dataCodewords(v), bits = [], i, j;
    function push(value, length) { for (var k = length - 1; k >= 0; k--) bits.push((value >>> k) & 1); }
    push(4, 4); push(bytes.length, v < 10 ? 8 : 16);
    for (i = 0; i < bytes.length; i++) push(bytes[i], 8);
    push(0, Math.min(4, 8 * total - bits.length));
    while (bits.length % 8) bits.push(0);
    var data = [];
    for (i = 0; i < bits.length; i += 8) { var c = 0; for (j = 0; j < 8; j++) c = (c << 1) | bits[i + j]; data.push(c); }
    for (i = 0; data.length < total; i++) data.push(i % 2 ? 0x11 : 0xec);

    var b = BLOCKS[v], blocks = [], at = 0;
    for (i = 1; i < b.length; i += 2) {
      for (j = 0; j < b[i]; j++) { var d = data.slice(at, at + b[i + 1]); at += b[i + 1]; blocks.push({ d: d, e: correction(d, b[0]) }); }
    }
    var out = [], longest = b[b.length - 1];
    for (i = 0; i < longest; i++) for (j = 0; j < blocks.length; j++) if (i < blocks[j].d.length) out.push(blocks[j].d[i]);
    for (i = 0; i < b[0]; i++) for (j = 0; j < blocks.length; j++) out.push(blocks[j].e[i]);
    return out;
  }

  var MASKS = [
    function (x, y) { return (x + y) % 2 === 0; },
    function (x, y) { return y % 2 === 0; },
    function (x, y) { return x % 3 === 0; },
    function (x, y) { return (x + y) % 3 === 0; },
    function (x, y) { return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0; },
    function (x, y) { return (x * y) % 2 + (x * y) % 3 === 0; },
    function (x, y) { return ((x * y) % 2 + (x * y) % 3) % 2 === 0; },
    function (x, y) { return ((x + y) % 2 + (x * y) % 3) % 2 === 0; }
  ];

  /* The four penalties of the standard: runs of five or more, blocks of 2 × 2, finder look-alikes, and balance. */
  function penalty(m) {
    var n = m.length, score = 0, x, y, dark = 0;
    function line(get) {
      var run = 1, i, row = '';
      for (i = 0; i < n; i++) {
        row += get(i);
        if (i && get(i) === get(i - 1)) run++;
        else { if (run >= 5) score += run - 2; run = 1; }
      }
      if (run >= 5) score += run - 2;
      for (i = 0; i + 11 <= n; i++) {
        var w = row.substr(i, 11);
        if (w === '10111010000' || w === '00001011101') score += 40;
      }
    }
    for (y = 0; y < n; y++) (function (r) { line(function (i) { return m[r][i]; }); })(y);
    for (x = 0; x < n; x++) (function (c) { line(function (i) { return m[i][c]; }); })(x);
    for (y = 0; y < n; y++) for (x = 0; x < n; x++) {
      dark += m[y][x];
      if (x + 1 < n && y + 1 < n && m[y][x] === m[y][x + 1] && m[y][x] === m[y + 1][x] && m[y][x] === m[y + 1][x + 1]) score += 3;
    }
    return score + 10 * Math.floor(Math.abs(dark * 20 - n * n * 10) / (n * n));
  }

  function build(v, data, mask) {
    var n = 17 + 4 * v, m = [], fn = [], x, y, i, j;
    for (y = 0; y < n; y++) { m.push([]); fn.push([]); for (x = 0; x < n; x++) { m[y].push(0); fn[y].push(0); } }
    function set(x, y, dark) { m[y][x] = dark ? 1 : 0; fn[y][x] = 1; }

    for (i = 0; i < n; i++) { if (!fn[6][i]) set(i, 6, i % 2 === 0); if (!fn[i][6]) set(6, i, i % 2 === 0); }
    function finder(cx, cy) {
      for (var dy = -4; dy <= 4; dy++) for (var dx = -4; dx <= 4; dx++) {
        var px = cx + dx, py = cy + dy, d = Math.max(Math.abs(dx), Math.abs(dy));
        if (px >= 0 && px < n && py >= 0 && py < n) set(px, py, d !== 2 && d !== 4);
      }
    }
    finder(3, 3); finder(n - 4, 3); finder(3, n - 4);
    var a = ALIGN[v];
    for (i = 0; i < a.length; i++) for (j = 0; j < a.length; j++) {
      if ((i === 0 && j === 0) || (i === 0 && j === a.length - 1) || (i === a.length - 1 && j === 0)) continue;
      for (y = -2; y <= 2; y++) for (x = -2; x <= 2; x++) set(a[i] + x, a[j] + y, Math.max(Math.abs(x), Math.abs(y)) !== 1);
    }
    function format(k) {
      var rem = k, bits, b;  /* level M is 00: the five bits are the mask alone */
      for (b = 0; b < 10; b++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
      bits = ((k << 10) | rem) ^ 0x5412;
      function bit(p) { return (bits >>> p) & 1; }
      for (b = 0; b <= 5; b++) set(8, b, bit(b));
      set(8, 7, bit(6)); set(8, 8, bit(7)); set(7, 8, bit(8));
      for (b = 9; b < 15; b++) set(14 - b, 8, bit(b));
      for (b = 0; b < 8; b++) set(n - 1 - b, 8, bit(b));
      for (b = 8; b < 15; b++) set(8, n - 15 + b, bit(b));
      set(8, n - 8, 1);
    }
    format(0);  /* reserves the format modules; the real bits are written once the mask is known */
    if (v >= 7) {
      var rem = v;
      for (i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      var bits = (v << 12) | rem;
      for (i = 0; i < 18; i++) { var p = n - 11 + i % 3, q = Math.floor(i / 3), d = (bits >>> i) & 1; set(p, q, d); set(q, p, d); }
    }

    i = 0;
    for (var right = n - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (var vert = 0; vert < n; vert++) for (j = 0; j < 2; j++) {
        x = right - j; y = ((right + 1) & 2) === 0 ? n - 1 - vert : vert;
        if (!fn[y][x] && i < data.length * 8) { m[y][x] = (data[i >>> 3] >>> (7 - (i & 7))) & 1; i++; }
      }
    }

    function masked(k) {
      for (var yy = 0; yy < n; yy++) for (var xx = 0; xx < n; xx++) if (!fn[yy][xx] && MASKS[k](xx, yy)) m[yy][xx] ^= 1;
    }
    var best = mask, low = Infinity;
    if (best == null) {
      for (var k = 0; k < 8; k++) {
        masked(k); format(k);
        var s = penalty(m);
        if (s < low) { low = s; best = k; }
        masked(k);
      }
    }
    masked(best); format(best);
    return m;
  }

  function matrix(text, mask) {
    var bytes = utf8(text), v = versionFor(bytes.length);
    return v ? build(v, codewords(bytes, v), mask) : null;
  }

  /* One closed rectangle per run of dark modules, in a square of size × size with the quiet zone of four modules. */
  function path(text) {
    var m = matrix(text);
    if (!m) return null;
    var n = m.length, d = '';
    for (var y = 0; y < n; y++) for (var x = 0; x < n; x++) {
      if (!m[y][x]) continue;
      var from = x;
      while (x + 1 < n && m[y][x + 1]) x++;
      d += 'M' + (from + 4) + ' ' + (y + 4) + 'h' + (x - from + 1) + 'v1h-' + (x - from + 1) + 'z';
    }
    return { size: n + 8, d: d };
  }

  root.SofiaQR = { matrix: matrix, path: path };
})(typeof window !== 'undefined' ? window : globalThis);
