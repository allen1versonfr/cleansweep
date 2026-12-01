"""One scan and the decisions made on it, independent of any UI."""

import threading
import traceback
from pathlib import Path

import core
from cache import Cache
import recycle
from core import Group, ScanResult


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "idle"        # idle, scanning, done, error
        self.stage = ""
        self.done = self.total = 0
        self.error = ""
        self.res: ScanResult | None = None
        self.groups: list[Group] = []
        self.dry_run = True
        self.remover = core.remove_copy  # (root, path) -> "recycled" or "moved"; tests swap in a stand-in
        # group index -> {"action": "merged" | "skipped", "lines": [...], "moved": n, "freed": bytes}
        self.results: dict[int, dict] = {}

    # ---------- scanning ----------

    def start_scan(self, root: Path, all_files: bool, similar: bool, on_error=None, cache_path: Path | None = None) -> None:
        with self.lock:
            if self.state == "scanning":
                return
            self.state, self.stage, self.done, self.total, self.error = "scanning", "Listing files", 0, 0, ""
            self.res, self.groups, self.results = None, [], {}

        def progress(stage, done, total):
            self.stage, self.done, self.total = stage, done, total

        def work():
            store = None
            try:
                if cache_path is not None:
                    try:
                        store = Cache(cache_path)
                    except Exception:
                        store = None  # no cache this time: the scan still works, just slower
                res = core.scan(root, all_files, similar, progress, store)
                cross = lambda g: len({res.owner[m[0]] for m in g.members}) > 1  # noqa: E731
                saving = lambda g: sum(res.meta[m[0]].size for m in g.members[1:])  # noqa: E731
                # Identical files first (cross-folder, then same folder), then look-alikes; biggest savings first.
                groups = sorted(res.groups, key=lambda g: (g.kind != "exact", not cross(g), -saving(g)))
                with self.lock:
                    self.res, self.groups, self.state = res, groups, "done"
            except Exception as e:
                if on_error:
                    on_error(traceback.format_exc())
                with self.lock:
                    self.state, self.error = "error", f"{type(e).__name__}: {e}"
            finally:
                if store is not None:
                    try:
                        store.close()
                    except Exception:
                        pass

        threading.Thread(target=work, daemon=True).start()

    def status(self) -> dict:
        return {"state": self.state, "stage": self.stage, "done": self.done, "total": self.total, "error": self.error}

    # ---------- reading ----------

    def rel(self, p: Path) -> str:
        return str(p.relative_to(self.res.root))

    def savings(self, g: Group) -> int:
        return sum(self.res.meta[f].size for f in g.files()[1:])

    def overview(self) -> dict:
        res = self.res
        sets = []
        for i, g in enumerate(self.groups):
            files = g.files()
            subs = sorted({res.owner[p] for p in files}, key=lambda s: res.ages[s])
            sets.append({"index": i, "kind": g.kind, "media": res.meta[g.members[0][0]].kind, "count": len(files),
                         "first": files[0].name if files else "", "subs": [core.folder_name(res.root, s) for s in subs], "savings": self.savings(g),
                         "result": self.results.get(i, {}).get("action"), "live": len(files) >= 2})
        exact = [g for g in self.groups if g.kind == "exact"]
        return {"root": str(res.root), "files": len(res.owner), "folders": len(res.ages), "sets": sets,
                "exact_sets": len(exact), "similar_sets": len(self.groups) - len(exact),
                "exact_copies": sum(len(g.files()) - 1 for g in exact),
                "exact_bytes": sum(self.savings(g) for g in exact)}

    def group(self, i: int) -> dict:
        res = self.res
        g = self.groups[i]
        files = g.files()
        keep = res.suggested(files, g.kind) if len(files) >= 2 else (files[0] if files else None)
        px = [res.meta[p].pixels for p in files]
        unique_best = bool(px) and px.count(max(px)) == 1
        subs = {res.owner[p] for p in files}
        # The main folder never counts as the oldest: its loose files are only kept when no subfolder has a copy.
        oldest = min(subs, key=lambda s: (s == res.root, res.ages[s])) if len(subs) > 1 else None
        out = []
        for p in files:
            m = res.meta[p]
            sub = res.owner[p]
            rel = self.rel(p)
            out.append({
                "path": str(p), "rel": rel, "name": p.name,
                "sub": core.folder_name(res.root, sub), "inner": rel if sub == res.root else rel[len(sub.name) + 1:],
                "sub_date": res.ages[sub][0], "oldest_sub": sub == oldest,
                "kind": m.kind, "size": m.size, "width": m.width, "height": m.height,
                "bars": bool(m.shown is None and m.picture_pixels and m.width and m.height  # a crop's edge isn't a frame
                             and m.picture_pixels < m.width * m.height * 0.97),
                "cropped": m.shown is not None,
                "duration": m.duration, "taken": m.taken, "camera": m.camera, "mtime": m.mtime,
                "suggested": p == keep,
                "sharpest": g.kind == "similar" and unique_best and m.pixels == max(px),
            })
        return {"index": i, "kind": g.kind, "note": core.describe(g, res, files) if files else "",
                "files": out, "result": self.results.get(i)}

    # ---------- deciding ----------

    def merge(self, i: int, keep: str) -> dict:
        g = self.groups[i]
        files = g.files()
        keep_p = Path(keep)
        if keep_p not in files:
            raise ValueError("That file is no longer in this set.")
        lines, moved, freed, recycled = [], 0, 0, 0
        # Dates first, while the other copies are still in place: the kept copy gets the earliest modified date,
        # and a date taken from another copy if it has none.
        others = [p for p in files if p != keep_p and p.exists()]
        plan = core.plan_dates(keep_p, others, self.res.meta)
        lines += self._date_lines(keep_p, plan)
        for p in files:
            if p == keep_p or not p.exists():
                continue
            freed += self.res.meta[p].size
            if self.dry_run:
                how = "recycled" if recycle.can_recycle(p) else "moved"
                where = ("would go to the Recycle Bin" if how == "recycled" else
                         f"would go to {core.TRASH_NAME} (this drive has no Recycle Bin)")
            else:
                how = self.remover(self.res.root, p)
                where = ("sent to the Recycle Bin" if how == "recycled" else
                         f"moved to {core.TRASH_NAME} (this drive has no Recycle Bin)")
            recycled += how == "recycled"
            moved += 1
            lines.append(f"{self.rel(p)} {where}  (kept {self.rel(keep_p)})")
        self.results[i] = {"action": "merged", "lines": lines, "moved": moved, "freed": freed, "dry": self.dry_run,
                           "keep": str(keep_p), "recycled": recycled}
        return self.results[i]

    def _date_lines(self, keep: Path, plan: dict) -> list[str]:
        if not plan["taken"] and plan["mtime"] is None:
            return []
        if self.dry_run:
            out = []
            if plan["taken"]:
                how = ("would add it" if keep.suffix.lower() in (".jpg", ".jpeg") else
                       "would set its modified date to it (this format can't take a date taken)")
                out.append(f"{self.rel(keep)} has no date taken: {how}, {core._when(plan['taken'])}, "
                           f"from {self.rel(plan['taken_from'])}")
            if plan["mtime"] is not None:
                out.append(f"would set {self.rel(keep)}'s modified date to {core._when(plan['mtime'])}, the earliest of its copies")
            return out
        done = core.apply_dates(keep, plan, self.res.meta[keep])
        out = []
        if plan["taken"]:
            out.append(f"added date taken {core._when(plan['taken'])} to {self.rel(keep)}, from {self.rel(plan['taken_from'])}"
                       if done["taken"] else
                       f"{self.rel(keep)} can't take a date taken; its modified date is set to it instead")
        if plan["mtime"] is not None:
            out.append(f"set {self.rel(keep)}'s modified date to {core._when(plan['mtime'])}, the earliest of its copies")
        return out

    def skip(self, i: int) -> None:
        self.results[i] = {"action": "skipped", "lines": [f"skipped set {i + 1}"], "moved": 0, "freed": 0,
                           "dry": self.dry_run}

    def merge_all_exact(self) -> None:
        for i, g in enumerate(self.groups):
            files = g.files()
            if g.kind == "exact" and len(files) >= 2 and i not in self.results:
                self.merge(i, str(files[0]))

    def summary(self) -> dict:
        done = [self.results[i] for i in sorted(self.results)]
        return {"moved": sum(r["moved"] for r in done), "freed": sum(r["freed"] for r in done),
                "recycled": sum(r.get("recycled", 0) for r in done),
                "merged": sum(r["action"] == "merged" for r in done), "skipped": sum(r["action"] == "skipped" for r in done),
                "lines": [line for r in done for line in r["lines"]], "dry": self.dry_run,
                "trash": str(self.res.root / core.TRASH_NAME) if self.res else "",
                "trash_exists": bool(self.res and (self.res.root / core.TRASH_NAME).exists())}
