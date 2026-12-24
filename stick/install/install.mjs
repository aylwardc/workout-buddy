// Web Serial is requested only on a click, after all four files are in memory.
async function digest(bytes) {
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}

async function download(path) {
  const response = await fetch(path, { cache: "no-store", redirect: "error", credentials: "same-origin" });
  if (!response.ok) throw new Error("Missing " + path);
  return new Uint8Array(await response.arrayBuffer());
}

export async function prepare(expectedHash, read = download) {
  const bytes = await read("manifest.json");
  if (await digest(bytes) !== expectedHash) throw new Error("Wrong release manifest");
  const doc = JSON.parse(new TextDecoder().decode(bytes));
  const build = doc.builds[0];
  if (doc.board !== "M5StickS3" || build.chipFamily !== "ESP32-S3" || build.parts.length !== 4)
    throw new Error("Wrong release target");
  const files = [];
  for (const part of build.parts) {
    const data = await read(part.path);
    if (data.length !== part.size || await digest(data) !== part.sha256)
      throw new Error("Damaged " + part.path);
    files.push({ address: part.offset, data });
  }
  return { doc, files };
}

export async function install(kit, { choosePort, open, confirmErase, status }) {
  let loader;
  let phase = "choose";
  try {
    const port = await choosePort();
    phase = "connect";
    status("Checking the chip and memory. Keep the cable connected.");
    loader = open(port);
    // Already in download mode. Identify the chip before loading a RAM stub.
    await loader.detectChip("no_reset");
    const chip = loader.chip;
    if (chip.CHIP_NAME !== "ESP32-S3") return "Wrong chip. Only a StickS3 is supported. Nothing was erased.";
    const info = await loader.getSecurityInfo();
    if (info.parsedFlags.SECURE_BOOT_EN || info.parsedFlags.SECURE_DOWNLOAD_ENABLE || info.flashCryptCnt !== 0)
      return "Protected device. Stop here. Nothing was erased.";
    // esptool-js 0.7.1 ESP32S3ROM: package 1 is PICO-1, PSRAM code 1 is 8 MB.
    if (await chip.getPkgVersion(loader) !== 1 || await chip.getPsramCap(loader) !== 1)
      return "Unexpected chip package or PSRAM. Check the StickS3 label. Nothing was erased.";
    await chip.postConnect(loader);
    await loader.runStub();
    if (!loader.IS_STUB || await loader.detectFlashSize() !== "8MB")
      return "Could not confirm 8 MB of flash. Stop here. Nothing was erased.";
    if (!confirmErase()) return "Cancelled before erasing. Press Power once to restart the stick.";

    phase = "write";
    status("Erasing the stick. Leave this tab open and keep USB connected.");
    await loader.writeFlash({
      fileArray: kit.files, flashMode: "keep", flashFreq: "keep", flashSize: "keep",
      eraseAll: true, compress: true,
      reportProgress(index, done, total) {
        status(`Writing file ${index + 1} of 4 · ${Math.floor(100 * done / total)}%. Keep USB connected.`);
      },
    });
    status("Checking all four files on the stick…");
    for (const part of kit.doc.builds[0].parts) {
      if (await loader.flashMd5sum(part.offset, part.size) !== part.md5)
        throw new Error("Flash verification failed");
    }
    phase = "reset";
    await loader.after("hard_reset");
    return "All four files verified. Look for the Wi-Fi setup QR code. If the screen stays dark, press Power once.";
  } catch (error) {
    if (phase === "choose" && error.name === "NotFoundError") return "Port selection cancelled. Nothing was written.";
    if (phase === "choose") return "Port access denied. Check browser permissions. Nothing was written.";
    if (phase === "connect") return "Could not identify the stick. Nothing was erased. Follow USB recovery below.";
    if (phase === "reset") return "Files verified. Press Power once to restart and look for the Wi-Fi setup QR code.";
    return "Install or verification failed. The stick may be partly written. Follow USB recovery below.";
  } finally {
    if (loader) {
      try { await loader.transport.disconnect(); } catch { /* USB may have reset already. */ }
    }
  }
}

async function start() {
  const byId = id => document.getElementById(id);
  const status = message => { byId("status").textContent = message; };
  const button = byId("connect");
  const check = byId("board");
  check.checked = false;
  if (!isSecureContext || !navigator.serial || !crypto.subtle) {
    status("Use desktop Chrome or Edge with Web Serial over HTTPS or localhost.");
    return;
  }
  try {
    const { ESPLoader, Transport, ESPRESSIF_VID, USB_JTAG_SERIAL_PID } = await import("./esptool.mjs");
    const kit = await prepare(document.body.dataset.manifest);
    byId("version").textContent = kit.doc.version;
    byId("origin").textContent = kit.doc.origin;
    status("Four downloads checked. Ready to choose a USB port.");
    check.disabled = false;
    check.onchange = () => { button.disabled = !check.checked; };
    button.onclick = async () => {
      if (!check.checked || button.disabled) return;
      button.disabled = check.disabled = true;
      const result = await install(kit, {
        status,
        choosePort: () => navigator.serial.requestPort({
          filters: [{ usbVendorId: ESPRESSIF_VID, usbProductId: USB_JTAG_SERIAL_PID }],
        }),
        open: port => new ESPLoader({ transport: new Transport(port), baudrate: 115200,
          terminal: { clean() {}, write() {}, writeLine() {} } }),
        confirmErase: () => window.confirm(
          `Erase ALL files, settings and firmware on this StickS3 and install ${kit.doc.version} for ${kit.doc.origin}?\n\nCancel if the label or service is wrong. USB cannot identify the board model.`),
      });
      status(result);
      check.checked = check.disabled = false;
    };
  } catch {
    status("Couldn’t verify all four files. Sign back into Today and reopen the installer, or reload a complete local kit. USB is disabled.");
  }
}

if (typeof document !== "undefined") start();
