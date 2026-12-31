# EM12 Firmware (Olympus OM-D E-M1 Mark II / E125)

> [简体中文](README.md) ｜ **English**

This repository hosts third-party firmware modifications for the Olympus OM-D E-M1 Mark II (model code E125, factory firmware v3.7.0). It is not affiliated with Olympus / OM SYSTEM. Firmware binaries are not tracked in git; download them from [GitHub Releases](https://github.com/jinl1874/em12-firmware/releases). The current GitHub Latest is **v1.6.1-alpha (D18, test build)**; the previous stable release is **v1.6.0 D13** (published 2026-12-24).

## 1. Disclaimer

- Modifying firmware carries risks of **bricking, black screens, repeated reboots, unresponsive buttons, corrupted files, interrupted shooting, and being unable to roll back**; compatibility is not guaranteed across camera bodies, lenses, memory cards, and settings.
- Before flashing, **back up your photos and settings, make sure the battery is sufficiently charged, and keep a copy of the previous rollback build and the factory recovery firmware**. **Never power off, remove the SD card, or switch the camera off while flashing.**
- Verify that your camera is an E125. You decide whether to flash it and accept all resulting risks. Test builds have only passed desktop emulation and file checks and have not been verified on real hardware; test thoroughly before any important shoot.

## 2. Available Releases

| Version | File / SHA-256 | Status |
|---|---|---|
| **v1.6.1-alpha (D18, test build)** | `E125_v1.6.1-alpha_D18.BIN` (93,050,944 B)<br>`fa8f90d711a37a908c8fd6593a797bb46415ac0cf47b590d31c9e683c055f30b` | GitHub Latest, current test build; 32-slot Q-LUT and playback/focus-scale fixes, emulation and file checks only, real-hardware verification pending. See [Release v1.6.1-alpha](https://github.com/jinl1874/em12-firmware/releases/tag/v1.6.1-alpha) (includes the test build README in its assets) |
| **v1.6.0 Stable (D13)** | `E125_v1.6.0_D13.BIN` (93,050,944 B)<br>`d5ca2cb0edf053d66963d7cbeb72fb56ea7124401d0d601505dc015455cb66fc` | Previous stable release; initially tested on the author's camera, more bodies / lenses / cards are still welcome. See [Release v1.6.0](https://github.com/jinl1874/em12-firmware/releases/tag/v1.6.0) · [Full notes](docs/E125_v1.6.0_D13_README.md) |
| v1.5.2 (recommended rollback) | `E125_v1.5.2_ColorWheel.BIN`<br>`f389b87341174d250c08487a7c78f1f1dc7fcdf651a438d411c25466130d869a` | Fully verified on real hardware; suitable as a rollback build. See [Release v1.5.2](https://github.com/jinl1874/em12-firmware/releases/tag/v1.5.2) |
| Factory recovery | `E125_v3.7.0_FACTORY.BIN` | For recovering from a failed flash; see [Release v1.4.0-Stable](https://github.com/jinl1874/em12-firmware/releases/tag/v1.4.0-Stable) |

> The in-camera setup menu still shows version `3.7.0` — this is normal. Verify the installed firmware using the SHA-256 hashes above. GitHub's auto-generated "Source code" archives do **not** contain flashable files; always download the BIN from the Release assets.
> For the v1.6.0 D13 feature diff and patch manifest, see [docs/E125_v1.6.0_D13_PATCH_MANIFEST.md](docs/E125_v1.6.0_D13_PATCH_MANIFEST.md) and [patches/E125_v1.6.0_D13_feature_manifest.json](patches/E125_v1.6.0_D13_feature_manifest.json).
> The optional 32-slot Q-LUT library `QLUT32.BIN` (186,432 B, SHA `b6f874b5ed9201538f632a742c7e612fe2ce5a575dc0cd88620ff1634893c64c`) ships in `QLUT-E125-32.zip` on [Release v1.6.1-alpha](https://github.com/jinl1874/em12-firmware/releases/tag/v1.6.1-alpha). When placed on the card root it takes priority over the older `QLU40.BIN` / `QLU41.BIN`.

## 3. Features (including v1.6.1-alpha)

### New / Improved in D18 over D13
- **32-slot Q-LUT**: optional `QLUT32.BIN` on the card root, organized as 4 groups (A / B / C / D) of 8 slots. Uses the same Q button + dial; crossing a group boundary switches groups and wraps in both directions. The panel shows the group and position within it, with the overall slot number and abbreviation in the lower-left corner. Group and position are saved in `E125CFG.IDX`; switching slots within a group requires no extra card read.
- **Narrower MF focus scale, no playback residue**: scale reduced from 424×44 to 352×36 and drawn only in live view; no longer appears during playback and returns when live view resumes. JPEG data, storage and the AF motor are untouched.
- **J1 restored to "Shutter Status Recording"**: the D17 power-off curtain-close and power-on reset branches are withdrawn; native flow manages the mechanical shutter.

### New / Improved in D13 over 1.6.0 Alpha
- **4K UHD 160 Mbps**: Video Menu → Video Settings → 4K Bitrate, selectable 100 / 160 Mbps for 3840×2160 at 24p / 25p / 30p; resets to 100 Mbps on every power-on.
- **Custom Picture Mode expanded from 6 to 10 slots**: Shooting Menu 1 → Picture Mode → Custom → Picture Mode. The original six slots are unchanged; Velvia, Kodachrome64, Soft Portrait and Cool Chrome are added. Slot selection is saved in `LUT12.IDX` on the card root.
- **Q-LUT quick switching**: short press toggles on/off, hold and turn the dial to switch slots, showing the name, index and progress bar. With the complete 8-slot external library loaded, slots 1–8 use card data and slots 9–10 are the built-in Soft Portrait and Cool Chrome.
- **Fixed 2× digital teleconverter + electronic single-shot AF**: restores lens response on half-press with the factory AF area under S-AF / S-AF+MF.
- **Debug logging**: enabled by default, can be turned off in the Setup Menu. Adds 2× electronic single-shot AF stages, electronic shutter sound entry counts, and the most recent UHD bitrate request; card writes are paused during recording.

### Aspect Ratios & Autofocus
- **XPAN 65:24** (~2.71:1): 5184×1920 output (RAW 5184×3888 retains the full field of view), wide viewfinder bars, undistorted instant review and playback, full display-layer and 6 composition-grid support, plus a 65:24 playback indicator. Entry: `Shooting Menu 1 → Aspect Ratio → 65:24` (uses the portrait 3:4 slot).
- **Four new aspect ratios**: 2:1, 17:9, 2.39:1 and 5:4, with matching icons; native 4:3 / 3:2 / 16:9 / 1:1 remain unchanged.
- **Five digital teleconverter steps**: 1.2× / 1.4× / 1.6× / 1.8× / 2×; short press toggles, long press (~0.6 s) cycles, assignable to custom buttons. `Shooting Menu 1 → Digital Teleconverter`.
- **AF-ON focus button**: assignable in Custom Menu B. S-AF focuses once per press, C-AF focuses continuously while held, without releasing the shutter.
- **Custom AF areas**: five groups, up to 11×11; focus scale moved upward, triggered by turning the dial.

### Color & Image
- **12-zone color wheel**: Super Menu → Picture Mode → Color Wheel Settings; independent HSL adjustment for 12 zones, Delete button cycles Saturation / Hue / Value, includes a grayscale entry.
- **In-camera Quasi LUT (8 slots, expandable to 32 in D18)**: curve libraries `QLU40.BIN` / `QLU41.BIN` on the card root, switched with the Q button; HUD short labels `1:LEM` … `8:HAS`; HUD label box widened 48 → 112 px, font fid 25 → 17.
- **Grain entry**: kept (little or no visible effect in the viewfinder and in-camera JPEG during testing; not fixed in this release).
- **ISO ceiling raised to 25600**.
- **Six film Looks**: Astia / Portra 400 / Classic Neg / Eterna / Polaroid / Cross Proc. (factory Picture Mode parameter replacements, not full film simulations); take effect only when `Custom` is selected at the top level of `Picture Mode`.

### Video & Monitoring
- **OM-Cinema 1 / 2, Muted Tone, OM-Log** video Picture Modes.
- **Shutter speed / shutter angle toggle, ISO / EI toggle** (normal video EI 200, OM-Log400 EI 400; E1 auto ISO extension; P/A/S remain auto-exposure with ISO constrained by the mode).
- **D2 dark-red night view mode** (night view takes priority over EI; EI may affect text brightness).
- **Removed fixed recording duration limit on standard movies** (still limited by temperature, power, card capacity and write speed); **thin red recording frame**.
- **Keep side-bar parameters on half-press**: ISO, IS, drive, image quality and Picture Mode icons remain visible under INFO Basic / Custom Settings 2; level gauge + histogram can also be enabled.
- **Fisheye compensation menu unlocked (experimental)**: J1 camera settings, levels 1 / 2 / 3; little effect with AF lenses, manual fisheye lenses still unverified.

### Shutter & Menus
- **Nine electronic shutter sounds**: Custom Menu C1 → Shutter Release / Sequential / Image Stabilizer → Electronic Shutter Sound; 10 options (Off / Original / Soft / Burst / PENTAX ME / A92 / Z8 / Kodak / Ciallo / Nyan). Sounds on every frame in single shot, continuous and L/H silent bursts; mechanical shutter stays silent. v1.6.0 also adds separate Low / Medium / High volume levels, independent of video playback volume.
- **D1 JPEG noise reduction and sharpness adjustment**.
- **Simplified Chinese menus**: 15 shutter-related "silent" labels unified as "electronic shutter", plus Chinese titles for custom LUT menus.

### Disabled in This Release & Not Yet Available
- **Four features disabled in D13** (did not meet expectations on real hardware, scheduled for rework; still not restored in D18): anamorphic desqueeze monitoring, RL red soft glow, Color Wheel Effect, and ART Filter Effect Level C (factory ART filters and the Grain entry are kept).
- **Not available / not yet verified**: mechanical shutter curtain closing on power-off and reset on power-on (withdrawn in D18), Live ND (handheld ND2/4/8 in D18 still produces blur, no inter-frame registration), Handheld High Res Shot, Starry Sky AF, Subject Detection, 2nd-gen Face Detection, FHD120, 4K 50/60p, Panasonic lens sync IS, standalone monitoring LUT, and EI metadata in MOV files.

## 4. How to Flash

1. Format the SD card as **FAT32 (≤ 32 GB)** and place the files in the structure below (`QLU` files must be in the root folder — a subfolder will not be loaded; flashing the main firmware alone does not affect an existing curve library, so changing LUT curves does not require reflashing):

```
SD card root/
├─ DCOLYMP/
│   └─ E1259999.BIN        ← rename E125_v1.6.1-alpha_D18.BIN (or v1.6.0 D13); verify SHA fa8f90d7… / d5ca2cb0…
├─ QLUT32.BIN              ← optional: 32-slot Q-LUT library (takes priority over QLU40/41 below)
├─ QLU40.BIN               ← 8-slot LUT curve library (optional, same content as QLU41)
└─ QLU41.BIN               ← copy of the curve library
```

> The 10-slot Custom selection file `LUT12.IDX` and the custom parameters file `E125CFG.IDX` are created by the camera at runtime on the card root; do not pre-create or manually edit them. **Before rolling back to D17a or earlier, restore the pre-upgrade backup of `E125CFG.IDX`**, as older builds may reject a new record containing group B/C/D numbers. To roll back the firmware, simply replace `E1259999.BIN` with v1.6.0 D13, v1.5.2 or the factory recovery image.

2. Insert the card into the camera and set the power switch to **OFF**.
3. **Hold the OK button down**, then turn the power switch to **ON**.
4. The orange LED stays lit for about **10–20 seconds** while flashing — **never power off, remove the card, or switch the camera off during this time**.
5. **A blinking LED means the update has finished**: turn the camera off, then back on, and check Q-button LUT switching, the 65:24 aspect ratio, electronic shutter sounds and the 4K bitrate option.

> If something goes wrong, send the raw logs from the SD card's `DEBUG` folder along with the build version, lens, card model, shooting mode and step-by-step reproduction to the Xiaohongshu community group or 2596654394@qq.com. If the camera will not power on, flash the factory recovery image `E125_v3.7.0_FACTORY.BIN` to recover.
