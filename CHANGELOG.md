# Changelog

## [1.9.0] - 2026-12-01

Copies go to the Recycle Bin, and fewer duplicates slip through.

- Merged copies now go to the Windows Recycle Bin, so they're gone from your folders and can still be restored. On a drive without a Recycle Bin (USB sticks, SD cards, network drives), where Windows would delete them for good, they're kept in `_duplicates` instead and the results say so.
- Copies that each cut a slightly different area of the same photo are found. Photos are lined up by the details they share and only the part both show is compared.
- Copies with a username or watermark added near an edge are found. A caption across the photo or a sticker over it still doesn't count.
- Slightly zoomed copies, black-and-white crops, and dark photos that were denoised or sharpened in one copy are found.
- These kinds of copy were found by checking a real library by hand, and each now has its own test.

## [1.8.0] - 2026-12-01

Faster rescans, the main folder, and no lost dates.

- Scans remember each file's dates, checksums and fingerprints, so the next scan only reads new or changed files.
- Photos and videos directly in the main folder are compared too. A loose copy there is only kept when no subfolder has one.
- Merging keeps the earliest dates: the kept copy gets the earliest modified date of its copies, and a date taken from another copy when it has none. JPEGs without EXIF get it written in losslessly; JPEGs with EXIF are never rewritten. The merge results list every change.

## [1.7.0] - 2026-12-01

Zoom and side-by-side compare in the viewer.

- Scroll to zoom in where the pointer is, drag to move around, double-click to switch between fit and 100%. Zoom buttons and keys too: + and -, 0 to fit, 1 for 100%.
- **Compare** (or C) shows two copies side by side, each with its own arrows and Keep button. Zooming and moving apply to both, at the same spot even when the copies have different resolutions, so a resized copy can be checked against the original detail for detail.
- Two videos side by side play, pause and seek together.

## [1.6.0] - 2026-12-01

View photos and videos inside CleanSweep.

- **View** on a card, or clicking its preview, opens the copy full-window. Left and right arrows step through the set's copies, so they can be compared at full size.
- Click a photo to see it at its own size and scroll around it. HEIC, TIFF and other photos Windows' browser engine can't show are converted on the fly.
- Videos play inside the app, with seeking. MP4, MOV, WebM and MKV are supported, which covers phone and camera videos; older formats offer **Open with Windows** instead.
- **Keep this** in the viewer chooses that copy as the keeper. V opens the chosen copy from the keyboard.
- Files are handed to the window by a small server that only answers this PC and only serves files from the current scan.

## [1.5.0] - 2026-11-30

Small crops and cropped videos.

- Small crops are found, down to about 1% of the photo, when they kept the photo's date taken (crops from phone galleries and most editors do). Crops down to about a fifth of the photo are found either way.
- Cropped videos are found: zoomed in, or cut to a vertical phone video.
- A crop that was enlarged afterwards is no longer suggested over the whole picture. Cards say "cropped".

## [1.4.0] - 2026-11-30

Cropped photos and rotated videos.

- Cropped copies of a photo are found: cut from the middle, cut square, cut from a corner, or cut and then shrunk or brightened. The whole picture is suggested as the one to keep.
- Overlapping halves of a panorama and different photos with the same logo don't count as crops.
- Videos saved sideways or upside down are found, and the set says "rotated".

## [1.3.0] - 2026-11-30

Sharper look-alike detection, and clearer subfolders.

- Photos rotated or flipped in an editor are now found, including selfie-mirrored copies.
- Copies with a frame, padding or screenshot bars around them are found. The frame doesn't make a copy look sharper when the keeper is suggested.
- Copies edited for brightness, contrast, colour or black and white, or given a small watermark, are found. Burst shots where the subject moved still aren't matched.
- A re-saved copy with exactly the same pixels says so.
- Each set says how its copies differ, for example "rotated, borders added or cut".
- Every card starts with the subfolder its copy is in and marks the oldest one. The set list and the set's note name the subfolders too.

## [1.2.0] - 2026-11-30

Updates from inside the app.

- CleanSweep checks GitHub for a newer version a few seconds after it opens. When there is one, a bar says so, with What's new and Update now.
- Update now downloads the new installer, checks it against GitHub's checksum, installs it, and reopens CleanSweep.
- The version button in the header opens Updates: check now, read the release notes, or turn automatic checks off.
- The portable copy can't install itself, so it links to the release page instead.

## [1.1.0] - 2026-11-30

A new look.

- The app is redrawn around the icon's teal, in a native window. It follows Windows' light or dark setting.
- Review shows every copy as a large preview card. The copy you keep stays bright; the ones that move are dimmed and labelled "Moves to _duplicates".
- A list of every set sits beside the review, showing which sets are merged, skipped or still open. Click any set to jump to it.
- With Dry run off, a red banner and a red Merge button make it clear that files really move.
- The summary can open the _duplicates folder, and lists what happened to each file.
- Clearer messages for a folder that doesn't exist, a folder with no subfolders, and a library with no duplicates.

## [1.0.0] - 2026-11-30

First release.

- Finds identical pics and vids across the subfolders of one folder and keeps the copy in the oldest subfolder.
- Finds look-alikes: photos that were resized or re-saved, and videos that were re-encoded, resized, letterboxed, trimmed or mirrored. These are only merged after you review them.
- Review mode shows each set side by side with previews, date taken, camera, resolution, video length and size.
- Dry run is on by default. Removed copies go to a `_duplicates` folder, never the Recycle Bin or deleted.
- Installs per user, with no admin prompt. Adds a Start menu shortcut and an uninstaller in Windows Settings > Apps.
