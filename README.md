# cleansweep

Finds duplicate pics and vids in the subfolders of one folder.

- Two copies in the same subfolder: one is kept.
- Copies in different subfolders: the copy in the oldest subfolder is kept.

Removed copies are moved to `_duplicates` inside your folder, never deleted. Check them, then delete that folder yourself.

## Install

Needs Python 3.10 or newer.

```
pip install -r requirements.txt
```

The packages are optional. Without them, cleansweep still finds identical files, but there are no previews, no metadata and no look-alike search.

| Package | Adds |
| --- | --- |
| Pillow | photo previews, date taken, camera, resolution, look-alike photo search |
| pillow-heif | the same for iPhone HEIC photos |
| opencv-python-headless | video previews |

## App

```
python app.py
```

1. Browse to the folder that holds your subfolders.
2. Pick a mode:
   - **Review each set**: shows every set side by side with previews, the date taken, camera, resolution, length and size. The suggested keeper is pre-selected; pick another, merge, or skip. Keys: 1–9 pick, Enter merge, S skip, ← back.
   - **Merge identical files automatically**: lists every set, then moves all identical copies with one button.
3. **Dry run** is on by default: nothing moves, you only get a log of what would happen. Untick it when you trust the results.

## What counts as a duplicate

**Identical**: the files' bytes match exactly. These can be merged automatically. The kept copy is the one in the oldest subfolder.

**Look-alike**: the same photo resized or re-saved, for example a copy shrunk for sharing. These are only ever merged in review mode, by you. The suggested keeper is the sharpest copy (most pixels), then the one that still has its date taken, then the oldest subfolder's. The check comes from PruneGuard's repost filter. Two picture fingerprints and the shape have to match, then a block-by-block pixel comparison has to agree. Screenshots that share a layout and memes made from one template with different captions don't count as look-alikes. Neither do blank images.

Edited copies (crops, filters) and re-encoded videos are not detected yet.

## Which subfolder is older

A subfolder's age is the date of the oldest photo or video inside it: the date taken when the file has one, otherwise the file's modified date. Folder creation dates are unreliable because copying a folder to a new drive resets them. If two subfolders tie (a backup holding the same oldest photo), the one created first counts as older. Each review card shows the subfolder's date.

## Command line

```
python cleansweep.py "D:\Photos"           # dry run
python cleansweep.py "D:\Photos" --apply   # moves identical copies
```

`--all-files` checks every file type, `--no-similar` skips the look-alike search. Look-alikes are listed but never moved from the command line.
