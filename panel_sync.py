
"""
Panel grafico para elegir que sincronizar de iTunes al reproductor mp4.

    python panel_sync.py
"""

import json
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from sync_itunes_to_wolfang import (
    ALLOWED_EXT, ITUNES_XML, detect_targets, load_library, run_sync,
)

CONFIG_FILE = Path(__file__).with_name("panel_config.json")


class SyncPanel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("iTunes -> mp4")
        self.geometry("860x640")
        self.minsize(700, 500)

        self.log_queue: queue.Queue = queue.Queue()
        self.tracks: dict = {}
        self.playlists: list = []
        self.targets: list[tuple[str, Path | str]] = []
        self.dest_base: Path | str | None = None
        self.xml_path = ITUNES_XML
        self.check_vars: list[tuple[tk.BooleanVar, dict | set | None]] = []
        self.album_vars: list[tuple[tk.BooleanVar, str, set, tk.Widget]] = []
        self.filter_var = tk.StringVar()
        self.itunes_tracks: dict = {}
        self.extra_tracks: dict = {}
        self.extra_dirs: list[str] = self._load_config()
        self.extra_id = 1_000_000  # ids sinteticos para pistas de carpetas

        self._rescan_extra()
        self._build_ui()
        self._load()
        self.after(100, self._drain_log)

    # --------------------------- UI ---------------------------

    def _build_ui(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")

        ttk.Label(top, text="Destino:").grid(row=0, column=0, sticky="w")
        self.target_var = tk.StringVar()
        self.target_box = ttk.Combobox(top, textvariable=self.target_var,
                                       state="readonly", width=60)
        self.target_box.grid(row=0, column=1, sticky="we", padx=(4, 4))
        self.target_box.bind("<<ComboboxSelected>>", lambda e: self._on_target())
        ttk.Button(top, text="Buscar destinos", command=self._rescan).grid(
            row=0, column=2)

        ttk.Label(top, text="Biblioteca iTunes:").grid(row=1, column=0, sticky="w")
        self.xml_var = tk.StringVar(value=str(self.xml_path))
        ttk.Entry(top, textvariable=self.xml_var, width=70).grid(
            row=1, column=1, sticky="we", padx=(4, 4))
        ttk.Button(top, text="Examinar...", command=self._browse_xml).grid(
            row=1, column=2)

        top.columnconfigure(1, weight=1)

        mid = ttk.Frame(self, padding=(8, 0))
        mid.pack(fill="both", expand=True)

        left = ttk.LabelFrame(mid, text=" Que sincronizar ", padding=6)
        left.pack(side="left", fill="both", expand=True)

        extra = ttk.Frame(left)
        extra.pack(fill="x", pady=(0, 4))
        ttk.Label(extra, text="Carpeta extra:").pack(side="left")
        self.extra_var = tk.StringVar()
        ttk.Entry(extra, textvariable=self.extra_var, width=45).pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(extra, text="Examinar", command=self._browse_extra).pack(side="left")
        ttk.Button(extra, text="Añadir/Quitar", command=self._toggle_extra_dir).pack(
            side="left", padx=(4, 0))

        canvas = tk.Canvas(left, highlightthickness=0)
        scroll = ttk.Scrollbar(left, orient="vertical", command=canvas.yview)
        self.list_frame = ttk.Frame(canvas)
        self.list_frame.bind(
            "<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        filt = ttk.Frame(left)
        filt.pack(fill="x", pady=(4, 0))
        ttk.Label(filt, text="Filtrar:").pack(side="left")
        fe = ttk.Entry(filt, textvariable=self.filter_var)
        fe.pack(side="left", fill="x", expand=True, padx=4)
        fe.bind("<KeyRelease>", lambda e: self._apply_filter())
        ttk.Button(filt, text="Todo", command=lambda: self._set_all_albums(True)
                   ).pack(side="left")
        ttk.Button(filt, text="Nada", command=lambda: self._set_all_albums(False)
                   ).pack(side="left", padx=(2, 0))

        right = ttk.Frame(mid, padding=(8, 0))
        right.pack(side="right", fill="both")

        opts = ttk.LabelFrame(right, text=" Opciones ", padding=8)
        opts.pack(fill="x")
        self.m3u_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Generar listas .m3u8",
                        variable=self.m3u_var).pack(anchor="w")
        self.all_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Incluir 'Toda la biblioteca'",
                        variable=self.all_var).pack(anchor="w")

        self.progress = ttk.Progressbar(right, mode="indeterminate", length=220)
        self.progress.pack(fill="x", pady=8)

        btns = ttk.Frame(right)
        btns.pack(fill="x")
        self.dry_btn = ttk.Button(btns, text="Vista previa", command=lambda: self._start(dry=True))
        self.dry_btn.pack(fill="x", pady=2)
        self.sync_btn = ttk.Button(btns, text="SINCRONIZAR", command=lambda: self._start(dry=False))
        self.sync_btn.pack(fill="x", pady=2)

        logf = ttk.LabelFrame(self, text=" Registro ", padding=4)
        logf.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.log_text = tk.Text(logf, wrap="none", state="disabled",
                                font=("Consolas", 9))
        log_scroll = ttk.Scrollbar(logf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        status = ttk.Frame(self, padding=(8, 0, 8, 6))
        status.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(status, textvariable=self.status_var, foreground="#555").pack(side="left")

    # ------------------------- Logica -------------------------

    def _log(self, msg: str):
        self.log_queue.put(msg)

    def _drain_log(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", msg + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain_log)

    def _browse_xml(self):
        p = filedialog.askopenfilename(
            title="iTunes Music Library.xml",
            filetypes=[("XML de iTunes", "*.xml"), ("Todos", "*.*")],
            initialdir=str(self.xml_path.parent),
        )
        if p:
            self.xml_var.set(p)
            self._load()

    def _rescan(self):
        self.targets = detect_targets()
        labels = [label for label, _ in self.targets]
        self.target_box.configure(values=labels)
        if labels:
            non_usb = [l for l in labels if not l.startswith("USB")]
            self.target_var.set(non_usb[0] if non_usb else labels[0])
            self._on_target()
        else:
            self.dest_base = None
            self._log("No se detecto ningun destino (Wolfang USB ni movil vinculado).")

    def _on_target(self):
        label = self.target_var.get()
        self.dest_base = next((p for l, p in self.targets if l == label), None)
        if isinstance(self.dest_base, str) and self.dest_base.startswith("adb:"):
            self._log(f"Destino ADB: {label} -> {self.dest_base}")
        else:
            self._log(f"Destino: {label} -> {self.dest_base}")

    def _load_config(self) -> list[str]:
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save_config(self):
        try:
            CONFIG_FILE.write_text(
                json.dumps(self.extra_dirs, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception as e:
            self._log(f"No se pudo guardar config: {e}")

    def _browse_extra(self):
        d = filedialog.askdirectory(title="Carpeta con audio (FLAC, MP3, WAV...)")
        if d:
            self.extra_var.set(d)

    def _scan_extra_dir(self, root: Path) -> dict:
        """Escanea una carpeta y devuelve pistas sinteticas listas para run_sync."""
        out = {}
        if not root.is_dir():
            return out
        for f in sorted(root.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in ALLOWED_EXT:
                continue
            rel = f.relative_to(root)
            parts = rel.parts[:-1]
            artist = parts[0] if parts else "Desconocido"
            album = parts[-1] if len(parts) > 1 else (parts[0] if parts else root.name)
            tid = self.extra_id
            self.extra_id += 1
            out[tid] = {
                "path": f, "name": f.stem, "artist": artist, "album": album,
                "kind": "", "track_number": 0,
            }
        return out

    def _toggle_extra_dir(self):
        d = self.extra_var.get().strip()
        if not d:
            self._log("Escribe una ruta de carpeta")
            return
        if d in self.extra_dirs:
            self.extra_dirs.remove(d)
            self._log(f"Carpeta extra quitada: {d}")
        else:
            self.extra_dirs.append(d)
            self._log(f"Carpeta extra añadida: {d}")
        self._save_config()
        self._log(f"Rescaneando carpetas extra ({len(self.extra_dirs)} total)...")
        self._rescan_extra()
        self._log(f"Extra tracks encontrados: {len(self.extra_tracks)}")
        self._load()

    def _rescan_extra(self):
        self.extra_tracks = {}
        self.extra_id = 1_000_000
        for ed in self.extra_dirs:
            found = self._scan_extra_dir(Path(ed))
            self._log(f"Carpeta extra {ed}: {len(found)} pistas")
            self.extra_tracks.update(found)

    def _load(self):
        self.tracks, self.playlists = {}, []
        self._rescan()

        for w in self.list_frame.winfo_children():
            w.destroy()
        self.check_vars.clear()

        xml = Path(self.xml_var.get())
        if not xml.exists():
            self._log(f"No existe el XML: {xml}")
            return

        try:
            self.itunes_tracks, self.playlists = load_library(xml)
        except Exception as e:
            self._log(f"Error leyendo la biblioteca: {e}")
            return
        self.tracks = dict(self.itunes_tracks)
        self.tracks.update(self.extra_tracks)

        if self.dest_base is None:
            self._log("Sin destino detectado. Conecta el Wolfang o el movil.")

        # Opcion "toda la biblioteca"
        if self.all_var.get():
            var = tk.BooleanVar(value=True)
            ttk.Checkbutton(
                self.list_frame,
                text=f"TODAS LAS PISTAS  ({len(self.tracks)})",
                variable=var,
            ).pack(anchor="w", padx=4, pady=2)
            self.check_vars.append((var, None))  # None = todas

        ttk.Label(self.list_frame, text="— Listas de iTunes —",
                  font=("", 9, "bold")).pack(anchor="w", padx=4, pady=(8, 0))
        for pl in self.playlists:
            n = len(pl["items"])
            if pl.get("master"):
                label = f"{pl['name']}  (biblioteca completa, {n})"
            else:
                label = f"{pl['name']}  ({n} pistas)"
            var = tk.BooleanVar(value=False)
            ttk.Checkbutton(self.list_frame, text=label, variable=var).pack(
                anchor="w", padx=4, pady=1)
            self.check_vars.append((var, pl))

        # Series / programas agrupados por album (los podcasts aparecen aqui)
        albums: dict[str, set] = {}
        for tid, t in self.tracks.items():
            albums.setdefault(t["album"], set()).add(tid)
        self.album_vars.clear()
        ttk.Label(self.list_frame, text="— Series / programas (por album) —",
                  font=("", 9, "bold")).pack(anchor="w", padx=4, pady=(8, 0))
        for album in sorted(albums, key=lambda a: (-len(albums[a]), a)):
            tids = albums[album]
            var = tk.BooleanVar(value=False)
            cb = ttk.Checkbutton(
                self.list_frame,
                text=f"{album}  ({len(tids)})",
                variable=var,
            )
            self.album_vars.append((var, album, tids, cb))

        self._apply_filter()

        self._log(f"Cargadas {len(self.tracks)} pistas y {len(self.playlists)} listas desde {xml}")
        self._log(f"Destino: {self.target_var.get() or 'ninguno'} -> {self.dest_base}")

    def _apply_filter(self):
        q = self.filter_var.get().strip().lower()
        for var, album, tids, cb in self.album_vars:
            if not q or q in album.lower():
                cb.pack(anchor="w", padx=4, pady=1)
            else:
                cb.pack_forget()

    def _set_all_albums(self, value: bool):
        for var, album, tids, cb in self.album_vars:
            var.set(value)

    def _selected_ids(self) -> set | None:
        """TrackIDs a sincronizar, o None si no hay nada marcado."""
        wanted: set = set()
        for var, pl in self.check_vars:
            if not var.get():
                continue
            if pl is None:
                return set(self.tracks)  # "todas"
            wanted.update(pl["items"])
        for var, album, tids, cb in self.album_vars:
            if var.get():
                wanted.update(tids)
        return wanted or None

    def _start(self, dry: bool):
        if self.dest_base is None:
            messagebox.showwarning("Sin destino",
                                   "No se detecto ningun destino. Conecta el Wolfang "
                                   "o el movil y pulsa 'Buscar destinos'.")
            return
        wanted = self._selected_ids()
        if wanted is None:
            messagebox.showinfo("Nada seleccionado", "Marca al menos una lista.")
            return

        dest_base = self.dest_base
        for b in (self.dry_btn, self.sync_btn):
            b.configure(state="disabled")
        self.progress.start(12)
        self._log(f"\n=== {'Vista previa' if dry else 'SINCRONIZACION'} "
                  f"-> {dest_base} ({len(wanted)} pistas) ===")

        def worker():
            try:
                stats = run_sync(
                    self.tracks, self.playlists, wanted, dest_base,
                    dry_run=dry, write_m3u=self.m3u_var.get(),
                    log=self._log,
                )
                self.after(0, lambda: self.status_var.set(
                    f"Listo: {stats['copied']} copiadas, "
                    f"{stats['skipped_dup']} ya existian, "
                    f"{stats['missing']} sin archivo"))
            except Exception as e:
                self._log(f"ERROR: {e}")
            finally:
                self.after(0, self._finish)

        threading.Thread(target=worker, daemon=True).start()

    def _finish(self):
        self.progress.stop()
        self.dry_btn.configure(state="normal")
        self.sync_btn.configure(state="normal")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    SyncPanel().mainloop()
