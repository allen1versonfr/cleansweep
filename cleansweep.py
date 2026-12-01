"""Command-line version of cleansweep. Dry run unless you pass --apply.
Only identical files are moved; look-alike photos and videos are listed for you to check in the app."""

import argparse
import sys
from pathlib import Path

from core import TRASH_NAME, remove_copy, scan


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # file names the console can't show don't crash the listing
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", help="the folder that holds your subfolders")
    ap.add_argument("--apply", action="store_true", help="actually move identical copies (default is a dry run)")
    ap.add_argument("--all-files", action="store_true", help="check every file type, not just pics and vids")
    ap.add_argument("--no-similar", action="store_true", help="skip the look-alike photo and video search")
    args = ap.parse_args()

    root = Path(args.folder).resolve()
    if not root.is_dir():
        print(f"Not a folder: {root}")
        return 1

    res = scan(root, args.all_files, not args.no_similar)
    rel = lambda p: p.relative_to(root)  # noqa: E731
    print(f"Scanned {len(res.owner)} files in {len(res.ages)} folders, {len(res.groups)} duplicate sets.")
    moved = freed = kept_aside = 0
    for g in res.groups:
        files = g.files()
        if g.kind == "similar":
            print(f"\nLOOK-ALIKE (not moved, check in the app): {g.note}")
            for p in files:
                print(f"  {rel(p)}")
            continue
        print(f"\nKEEP  {rel(files[0])}")
        for p in files[1:]:
            print(f"  dup {rel(p)}")
            freed += res.meta[p].size
            if args.apply:
                if remove_copy(root, p) == "moved":
                    kept_aside += 1
            moved += 1

    mb = freed / (1024 * 1024)
    if args.apply:
        print(f"\nSent {moved - kept_aside} identical copies ({mb:.1f} MB) to the Recycle Bin.")
        if kept_aside:
            print(f"{kept_aside} were on a drive without a Recycle Bin, so they're in {root / TRASH_NAME}.")
    else:
        print(f"\nDry run: {moved} identical copies ({mb:.1f} MB) would go to the Recycle Bin. "
              "Run again with --apply to do it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
