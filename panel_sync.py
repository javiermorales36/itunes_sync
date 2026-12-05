
"""
Panel gráfico para sincronizar música y podcasts de iTunes con el reproductor.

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
    ALLOWED_EXT, ITUNES_XML, cleanup_played_podcasts, detect_targets,
    load_library, run_sync,
)
from ui_theme import APP_BACKGROUND, apply_app_theme

CONFIG_FILE = Path(__file__).with_name("panel_config.json")


def playlist_items_by_category(tracks: dict, playlists: list[dict]) -> dict[str, list[dict]]:
    categorized = {"music": [], "podcasts": []}
    for playlist in playlists:
        for category in categorized:
            is_podcast = category == "podcasts"
            items = [
                tid for tid in playlist["items"]
                if bool(tracks.get(tid, {}).get("is_podcast")) == is_podcast
            ]
            if items:
                categorized[category].append({**playlist, "items": items})
    return categorized


def rockbox_root_for_target(dest_base: Path | str) -> Path | None:
    if not isinstance(dest_base, Path):
        return None
    root = dest_base.parent
    return root if (root / ".rockbox").is_dir() else None


class SyncPanel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("iTunes -> Rockbox")
        self.geometry("1180x820")
        self.minsize(960, 680)

        self.log_queue: queue.Queue = queue.Queue()
        self.tracks: dict = {}
        self.playlists: list = []
        self.targets: list[tuple[str, Path | str]] = []
        self.dest_base: Path | str | None = None
        self.xml_path = ITUNES_XML
        self.selection_vars: dict[str, list[tuple[tk.BooleanVar, str, set, tk.Widget]]] = {
            "music": [], "podcasts": [],
        }
        self.filter_vars: dict[str, tk.StringVar] = {}
        self.category_frames: dict[str, ttk.Frame] = {}
        self.category_canvases: dict[str, tk.Canvas] = {}
        self.category_counts: dict[str, tk.StringVar] = {}
        self.category_tabs: dict[str, str] = {}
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
        apply_app_theme(self)
        self.configure(background=APP_BACKGROUND)

        root = ttk.Frame(self, padding=18, style="App.TFrame")
        root.pack(fill="both", expand=True)

        header = ttk.Frame(root, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))
        header_text = ttk.Frame(header, style="App.TFrame")
        header_text.pack(side="left", fill="x", expand=True)
        ttk.Label(header_text, text="Biblioteca de audio",
                  style="Title.TLabel").pack(anchor="w")
        ttk.Label(header_text, text="Organiza y sincroniza música y podcasts con tu reproductor.",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(2, 0))
        ttk.Button(header, text="Manual",
                   command=self._open_manual).pack(side="right", anchor="n")

        source = ttk.LabelFrame(root, text=" Conexión y biblioteca ",
                                padding=12, style="Card.TLabelframe")
        source.pack(fill="x", pady=(0, 12))
        source.columnconfigure(1, weight=1)

        ttk.Label(source, text="Reproductor", style="Muted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        self.target_var = tk.StringVar()
        self.target_box = ttk.Combobox(source, textvariable=self.target_var,
                                       state="readonly")
        self.target_box.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=4)
        self.target_box.bind("<<ComboboxSelected>>", lambda e: self._on_target())
        ttk.Button(source, text="Buscar reproductor",
                   command=self._rescan).grid(row=0, column=2, pady=4)

        ttk.Label(source, text="Biblioteca iTunes", style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        self.xml_var = tk.StringVar(value=str(self.xml_path))
        ttk.Entry(source, textvariable=self.xml_var).grid(
            row=1, column=1, sticky="ew", padx=(0, 8), pady=4)
        ttk.Button(source, text="Examinar...",
                   command=self._browse_xml).grid(row=1, column=2, pady=4)

        ttk.Label(source, text="Carpeta adicional", style="Muted.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=4)
        self.extra_var = tk.StringVar()
        ttk.Entry(source, textvariable=self.extra_var).grid(
            row=2, column=1, sticky="ew", padx=(0, 8), pady=4)
        extra_buttons = ttk.Frame(source)
        extra_buttons.grid(row=2, column=2, sticky="e", pady=4)
        ttk.Button(extra_buttons, text="Elegir...",
                   command=self._browse_extra).pack(side="left")
        ttk.Button(extra_buttons, text="Añadir / quitar",
                   command=self._toggle_extra_dir).pack(side="left", padx=(6, 0))

        workspace = ttk.Frame(root, style="App.TFrame")
        workspace.pack(fill="both", expand=True, pady=(0, 12))
        workspace.columnconfigure(0, weight=1)
        workspace.rowconfigure(0, weight=1)

        library = ttk.LabelFrame(workspace, text=" Selección de contenido ",
                                 padding=10, style="Card.TLabelframe")
        library.grid(row=0, column=0, sticky="nsew")

        self.notebook = ttk.Notebook(library)
        self.notebook.pack(fill="both", expand=True)
        self._create_category_tab(
            "music", "Música", "Selecciona listas o álbumes para sincronizar.")
        self._create_category_tab(
            "podcasts", "Podcasts", "Selecciona programas o listas de episodios.")

        sidebar = ttk.Frame(workspace, style="App.TFrame", width=260)
        sidebar.grid(row=0, column=1, sticky="ns", padx=(12, 0))
        sidebar.grid_propagate(False)

        opts = ttk.LabelFrame(sidebar, text=" Opciones ", padding=12,
                              style="Card.TLabelframe")
        opts.pack(fill="x")
        self.m3u_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Generar listas .m3u8",
                        variable=self.m3u_var).pack(anchor="w")
        ttk.Separator(opts).pack(fill="x", pady=10)
        ttk.Label(opts, text="Gestión de podcasts",
                  style="CardHeading.TLabel").pack(anchor="w", pady=(0, 6))
        ttk.Button(opts, text="Episodios escuchados...",
                   command=self._open_podcasts).pack(fill="x")
        ttk.Button(opts, text="Auto-sincronizar podcasts",
                   command=self._start_podcasts_auto).pack(fill="x", pady=(6, 0))
        ttk.Label(opts, text="En Rockbox limpia los escuchados; en móviles solo copia pendientes.",
                  wraplength=220, justify="left",
                  style="Muted.TLabel").pack(anchor="w", pady=(6, 0))

        actions = ttk.LabelFrame(sidebar, text=" Sincronización ", padding=12,
                                 style="Card.TLabelframe")
        actions.pack(fill="x", pady=(12, 0))
        self.progress = ttk.Progressbar(actions, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 8))
        self.dry_btn = ttk.Button(
            actions, text="Vista previa", command=lambda: self._start(dry=True))
        self.dry_btn.pack(fill="x", pady=3)
        self.sync_btn = ttk.Button(
            actions, text="Sincronizar ahora", style="Primary.TButton",
            command=lambda: self._start(dry=False))
        self.sync_btn.pack(fill="x", pady=(3, 0))

        logf = ttk.LabelFrame(root, text=" Actividad ", padding=8,
                              style="Card.TLabelframe")
        logf.pack(fill="x")
        self.log_text = tk.Text(logf, wrap="none", state="disabled",
                                font=("Consolas", 9), height=6,
                                background="#F8FAFC", foreground="#334155",
                                borderwidth=0, padx=8, pady=6)
        log_scroll = ttk.Scrollbar(logf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        status = ttk.Frame(root, padding=(2, 8, 2, 0), style="App.TFrame")
        status.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(status, textvariable=self.status_var,
                  style="Muted.TLabel").pack(side="left")

        self.bind_all("<MouseWheel>", self._scroll_active_list)

    def _open_manual(self):
        manual_path = Path(__file__).with_name("MANUAL.md")
        try:
            lines = manual_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            messagebox.showerror(
                "No se pudo abrir el manual",
                f"No se pudo leer {manual_path}:\n{exc}")
            return

        window = tk.Toplevel(self)
        window.title("Manual de iTunes y Rockbox")
        window.geometry("900x740")
        window.minsize(720, 560)
        window.transient(self)
        window.configure(background=APP_BACKGROUND)

        content = ttk.Frame(window, padding=14, style="App.TFrame")
        content.pack(fill="both", expand=True)
        reader = ttk.Frame(content, style="Card.TFrame")
        reader.pack(fill="both", expand=True)

        text = tk.Text(
            reader, wrap="word", state="normal", font=("Segoe UI", 10),
            background="#FFFFFF", foreground="#243247",
            borderwidth=0, padx=18, pady=14, spacing1=2, spacing3=3)
        scrollbar = ttk.Scrollbar(reader, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        text.tag_configure(
            "title", font=("Segoe UI", 18, "bold"), foreground="#172B4D",
            spacing1=8, spacing3=8)
        text.tag_configure(
            "heading", font=("Segoe UI", 12, "bold"), foreground="#1D4ED8",
            spacing1=12, spacing3=4)
        text.tag_configure("body", font=("Segoe UI", 10), lmargin1=4, lmargin2=4)
        text.tag_configure(
            "bullet", font=("Segoe UI", 10), lmargin1=18, lmargin2=34,
            foreground="#334155")
        text.tag_configure(
            "code", font=("Consolas", 9), lmargin1=14, lmargin2=14,
            foreground="#334155", background="#F1F5F9", spacing1=2, spacing3=2)

        in_code_block = False
        for line in lines:
            if line.startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block:
                text.insert("end", line + "\n", "code")
            elif line.startswith("# "):
                text.insert("end", line[2:] + "\n", "title")
            elif line.startswith("## "):
                text.insert("end", line[3:] + "\n", "heading")
            elif line.startswith("- "):
                text.insert("end", f"• {line[2:]}\n", "bullet")
            elif line:
                text.insert("end", line + "\n", "body")
            else:
                text.insert("end", "\n")

        text.configure(state="disabled")
        footer = ttk.Frame(content, style="App.TFrame")
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(footer, text="Cerrar",
                   command=window.destroy).pack(side="right")

    def _create_category_tab(self, category: str, title: str, description: str):
        tab = ttk.Frame(self.notebook, padding=10, style="Card.TFrame")
        self.notebook.add(tab, text=title)
        self.category_tabs[category] = str(tab)

        heading = ttk.Frame(tab, style="Card.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text=title, style="CardHeading.TLabel").pack(anchor="w")
        ttk.Label(heading, text=description,
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 8))

        toolbar = ttk.Frame(tab, style="Card.TFrame")
        toolbar.pack(fill="x", pady=(0, 8))
        filter_var = tk.StringVar()
        self.filter_vars[category] = filter_var
        ttk.Label(toolbar, text="Buscar", style="Muted.TLabel").pack(side="left")
        search = ttk.Entry(toolbar, textvariable=filter_var)
        search.pack(side="left", fill="x", expand=True, padx=(8, 12))
        search.bind("<KeyRelease>", lambda _e, c=category: self._apply_filter(c))
        ttk.Button(toolbar, text="Seleccionar visibles",
                   command=lambda c=category: self._set_category_items(
                       c, True, visible_only=True)).pack(side="left")
        ttk.Button(toolbar, text="Limpiar",
                   command=lambda c=category: self._set_category_items(c, False)
                   ).pack(side="left", padx=(6, 0))

        list_container = ttk.Frame(tab, style="Card.TFrame")
        list_container.pack(fill="both", expand=True)
        canvas = tk.Canvas(list_container, highlightthickness=0,
                           background="#FFFFFF", borderwidth=0)
        scroll = ttk.Scrollbar(list_container, orient="vertical",
                               command=canvas.yview)
        list_frame = ttk.Frame(canvas, style="Card.TFrame")
        window_id = canvas.create_window((0, 0), window=list_frame, anchor="nw")
        list_frame.bind(
            "<Configure>",
            lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")))
        canvas.bind(
            "<Configure>",
            lambda e, c=canvas, w=window_id: c.itemconfigure(w, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.category_frames[category] = list_frame
        self.category_canvases[category] = canvas
        self.category_counts[category] = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.category_counts[category],
                  style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def _scroll_active_list(self, event):
        selected_tab = self.notebook.select()
        category = next((name for name, tab in self.category_tabs.items()
                         if tab == selected_tab), None)
        if category is None:
            return
        canvas = self.category_canvases[category]
        frame_path = str(self.category_frames[category])
        widget_path = str(event.widget)
        if widget_path == str(canvas) or widget_path.startswith(frame_path):
            canvas.yview_scroll(int(-event.delta / 120), "units")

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
            self._log("No se detecto ningun reproductor Rockbox ni movil vinculado.")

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

    def _add_category_section(self, category: str, title: str,
                              entries: list[tuple[str, set]]):
        if not entries:
            return
        frame = self.category_frames[category]
        section = ttk.Frame(frame, style="Card.TFrame")
        section.pack(fill="x", expand=True)
        ttk.Label(section, text=title, style="Section.TLabel").pack(
            fill="x", padx=8, pady=(10, 4))
        for label, track_ids in entries:
            var = tk.BooleanVar(value=False)
            checkbox = ttk.Checkbutton(
                section, text=f"{label}  ·  {len(track_ids)}",
                variable=var)
            checkbox.pack(fill="x", anchor="w", padx=12, pady=2)
            self.selection_vars[category].append(
                (var, label, track_ids, checkbox))

    def _load(self):
        self.tracks, self.playlists = {}, []
        self._rescan()

        for category, frame in self.category_frames.items():
            for widget in frame.winfo_children():
                widget.destroy()
            self.selection_vars[category].clear()
            self.category_counts[category].set("Cargando biblioteca...")

        xml = Path(self.xml_var.get())
        if not xml.exists():
            self._log(f"No existe el XML: {xml}")
            for count in self.category_counts.values():
                count.set("No hay biblioteca cargada")
            return

        try:
            self.itunes_tracks, self.playlists = load_library(xml)
        except Exception as e:
            self._log(f"Error leyendo la biblioteca: {e}")
            for count in self.category_counts.values():
                count.set("No se pudo leer la biblioteca")
            return
        self.tracks = dict(self.itunes_tracks)
        self.tracks.update(self.extra_tracks)

        if self.dest_base is None:
            self._log("Sin destino detectado. Conecta el reproductor o el movil.")

        playlists = playlist_items_by_category(self.tracks, self.playlists)
        music_groups: dict[tuple[str, str], set] = {}
        podcast_groups: dict[str, set] = {}
        for track_id, track in self.tracks.items():
            if track.get("is_podcast"):
                show = track.get("album") or track.get("artist") or "Podcast sin título"
                podcast_groups.setdefault(show, set()).add(track_id)
            else:
                artist = track.get("artist") or "Artista desconocido"
                album = track.get("album") or "Álbum sin título"
                music_groups.setdefault((artist, album), set()).add(track_id)

        for category in ("music", "podcasts"):
            playlist_entries = []
            for playlist in playlists[category]:
                name = playlist.get("name", "Lista sin nombre")
                if playlist.get("master"):
                    name = f"{name} · biblioteca"
                playlist_entries.append((name, set(playlist["items"])))
            if playlist_entries:
                self._add_category_section(
                    category, "LISTAS DE ITUNES", playlist_entries)

        music_entries = [
            (f"{artist}  —  {album}", tids)
            for (artist, album), tids in sorted(
                music_groups.items(), key=lambda item: (
                    item[0][0].casefold(), item[0][1].casefold()))
        ]
        podcast_entries = [
            (show, tids)
            for show, tids in sorted(
                podcast_groups.items(), key=lambda item: item[0].casefold())
        ]
        self._add_category_section("music", "ARTISTAS Y ÁLBUMES", music_entries)
        self._add_category_section("podcasts", "PROGRAMAS", podcast_entries)

        for category in ("music", "podcasts"):
            self._apply_filter(category)
            count = len({
                track_id
                for _, _, track_ids, _ in self.selection_vars[category]
                for track_id in track_ids
            })
            group_count = len(music_groups) if category == "music" else len(podcast_groups)
            playlist_count = len(playlists[category])
            noun = "álbumes" if category == "music" else "programas"
            self.category_counts[category].set(
                f"{group_count} {noun} · {playlist_count} listas · {count} pistas")

        self._log(
            f"Cargadas {len(self.tracks)} pistas y {len(self.playlists)} listas desde {xml}")
        self._log(f"Destino: {self.target_var.get() or 'ninguno'} -> {self.dest_base}")

    def _apply_filter(self, category: str):
        query = self.filter_vars[category].get().strip().casefold()
        for _, label, _, checkbox in self.selection_vars[category]:
            if not query or query in label.casefold():
                checkbox.pack(fill="x", anchor="w", padx=12, pady=2)
            else:
                checkbox.pack_forget()

    def _set_category_items(self, category: str, value: bool,
                            visible_only: bool = False):
        query = self.filter_vars[category].get().strip().casefold()
        for variable, label, _, _ in self.selection_vars[category]:
            if not visible_only or not query or query in label.casefold():
                variable.set(value)

    def _selected_ids(self) -> set | None:
        wanted = set()
        for entries in self.selection_vars.values():
            for variable, _, track_ids, _ in entries:
                if variable.get():
                    wanted.update(track_ids)
        return wanted or None

    def _start_podcasts_auto(self):
        """Sync estilo iPod: copia episodios no escuchados al reproductor
        y borra del disco los que iTunes ya marca como reproducidos."""
        if self.dest_base is None:
            messagebox.showwarning("Sin destino",
                                   "Conecta el reproductor y pulsa 'Buscar destinos'.")
            return
        def _oidio(t):
            return t.get("played") or t.get("play_count", 0) > 0
        podcasts = {tid: t for tid, t in self.tracks.items() if t.get("is_podcast")}
        unplayed = {tid for tid, t in podcasts.items() if not _oidio(t)}
        played_titles = {t["name"] for t in podcasts.values() if _oidio(t)}
        self._log(f"\n=== PODCAST AUTO-SYNC -> {self.dest_base} ===")
        self._log(f"  {len(unplayed)} episodios por copiar | "
                  f"{len(played_titles)} ya escuchados en iTunes")
        if not unplayed and not played_titles:
            self._log("Nada que hacer.")
            return
        rockbox_root = rockbox_root_for_target(self.dest_base)
        cleanup_played = rockbox_root is not None and bool(played_titles)
        if cleanup_played and not messagebox.askyesno(
                "Auto-sincronización de podcasts",
                f"Se copiarán {len(unplayed)} episodios pendientes y se eliminarán "
                f"de Podcasts del Surfans los que iTunes marque como escuchados "
                f"({len(played_titles)} títulos). No se tocarán música ni móviles. "
                "¿Continuar?"):
            return

        for b in (self.dry_btn, self.sync_btn):
            b.configure(state="disabled")
        self.progress.start(12)
        dest_base = self.dest_base

        def worker():
            try:
                if unplayed:
                    stats = run_sync(self.tracks, self.playlists, unplayed,
                                     dest_base, dry_run=False, write_m3u=False,
                                     log=self._log)
                    self._log(f"Sync: {stats['copied']} copiadas, "
                              f"{stats['skipped_dup']} ya existian, "
                              f"{stats['missing']} sin archivo")
                if cleanup_played and rockbox_root is not None:
                    n = cleanup_played_podcasts(rockbox_root, played_titles,
                                                 log=self._log)
                    self._log(f"Limpieza: {n} archivos escuchados borrados "
                              f"del Surfans")
                elif played_titles:
                    self._log(
                        "Limpieza omitida: los episodios reproducidos no se borran "
                        "de destinos móviles.")
                self.after(0, lambda: self.status_var.set("Podcast sync listo"))
            except Exception as e:
                self._log(f"ERROR: {e}")
            finally:
                self.after(0, self._finish)

        threading.Thread(target=worker, daemon=True).start()

    def _open_podcasts(self):
        try:
            from marcar_escuchados import open_panel
        except Exception as e:
            messagebox.showerror("Podcasts", f"No se pudo cargar el panel: {e}")
            return
        open_panel(self)

    def _start(self, dry: bool):
        if self.dest_base is None:
            messagebox.showwarning("Sin destino",
                                   "No se detecto ningun destino. Conecta el reproductor "
                                   "o el movil y pulsa 'Buscar destinos'.")
            return
        wanted = self._selected_ids()
        if wanted is None:
            messagebox.showinfo(
                "Nada seleccionado",
                "Selecciona una lista, un álbum o un programa para sincronizar.")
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
