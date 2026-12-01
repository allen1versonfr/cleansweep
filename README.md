# CleanSweep

Finds duplicate pics and vids in the subfolders of one folder.

- Two copies in the same subfolder: one is kept.
- Copies in different subfolders: the copy in the oldest subfolder is kept.
- Photos and videos sitting directly in the main folder are compared too. A loose copy there is only kept when no subfolder has one, since the main folder is usually where unsorted files land.

Removed copies go to the Windows **Recycle Bin**: gone from your folders and gallery apps, and any of them can be restored from the bin. The space is freed when you empty it. On a drive that has no Recycle Bin (most USB sticks and SD cards, network drives), Windows would delete files for good, so there CleanSweep moves them into a `_duplicates` folder inside your folder instead; delete it once you've checked it.

When copies are merged, the kept one keeps the earliest dates of the set: its modified date becomes the earliest of all the copies', and if it has no date taken but another copy does (common after sending a photo through a chat app), it gets that date. For a JPEG without any EXIF data the date taken is written into the file, losslessly: the picture itself isn't touched, and a JPEG that already has EXIF is never rewritten. For other formats the modified date carries it. Every change is listed in the merge results, and a dry run only says what it would do.

## Install

Download **CleanSweep-Setup.exe** from the [latest release](https://github.com/allen1versonfr/cleansweep/releases/latest) and run it. It installs for your user only, so there's no admin prompt. It adds CleanSweep to the Start menu, and an uninstaller under Windows Settings > Apps.

If you'd rather not install anything, download **CleanSweep-portable.zip**, unzip it, and run `CleanSweep.exe`.

Windows 10 or 11, 64-bit. Windows may warn that the app is from an unknown publisher, because it isn't code-signed. Choose **More info**, then **Run anyway**.

## Use

1. **Choose folder…** and pick the folder that holds your subfolders, then **Scan**. CleanSweep remembers the folder for next time.
2. Pick a mode:
   - **Review each set**: every copy in a set is shown as a card with a large preview, the date taken, camera, resolution, video length and size. The suggested keeper is selected; click another card to keep that one instead, then **Merge** or **Skip**. The list on the left shows every set and what you did with it. Keys: 1–9 pick, Enter merge, S skip, B back, V view.
   - **View** (or click a preview) opens the copy full-window inside CleanSweep. Left and right arrows step through the set's copies, videos play with sound, and **Keep this** chooses that copy. Scroll to zoom where the pointer is, drag to move around, double-click for 100% (or use the zoom buttons, + and -, 0 to fit, 1 for 100%). **Compare** (or C) shows two copies side by side: zooming and moving apply to both at once, at the same spot even when their resolutions differ, and two videos play, pause and seek together. In compare, the arrows change the right copy and Shift+arrows the left. Photos in any format CleanSweep reads are shown, HEIC included. Videos in MP4, MOV, WebM and MKV play, which covers phone and camera videos; for anything else, **Open with Windows** opens it in your usual app.
   - **Merge identical automatically**: lists every set, then moves all identical copies with one button.
3. **Dry run** is on every time the app starts: nothing moves, you only see what would happen. Switch it off when you trust the results; a red banner shows while it's off.

The app follows Windows' light or dark setting.

## Updates

CleanSweep checks GitHub for a newer version a few seconds after it opens. When there is one, a bar appears under the options. **Update now** downloads the new installer, checks it against GitHub's checksum, installs it and reopens CleanSweep; nothing is installed until you press it. The version button next to the name (for example `v1.2.0`) opens **Updates**, where you can check now, read what's new, or turn the automatic check off. The portable zip can't update itself, so it links to the release page instead.

## What counts as a duplicate

**Identical**: the files' bytes match exactly. These can be merged automatically. The kept copy is the one in the oldest subfolder.

**Look-alike**: these are only ever merged in review mode, by you.
- **Photos** that were resized or re-saved, cropped, rotated or flipped, framed or screenshotted (plain borders and bars are trimmed first), or edited for brightness, contrast, colour or black and white, or given a small watermark. Two picture fingerprints and the shape have to match, then a block-by-block comparison has to agree. Crops are found by lining up small corners and edges the two photos share, then comparing only the area both show, so copies that each cut a slightly different area match too. A username or watermark added near an edge is allowed; a caption across the photo or a sticker over it isn't. Copies that differ only in grain (one denoised or sharpened) match when hundreds of points agree on how they line up. Crops down to about a fifth of the photo are found anywhere in your folder. Smaller crops, down to about 1%, are found when they kept the photo's date taken, as crops from phone galleries and most editors do: searching every pair of photos for a tiny crop would take hours. Burst shots where the subject moved, overlapping halves of a panorama, different photos with the same logo, screenshots that share a layout, memes made from one template with different captions, and blank images don't count. Each set says how its copies differ.
- **Videos** that were re-encoded, resized, letterboxed, trimmed, mirrored, rotated sideways or upside down, or cropped (zoomed in, or cut to a vertical phone video). Small thumbnails taken from across each video are lined up in time, and nearly every frame has to match in every part of the picture. Two different videos filmed in the same place don't count. If a video barely moves (a still picture with music), the app tells you to watch the copies before deciding.

For look-alikes, the suggested keeper is the sharpest copy. Black bars around a video and frames around a photo don't count toward sharpness, and a crop only counts the part of the picture it shows, even if it was enlarged afterwards. After that come the longest copy (an untrimmed video), the one that still has its date taken, and finally the oldest subfolder's copy.

Both look-alike checks started from PruneGuard's repost filter. Not detected: crops under a fifth of the photo that lost their date taken (for example sent through a messaging app), crops that were also rotated, heavy artistic filters, and video crops smaller than about a fifth of the frame.

Every card names the subfolder its copy is in, and marks the oldest subfolder in the set. The list of sets shows which subfolders each set spans.

## Faster repeat scans

CleanSweep remembers what it learned about each file (dates, checksums, fingerprints) in `%LOCALAPPDATA%\CleanSweep\cache.db`. The next scan only reads files that are new or changed since, so a rescan of a big library takes a fraction of the time. A file counts as changed when its size or modified time does. The cache is removed when CleanSweep is uninstalled, and deleting it is always safe.

## Which subfolder is older

A subfolder's age is the date of the oldest photo or video inside it: the date taken when the file has one, otherwise the file's modified date. Folder creation dates are unreliable because copying a folder to a new drive resets them. If two subfolders tie (a backup holding the same oldest photo), the one created first counts as older. Each review card shows the subfolder's date.

## Run from source

Needs Python 3.10 or newer.

```
pip install -r requirements.txt
python app.py
```

The packages are optional when running from source. Without Pillow there are no photo previews, no metadata and no photo look-alikes. Without OpenCV there are no video previews and no video look-alikes. Identical files are found either way.

Command line (identical copies only; look-alikes are listed, never moved):

```
python cleansweep.py "D:\Photos"           # dry run
python cleansweep.py "D:\Photos" --apply   # moves identical copies
```

## Build

Double-click `scripts\build_exe.bat`, or run `python scripts/build.py` in an environment with `requirements.txt` and `pyinstaller` installed. The result is `dist\CleanSweep\` and `dist\CleanSweep-portable.zip`, plus `dist\CleanSweep-Setup.exe` if [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed.

Every push to `main` runs the tests and builds on GitHub Actions. The build also installs the installer, runs the installed app and uninstalls it. When `version.py` has a version with no release yet, the build publishes one with the installer and the zip. To release, bump `version.py` and add a matching section to `CHANGELOG.md`.

Tests: `python tests/test_core.py` and `python tests/test_updater.py` (against a fake GitHub release, no internet needed)

The screens are `ui/index.html`, `ui/app.css` and `ui/app.js`; their design direction is in `DESIGN.md`. To work on them in a normal browser, run `python scripts/devserver.py` and open `http://localhost:8765/ui/index.html`: the page talks to the real Python code, but the folder picker doesn't open there, so type the path. Add `--fake-update` to pretend GitHub has a newer version, to see the update screens.
