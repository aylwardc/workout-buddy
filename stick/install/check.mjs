// Exercise the shipped JS against the real downloads and a simulated USB interface.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { createHash } from "node:crypto";

const dir = resolve(process.argv[2]);
const url = path => pathToFileURL(resolve(dir, path));
const read = async path => new Uint8Array(await readFile(url(path)));
const { prepare, install } = await import(url("install.mjs"));
const esp = await import(url("esptool.mjs"));
const html = await readFile(url("index.html"), "utf8");
const [, hash] = html.match(/data-manifest="([a-f0-9]{64})"/);
const originalFetch = globalThis.fetch;
const fetched = [];
globalThis.fetch = async (path, options) => {
  assert.deepEqual(options, { cache: "no-store", redirect: "error", credentials: "same-origin" });
  fetched.push(path);
  return new Response(await read(path));
};
const kit = await prepare(hash);
globalThis.fetch = originalFetch;
assert.deepEqual(fetched, ["manifest.json", ...kit.doc.builds[0].parts.map(part => part.path)]);
assert.ok(html.includes(`href="${kit.doc.origin}/today?setup=1"`));
assert.ok(html.indexOf("/today?setup=1") < html.indexOf('id="board"'));
assert.ok(html.includes(`id="origin">${kit.doc.origin}<`) && html.includes(`id="version">${kit.doc.version}<`));
assert.ok(!/@(SERVICE|VERSION|MANIFEST_SHA256)@/.test(html));
assert.match(html, /First install erases everything, including unsent sets/);
const parts = kit.doc.builds[0].parts;
assert.equal(kit.files.length, 4);
for (const { data, address } of kit.files) {
  assert.equal(parts.find(p => p.offset === address).md5, createHash("md5").update(data).digest("hex"));
}
await assert.rejects(prepare("0".repeat(64), read), /manifest/);
const wrong = structuredClone(kit.doc);
wrong.builds[0].chipFamily = "ESP32-C3";
const wrongBytes = new TextEncoder().encode(JSON.stringify(wrong));
await assert.rejects(prepare(createHash("sha256").update(wrongBytes).digest("hex"), () => wrongBytes), /target/);
for (const part of parts) {
  await assert.rejects(prepare(hash, path => read(path === part.path ? "missing.bin" : path)), /ENOENT/);
  await assert.rejects(prepare(hash, async path => {
    const bytes = await read(path);
    if (path === part.path) bytes[0] ^= 1;
    return bytes;
  }), /Damaged/);
}
console.log("Verified downloads, stale manifest, each missing file and each corrupt file.");

// Use the real loader's chip definitions against fake register values. No browser or device.
const transport = new esp.Transport({ getInfo: () => ({}) });
const silent = { clean() {}, write() {}, writeLine() {} };
const loader = new esp.ESPLoader({ transport, baudrate: 115200, terminal: silent });
const s3 = loader.romFromChipId(9);
assert.equal(s3.CHIP_NAME, "ESP32-S3");
const stub = await esp.getStubJsonByChipName(s3.CHIP_NAME, 0);
assert.ok(stub.decodedText.byteLength && stub.decodedData.byteLength);
assert.equal(esp.ESPRESSIF_VID, 0x303a);
assert.equal(esp.USB_JTAG_SERIAL_PID, 0x1001);
for (const fn of ["detectChip", "getSecurityInfo", "runStub", "detectFlashSize", "writeFlash", "flashMd5sum", "after"])
  assert.equal(typeof loader[fn], "function");

async function attempt(fault, expected, writes = 0) {
  const calls = [];
  let closed = false;
  const fake = {
    chip: fault === "chip" ? { CHIP_NAME: "ESP32-C3" } : s3,
    detectChip: async mode => { calls.push(mode); },
    getSecurityInfo: async () => ({ parsedFlags: { SECURE_BOOT_EN: fault === "protected" }, flashCryptCnt: 0 }),
    readReg: async addr => {
      if (addr === s3.EFUSE_BLOCK1_ADDR + 12) return fault === "package" ? 0 : 1 << 21;
      if (addr === s3.EFUSE_BLOCK1_ADDR + 16) return fault === "psram" ? 0 : 1 << 3;
      throw new Error("Unexpected register");
    },
    usesUsbOtg: async () => false,
    runStub: async () => { fake.IS_STUB = true; },
    detectFlashSize: async () => fault === "size" ? "4MB" : "8MB",
    writeFlash: async options => {
      calls.push("write");
      assert.equal(options.fileArray, kit.files);
      assert.equal(options.eraseAll, true);
      assert.equal(options.flashSize, "keep");
      if (fault === "write") throw new Error("disconnected");
    },
    flashMd5sum: async (addr, size) => {
      calls.push("verify");
      return fault === "readback" ? "bad" : parts.find(p => p.offset === addr && p.size === size).md5;
    },
    after: async reset => { calls.push(reset); },
    transport: { disconnect: async () => { closed = true; } },
  };
  const result = await install(kit, {
    choosePort: async () => {
      if (fault === "chooser") throw new DOMException("cancelled", "NotFoundError");
      return {};
    },
    open: () => fake,
    confirmErase: () => { calls.push("confirm"); return fault !== "confirm"; },
    status: () => {},
  });
  assert.match(result, expected, fault);
  assert.equal(calls.filter(c => c === "write").length, writes);
  assert.equal(closed, fault !== "chooser");
  if (writes) assert.deepEqual(calls.slice(0, 3), ["no_reset", "confirm", "write"]);
  if (!fault) assert.deepEqual(calls.slice(3), [...Array(4).fill("verify"), "hard_reset"]);
  else assert.ok(!calls.includes("hard_reset"));
}
await attempt("chooser", /selection cancelled/);
await attempt("chip", /Wrong chip/);
await attempt("protected", /Protected/);
await attempt("package", /package/);
await attempt("psram", /PSRAM/);
await attempt("size", /8 MB/);
await attempt("confirm", /Cancelled before erasing/);
await attempt("write", /partly written/, 1);
await attempt("readback", /partly written/, 1);
await attempt(null, /All four files verified/, 1);
console.log("Simulated USB checks passed, including wrong hardware, cancellation, failure and success.");
