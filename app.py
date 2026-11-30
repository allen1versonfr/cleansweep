"""CleanSweep desktop app. Run: python app.py"""

import json
import os
import queue
import sys
import traceback
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import core
import videomatch
from core import TRASH_NAME, VIDEO_EXTS, Group, ScanResult, move_to_trash, scan
from version import VERSION

try:
    from PIL import Image, ImageOps, ImageTk
except ImportError:  # previews of jpg/heic need Pillow; png/gif work without it
    Image = ImageOps = ImageTk = None

try:  # video previews
    import cv2
except ImportError:
    cv2 = None

THUMB = 220
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CleanSweep"
SETTINGS = DATA_DIR / "settings.json"
ERROR_LOG = DATA_DIR / "error.log"


def resource(name: str) -> Path:
    """A file shipped with the app, both from source and inside the PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / name if base else Path(__file__).parent / "assets" / name


def log_error(text: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} CleanSweep {VERSION}\n{text}\n")
    except OSError:
        pass


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_secs(sec: float) -> str:
    sec = int(round(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def fmt_date(ts: float | None, with_time: bool = True) -> str:
    if not ts:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d", time.localtime(ts))


def load_thumb(path: Path):
    """A Tk image for `path`, or None if it can't be previewed."""
    try:
        if path.suffix.lower() in VIDEO_EXTS:
            if not (cv2 and Image):
                return None
            cap = cv2.VideoCapture(str(path))
            try:
                n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, n // 3))
                ok, frame = cap.read()
            finally:
                cap.release()
            if not ok:
                return None
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            img.thumbnail((THUMB, THUMB))
            return ImageTk.PhotoImage(img)
        if Image:
            with Image.open(path) as img:
                img.draft("RGB", (THUMB * 2, THUMB * 2))
                img = ImageOps.exif_transpose(img)
                img.thumbnail((THUMB, THUMB))
                return ImageTk.PhotoImage(img)
        if path.suffix.lower() in {".png", ".gif"}:
            img = tk.PhotoImage(file=str(path))
            factor = max(1, max(img.width(), img.height()) // THUMB)
            return img.subsample(factor, factor)
    except Exception:
        pass
    return None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"CleanSweep {VERSION}")
        self.geometry("1100x760")
        self.minsize(800, 560)
        try:
            self.iconbitmap(default=str(resource("icon.ico")))
        except tk.TclError:
            pass
        self.report_callback_exception = self._on_error

        saved = load_settings()
        self.can_similar = core.Image is not None or videomatch.available()
        self.folder = tk.StringVar(value=saved.get("folder", ""))
        self.all_files = tk.BooleanVar(value=saved.get("all_files", False))
        self.similar = tk.BooleanVar(value=self.can_similar and saved.get("similar", True))
        self.mode = tk.StringVar(value=saved.get("mode", "review"))
        self.dry_run = tk.BooleanVar(value=True)  # always starts on: a real run is a choice made each time
        self.status = tk.StringVar(value="Pick the folder that holds your subfolders, then Scan.")

        self.res: ScanResult | None = None
        self.groups: list[Group] = []
        self.index = 0
        self.keep_choice = tk.IntVar(value=0)
        self.shown: list[Path] = []  # files on the current review screen, in card order
        self.thumbs = []  # keep references so Tk doesn't garbage-collect images
        # group index -> (log lines, files moved, bytes freed); re-deciding a group overwrites it
        self.results: dict[int, tuple[list[str], int, int]] = {}
        self.events: queue.Queue = queue.Queue()

        self._build_top()
        self.body = ttk.Frame(self, padding=10)
        self.body.pack(fill="both", expand=True)
        self._show_message("No scan yet.")
        self.after(100, self._poll)

    # ---------- layout ----------

    def _build_top(self):
        top = ttk.Frame(self, padding=(10, 10, 10, 0))
        top.pack(fill="x")

        row1 = ttk.Frame(top)
        row1.pack(fill="x")
        ttk.Label(row1, text="Folder").pack(side="left")
        ttk.Entry(row1, textvariable=self.folder).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(row1, text="Browse…", command=self._browse).pack(side="left")

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=8)
        ttk.Radiobutton(row2, text="Review each set", variable=self.mode, value="review").pack(side="left")
        ttk.Radiobutton(row2, text="Merge identical files automatically", variable=self.mode,
                        value="auto").pack(side="left", padx=(10, 0))
        ttk.Separator(row2, orient="vertical").pack(side="left", fill="y", padx=12)
        ttk.Checkbutton(row2, text="Dry run (move nothing)", variable=self.dry_run).pack(side="left")
        sim = ttk.Checkbutton(row2, text="Find look-alikes (resized photos, re-encoded videos)", variable=self.similar)
        sim.pack(side="left", padx=(10, 0))
        if not self.can_similar:
            sim.state(["disabled"])
        ttk.Checkbutton(row2, text="All file types", variable=self.all_files).pack(side="left", padx=(10, 0))
        self.scan_btn = ttk.Button(row2, text="Scan", command=self._start_scan)
        self.scan_btn.pack(side="right")

        bar = ttk.Frame(top)
        bar.pack(fill="x")
        self.progress = ttk.Progressbar(bar, mode="determinate")
        self.progress.pack(fill="x")
        ttk.Label(bar, textvariable=self.status).pack(anchor="w", pady=(4, 0))
        if core.Image is None:
            ttk.Label(bar, foreground="#a60", text="Pillow isn't installed: no photo metadata, previews or look-alike "
                      "search. Run: pip install -r requirements.txt").pack(anchor="w")

    def _on_error(self, exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        log_error(text)
        messagebox.showerror("CleanSweep", f"Something went wrong: {val}\n\nDetails were saved to {ERROR_LOG}")

    def _clear_body(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.thumbs.clear()
        for key in ("<Return>", "<s>", "<Left>") + tuple(f"<Key-{i}>" for i in range(1, 10)):
            self.unbind(key)

    def _show_message(self, text: str):
        self._clear_body()
        ttk.Label(self.body, text=text, foreground="#666").pack(expand=True)

    # ---------- scanning ----------

    def _browse(self):
        path = filedialog.askdirectory(title="Folder that holds your subfolders")
        if path:
            self.folder.set(path)

    def _start_scan(self):
        root = Path(self.folder.get()).expanduser()
        if not root.is_dir():
            messagebox.showerror("CleanSweep", "Pick a folder that exists.")
            return
        root = root.resolve()
        save_settings({"folder": str(root), "all_files": self.all_files.get(), "similar": self.similar.get(),
                       "mode": self.mode.get()})
        self.scan_btn.state(["disabled"])
        self.progress["value"] = 0
        self.status.set("Scanning…")
        self._show_message("Scanning…")
        # Tk variables may only be read on the main thread.
        all_files, similar = self.all_files.get(), self.similar.get()

        def work():
            try:
                res = scan(root, all_files, similar, lambda st, d, t: self.events.put(("progress", st, d, t)))
                self.events.put(("done", res))
            except Exception as e:
                log_error(traceback.format_exc())
                self.events.put(("error", e))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "progress":
                    _, stage, done, total = ev
                    self.progress["maximum"] = max(total, 1)
                    self.progress["value"] = done
                    self.status.set(f"{stage}… {done} of {total}")
                elif ev[0] == "done":
                    self._scan_finished(ev[1])
                elif ev[0] == "error":
                    self.scan_btn.state(["!disabled"])
                    self.status.set("Scan failed.")
                    self._show_message(f"Scan failed: {ev[1]!r}")
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _savings(self, g: Group) -> int:
        return sum(self.res.meta[m[0]].size for m in g.members[1:])

    def _scan_finished(self, res: ScanResult):
        self.scan_btn.state(["!disabled"])
        self.res = res
        cross = lambda g: len({res.owner[m[0]] for m in g.members}) > 1  # noqa: E731
        # Identical files first (cross-folder, then same folder), then look-alikes; biggest savings first in each.
        self.groups = sorted(res.groups, key=lambda g: (g.kind != "exact", not cross(g), -self._savings(g)))
        self.index = 0
        self.results.clear()
        n_exact = sum(g.kind == "exact" for g in self.groups)
        n_sim = len(self.groups) - n_exact
        exact_bytes = sum(self._savings(g) for g in self.groups if g.kind == "exact")
        self.progress["value"] = self.progress["maximum"]
        plural = lambda n, w: f"{n} {w}" + ("" if n == 1 else "s")  # noqa: E731
        self.status.set(f"{plural(len(res.owner), 'file')} in {plural(len(res.ages), 'subfolder')}. "
                        f"{plural(n_exact, 'set')} of identical files ({human_size(exact_bytes)} to free), "
                        f"{plural(n_sim, 'set')} of look-alikes.")
        if not self.groups:
            self._show_message("No duplicates found.")
        elif self.mode.get() == "review":
            self._show_group()
        else:
            self._show_auto()

    # ---------- merging ----------

    def _rel(self, p: Path) -> str:
        return str(p.relative_to(self.res.root))

    def _merge(self, idx: int, files: list[Path], keep: Path):
        dry = self.dry_run.get()
        verb = "would move" if dry else "moved"
        lines, moved, freed = [], 0, 0
        for p in files:
            if p == keep or not p.exists():
                continue
            freed += self.res.meta[p].size
            if not dry:
                move_to_trash(self.res.root, p)
            moved += 1
            lines.append(f"{verb} {self._rel(p)}  (kept {self._rel(keep)})")
        self.results[idx] = (lines, moved, freed)

    # ---------- auto mode ----------

    def _show_auto(self):
        self._clear_body()
        cols = ("action", "path", "info")
        tree = ttk.Treeview(self.body, columns=cols, show="headings")
        tree.heading("action", text="")
        tree.heading("path", text="File")
        tree.heading("info", text="Size / taken")
        tree.column("action", width=90, stretch=False)
        tree.column("info", width=230, stretch=False)
        for g in self.groups:
            files = g.files()
            keep = files[0]
            label = "KEEP" if g.kind == "exact" else "LOOK-ALIKE"
            m = self.res.meta[keep]
            parent = tree.insert("", "end", open=True,
                                 values=(label, self._rel(keep), f"{human_size(m.size)}, {fmt_date(m.taken, False)}"))
            for p in files[1:]:
                tree.insert(parent, "end", values=("  dup" if g.kind == "exact" else "  review",
                                                   "    " + self._rel(p), ""))
        sb = ttk.Scrollbar(self.body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)

        foot = ttk.Frame(self.body)
        foot.pack(side="bottom", fill="x", pady=(8, 0))
        n = sum(len(g.members) - 1 for g in self.groups if g.kind == "exact")
        n_sim = sum(g.kind == "similar" for g in self.groups)
        if n_sim:
            ttk.Label(foot, foreground="#666", text=f"{n_sim} look-alike sets are never merged automatically. "
                      "Use Review each set for those.").pack(side="left")
        label = f"Dry run: log {n} identical copies" if self.dry_run.get() else f"Move {n} identical copies to {TRASH_NAME}"
        ttk.Button(foot, text=label, command=self._apply_all).pack(side="right")
        sb.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)

    def _apply_all(self):
        n = sum(len(g.members) - 1 for g in self.groups if g.kind == "exact")
        if not self.dry_run.get() and not messagebox.askyesno("CleanSweep", f"Move {n} identical copies into {TRASH_NAME}?"):
            return
        for i, g in enumerate(self.groups):
            if g.kind == "exact":
                files = g.files()
                self._merge(i, files, files[0])
        self._show_summary()

    # ---------- review mode ----------

    def _show_group(self):
        # Skip groups that earlier merges left with fewer than two files.
        while self.index < len(self.groups) and len(self.groups[self.index].files()) < 2:
            self.index += 1
        if self.index >= len(self.groups):
            self._show_summary()
            return
        self._clear_body()
        g = self.groups[self.index]
        files = g.files()
        suggested = self.res.suggested(files, g.kind)
        self.shown = files
        self.keep_choice.set(files.index(suggested))

        head = ttk.Frame(self.body)
        head.pack(fill="x")
        ttk.Label(head, text=f"Set {self.index + 1} of {len(self.groups)}",
                  font=("Segoe UI", 13, "bold")).pack(side="left")
        badge = "IDENTICAL" if g.kind == "exact" else "LOOK-ALIKE"
        tk.Label(head, text=f" {badge} ", bg="#2a7" if g.kind == "exact" else "#c80", fg="white",
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=8)
        ttk.Label(head, text=core.describe(g, self.res, files)).pack(side="left")

        canvas = tk.Canvas(self.body, highlightthickness=0)
        hbar = ttk.Scrollbar(self.body, orient="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=hbar.set)
        cards = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=cards, anchor="nw")
        cards.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        px = [self.res.meta[p].pixels for p in files]
        unique_best = px.count(max(px)) == 1  # "sharpest" only means something when one copy stands out
        for i, p in enumerate(files):
            sharpest = g.kind == "similar" and unique_best and px[i] == max(px)
            self._card(cards, i, p, p == suggested, sharpest).grid(row=0, column=i, padx=6, pady=10, sticky="n")

        foot = ttk.Frame(self.body)
        foot.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(foot, text="← Back", command=self._back).pack(side="left")
        ttk.Label(foot, text="Keys: 1–9 pick, Enter merge, S skip, ← back", foreground="#666").pack(side="left", padx=10)
        merge_text = "Merge (dry run)" if self.dry_run.get() else "Merge"
        ttk.Button(foot, text=merge_text, command=self._review_merge).pack(side="right")
        ttk.Button(foot, text="Skip", command=self._skip).pack(side="right", padx=6)
        ttk.Button(foot, text="Finish", command=self._show_summary).pack(side="right", padx=(0, 18))

        hbar.pack(side="bottom", fill="x")
        canvas.pack(fill="both", expand=True)

        self.bind("<Return>", lambda e: self._review_merge())
        self.bind("<s>", lambda e: self._skip())
        self.bind("<Left>", lambda e: self._back())
        for k in range(1, min(len(files), 9) + 1):
            self.bind(f"<Key-{k}>", lambda e, k=k: self.keep_choice.set(k - 1))

    def _card(self, parent, i: int, path: Path, suggested: bool, sharpest: bool):
        m = self.res.meta[path]
        card = ttk.Frame(parent, padding=8, relief="solid", borderwidth=1)
        thumb = load_thumb(path)
        if thumb:
            self.thumbs.append(thumb)
            ttk.Label(card, image=thumb).pack()
        else:
            kind = "VIDEO" if m.kind == "video" else "no preview"
            tk.Label(card, text=kind, width=26, height=10, bg="#eee", fg="#777").pack()

        top = ttk.Frame(card)
        top.pack(anchor="w", pady=(6, 0))
        ttk.Radiobutton(top, text=f"{i + 1}. Keep this", variable=self.keep_choice, value=i).pack(side="left")
        if suggested:
            ttk.Label(top, text="  suggested", foreground="#2a7").pack(side="left")
        ttk.Label(card, text=self._rel(path), wraplength=THUMB, font=("Segoe UI", 9, "bold")).pack(anchor="w")

        sub = self.res.owner[path]
        lines = [f"Subfolder: {sub.name} (oldest item {fmt_date(self.res.ages[sub][0], False)})",
                 f"Size: {human_size(m.size)}"]
        if m.width:
            bars = m.picture_pixels and m.picture_pixels < m.width * m.height * 0.97
            lines.append(f"Resolution: {m.width}×{m.height}" + (" with black bars" if bars else "")
                         + ("  (sharpest)" if sharpest else ""))
        if m.duration:
            lines.append(f"Length: {human_secs(m.duration)}")
        lines.append(f"Taken: {fmt_date(m.taken)}")
        if m.camera:
            lines.append(f"Camera: {m.camera}")
        lines.append(f"Modified: {fmt_date(m.mtime)}")
        for line in lines:
            ttk.Label(card, text=line, foreground="#555", wraplength=THUMB).pack(anchor="w")

        btns = ttk.Frame(card)
        btns.pack(anchor="w", pady=(6, 0))
        ttk.Button(btns, text="Open", command=lambda: os.startfile(path)).pack(side="left")
        ttk.Button(btns, text="Show in folder",
                   command=lambda: subprocess.Popen(["explorer", "/select,", str(path)])).pack(side="left", padx=4)
        return card

    def _review_merge(self):
        files = self.shown
        self._merge(self.index, files, files[self.keep_choice.get()])
        self.index += 1
        self._show_group()

    def _skip(self):
        self.results[self.index] = ([f"skipped set {self.index + 1}"], 0, 0)
        self.index += 1
        self._show_group()

    def _back(self):
        # Only possible in dry run: real moves are final (undo them from the _duplicates folder).
        if self.index > 0 and self.dry_run.get():
            self.index -= 1
            while self.index > 0 and len(self.groups[self.index].files()) < 2:
                self.index -= 1
            self._show_group()

    # ---------- summary ----------

    def _show_summary(self):
        self._clear_body()
        dry = self.dry_run.get()
        verb = "Would move" if dry else "Moved"
        done = [self.results[i] for i in sorted(self.results)]
        moved = sum(r[1] for r in done)
        freed = sum(r[2] for r in done)
        log = [line for r in done for line in r[0]]
        ttk.Label(self.body, text=f"{verb} {moved} duplicates, {human_size(freed)}",
                  font=("Segoe UI", 13, "bold")).pack(anchor="w")
        if not dry:
            ttk.Label(self.body, text=f"They are in {self.res.root / TRASH_NAME}. "
                                      "Check them, then delete that folder yourself.").pack(anchor="w")
        else:
            ttk.Label(self.body, text="Dry run: nothing was moved. Untick Dry run and scan again to do it for real.").pack(anchor="w")
        box = tk.Text(self.body, wrap="none", height=20)
        box.insert("1.0", "\n".join(log) or "Nothing done.")
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, pady=8)


def selftest(out: Path) -> None:
    """Used by the build to check a packaged exe: opens and closes the window, then writes what's available."""
    try:
        import pillow_heif  # noqa: F401
        heif = True
    except ImportError:
        heif = False
    app = App()
    app.update()
    app.destroy()
    out.write_text(json.dumps({"version": VERSION, "pillow": core.Image is not None, "heif": heif,
                               "opencv": videomatch.available(), "icon": resource("icon.ico").exists()}),
                   encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        selftest(Path(sys.argv[2]))
    else:
        App().mainloop()
