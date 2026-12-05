# -*- coding: utf-8 -*-
"""
Marca episodios de podcast como "escuchados" en iTunes.

Como el reproductor no sincroniza su historial de reproduccion con iTunes,
el marcado es manual/asistido: seleccionas lo que oiste y el script
actualiza PlayedCount en la biblioteca de iTunes via COM. Si tu iTunes esta configurado
para "conservar solo los no escuchados", el borra el episodio descargado.

Opcion extra: borrar del reproductor los archivos que coincidan con los episodios
marcados (por similitud de titulo).

    python marcar_escuchados.py
"""

import datetime
import queue
import re
import sys
import threading
import unicodedata
import tkinter as tk
import win32com.client
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from sync_itunes_to_wolfang import podcast_dir_for
from ui_theme import APP_BACKGROUND, apply_app_theme

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".wma"}
REGISTRO_FILE = Path(__file__).with_name("escuchados_registro.log")


def registrar(show: str, name: str, metodo: str):
    """Anade una linea al registro de episodios marcados."""
    try:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with REGISTRO_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{ts} | {metodo} | {show} | {name}\n")
    except OSError:
        pass


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def title_matches_file(file_stem: str, episode_title: str) -> bool:
    filename = norm(file_stem)
    title = norm(episode_title)
    if not filename or not title:
        return False
    if filename == title:
        return True
    return (
        len(filename) >= 24 and title.startswith(filename + " ")
    ) or (
        len(title) >= 24 and filename.startswith(title + " ")
    )


def episode_identity(track) -> tuple[str, str]:
    show = str(getattr(track, "Album", "") or getattr(track, "Artist", ""))
    name = str(getattr(track, "Name", ""))
    return show, name


def played_count(track) -> int:
    return int(track.PlayedCount or 0)


def set_episode_played(track, played: bool):
    count = played_count(track)
    if played and count == 0:
        track.PlayedCount = 1
    elif not played and count:
        track.PlayedCount = 0


def load_rockbox_played(path: Path) -> list[dict[str, str | int]]:
    """Lee reproducciones exportadas por Rockbox, limitadas a Podcasts/."""
    content = path.read_text(encoding="utf-8-sig", errors="replace")
    records = []
    tag_pattern = re.compile(r'([A-Za-z0-9_]+)="((?:\\.|[^"\\])*)"')

    def unescape(match):
        return "\n" if match.group(1) == "n" else match.group(1)

    for line_number, line in enumerate(content.splitlines(), start=1):
        if not line or line.startswith("#"):
            continue
        fields = {
            key.casefold(): re.sub(r"\\(.)", unescape, value)
            for key, value in tag_pattern.findall(line)
        }
        filename = fields.get("filename", "").replace("\\", "/")
        if not filename:
            continue
        filename = re.sub(r"^[A-Za-z]:", "", filename)
        parts = [part for part in filename.split("/") if part not in ("", ".")]
        podcast_index = next(
            (index for index, part in enumerate(parts[:-1])
             if part.casefold() in {"podcast", "podcasts"}),
            None)
        if podcast_index is None:
            continue
        try:
            plays = int(fields.get("playcount", "0") or 0)
        except ValueError as exc:
            raise ValueError(
                f"Playcount inválido en {path}, línea {line_number}") from exc
        if plays <= 0:
            continue

        title = fields.get("title", "") or Path(filename).stem
        album = fields.get("album", "")
        artist = fields.get("artist", "")
        path_show = (parts[podcast_index + 1]
                     if podcast_index + 1 < len(parts) - 1 else "")
        records.append({
            "filename": filename,
            "title": title,
            "album": album,
            "artist": artist,
            "path_show": path_show,
            "playcount": plays,
        })
    return records


def match_rockbox_records(
        rockbox_records: list[dict[str, str | int]],
        episodes: list[dict]) -> dict[tuple[str, str], list[dict[str, str | int]]]:
    """Relaciona el historial con episodios de iTunes sin emparejar títulos ambiguos."""
    by_pair: dict[tuple[str, str], list[tuple[str, str]]] = {}
    by_title: dict[str, list[tuple[str, str]]] = {}
    for episode in episodes:
        key = episode["key"]
        pair = (norm(episode["show"]), norm(episode["name"]))
        by_pair.setdefault(pair, []).append(key)
        by_title.setdefault(pair[1], []).append(key)

    matches: dict[tuple[str, str], list[dict[str, str | int]]] = {}
    for record in rockbox_records:
        title_candidates = {
            norm(str(record["title"])),
            norm(Path(str(record["filename"])).stem),
        }
        show_candidates = {
            norm(str(record[field]))
            for field in ("album", "artist", "path_show")
            if record[field]
        }
        pair_matches = set()
        for title in title_candidates - {""}:
            for show in show_candidates - {""}:
                candidates = by_pair.get((show, title), [])
                if len(candidates) == 1:
                    pair_matches.add(candidates[0])
        if len(pair_matches) == 1:
            key = pair_matches.pop()
        elif pair_matches:
            continue
        else:
            title_matches = {
                candidates[0]
                for title in title_candidates - {""}
                if len(candidates := by_title.get(title, [])) == 1
            }
            if len(title_matches) != 1:
                continue
            key = title_matches.pop()
        matches.setdefault(key, []).append(record)
    return matches


def match_rockbox_episodes(
        rockbox_records: list[dict[str, str | int]],
        episodes: list[dict]) -> set[tuple[str, str]]:
    return set(match_rockbox_records(rockbox_records, episodes))


def rockbox_record_path(device_root: Path, filename: str) -> Path | None:
    normalized = re.sub(r"^[A-Za-z]:", "", filename.replace("\\", "/"))
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if ".." in parts:
        return None
    podcast_index = next(
        (index for index, part in enumerate(parts[:-1])
         if part.casefold() in {"podcast", "podcasts"}),
        None)
    if podcast_index is None:
        return None

    relative = Path(*parts[podcast_index:])
    podcasts_dir = podcast_dir_for(device_root).resolve()
    candidate = (device_root / relative).resolve()
    try:
        candidate.relative_to(podcasts_dir)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def podcast_file_matches_episode(
        path: Path, podcasts_dir: Path, show: str, title: str) -> bool:
    if not title_matches_file(path.stem, title) or not norm(show):
        return False
    try:
        relative = path.relative_to(podcasts_dir)
    except ValueError:
        return False
    folder_names = {norm(part) for part in relative.parts[:-1]}
    return norm(show) in folder_names


def detect_player_root() -> Path | None:
    """Devuelve la raiz de la unidad que tiene Rockbox instalado."""
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:/")
        if root.exists() and (root / ".rockbox").is_dir():
            return root
    return None


def podcast_tracks(it) -> list:
    """Devuelve los tracks de podcast de iTunes. Los episodios viven en la
    playlist 'Podcasts' de la fuente Biblioteca, no en la biblioteca principal."""
    out, seen = [], set()
    for si in range(1, it.Sources.Count + 1):
        try:
            src = it.Sources.Item(si)
            pls = src.Playlists
        except Exception:
            continue
        # Prioridad: la playlist llamada "Podcasts"; si no, todas las playlists
        named = []
        for pi in range(1, pls.Count + 1):
            try:
                nm = str(pls.Item(pi).Name or "")
                if "podcast" in nm.lower():
                    named.append(pls.Item(pi))
            except Exception:
                continue
        targets = named if named else [pls.Item(pi) for pi in range(1, pls.Count + 1)]
        for pl in targets:
            try:
                tracks = pl.Tracks
            except Exception:
                continue
            for i in range(1, tracks.Count + 1):
                try:
                    t = tracks.Item(i)
                    if not getattr(t, "Podcast", False):
                        continue
                except Exception:
                    continue
                key = episode_identity(t)
                if key in seen:
                    continue
                seen.add(key)
                out.append(t)
    return out


def get_episodes(it) -> list[dict]:
    """Recorre las fuentes de iTunes y devuelve los episodios de podcast."""
    eps = []
    for t in podcast_tracks(it):
        try:
            plays = played_count(t)
            show, name = episode_identity(t)
            eps.append({
                "track": t,
                "key": (show, name),
                "name": name,
                "show": show,
                "played": plays > 0,
                "plays": plays,
                "date": str(getattr(t, "ReleaseDate", "") or getattr(t, "DateAdded", "")),
            })
        except Exception:
            continue
    eps.sort(key=lambda e: (e["show"], e["name"]))
    return eps


class PodcastPanel(tk.Toplevel):
    def __init__(self, master=None):
        super().__init__(master)
        self.title("Gestión de podcasts | Rockbox")
        self.geometry("1180x780")
        self.minsize(1020, 680)

        self.episodes: list[dict] = []
        self.visible_episodes: list[dict] = []
        self.q: queue.Queue = queue.Queue()
        self._busy = False

        self._build()
        self.after(100, self._drain_events)
        self._connect_itunes()

    # ---------------- UI ----------------

    def _build(self):
        apply_app_theme(self)
        self.configure(background=APP_BACKGROUND)

        root = ttk.Frame(self, padding=18, style="App.TFrame")
        root.pack(fill="both", expand=True)
        header = ttk.Frame(root, style="App.TFrame")
        header.pack(fill="x", pady=(0, 12))
        ttk.Label(header, text="Gestión de podcasts",
                  style="Title.TLabel").pack(anchor="w")
        ttk.Label(header, text="Revisa episodios y sincroniza su estado con iTunes.",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(2, 0))

        top = ttk.LabelFrame(root, text=" Biblioteca de podcasts ",
                             padding=12, style="Card.TLabelframe")
        top.pack(fill="x", pady=(0, 12))
        self.count_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.count_var,
                  style="Metric.TLabel").pack(side="left", padx=12)

        ttk.Label(top, text="Estado", style="Muted.TLabel").pack(
            side="left", padx=(8, 6))
        self.status_filter_var = tk.StringVar(value="Todos")
        status_filter = ttk.Combobox(
            top, textvariable=self.status_filter_var, state="readonly",
            values=("Todos", "Reproducidos", "Pendientes"), width=14)
        status_filter.pack(side="left")
        status_filter.bind("<<ComboboxSelected>>",
                           lambda _e: self._refresh_list())

        ttk.Label(top, text="Buscar", style="Muted.TLabel").pack(
            side="left", padx=(18, 6))
        self.filter_var = tk.StringVar()
        search = ttk.Entry(top, textvariable=self.filter_var, width=32)
        search.pack(side="left", fill="x", expand=True)
        search.bind("<KeyRelease>", lambda _e: self._refresh_list())

        ttk.Button(top, text="Recargar", command=self._connect_itunes
                   ).pack(side="right")

        mid = ttk.Frame(root, style="App.TFrame")
        mid.pack(fill="both", expand=True, pady=(0, 12))
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(0, weight=1)
        left = ttk.LabelFrame(mid, text=" Episodios ", padding=10,
                              style="Card.TLabelframe")
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        listwrap = ttk.Frame(left)
        listwrap.grid(row=0, column=0, sticky="nsew")
        listwrap.columnconfigure(0, weight=1)
        listwrap.rowconfigure(0, weight=1)
        self.lb = ttk.Treeview(
            listwrap, columns=("status", "show", "episode", "date", "plays"),
            show="headings", selectmode="extended")
        for column, heading, width in (
                ("status", "Estado", 85),
                ("show", "Programa", 155),
                ("episode", "Episodio", 340),
                ("date", "Fecha", 110),
                ("plays", "Veces", 70)):
            self.lb.heading(column, text=heading)
            self.lb.column(column, width=width, minwidth=80,
                           stretch=column == "episode")
        sb = ttk.Scrollbar(listwrap, orient="vertical", command=self.lb.yview)
        hsb = ttk.Scrollbar(listwrap, orient="horizontal", command=self.lb.xview)
        self.lb.configure(yscrollcommand=sb.set, xscrollcommand=hsb.set)
        self.lb.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.lb.tag_configure("pending", foreground="#334155")
        self.lb.tag_configure("played", foreground="#64748B")
        self.lb.bind("<Double-Button-1>", lambda e: self._mark_selected())

        right = ttk.Frame(mid, style="App.TFrame", width=250)
        right.grid(row=0, column=1, sticky="ns", padx=(12, 0))
        right.grid_propagate(False)

        act = ttk.LabelFrame(right, text=" Acciones ", padding=12,
                             style="Card.TLabelframe")
        act.pack(fill="x")
        ttk.Button(act, text="Marcar como escuchados",
                   command=self._mark_selected).pack(fill="x", pady=2)
        ttk.Button(act, text="Desmarcar",
                   command=self._unmark_selected).pack(fill="x", pady=2)
        ttk.Separator(act).pack(fill="x", pady=6)
        ttk.Button(act, text="Importar lista .txt",
                   command=self._import_txt).pack(fill="x", pady=2)

        opts = ttk.LabelFrame(right, text=" Opciones ", padding=12,
                              style="Card.TLabelframe")
        opts.pack(fill="x", pady=(10, 0))
        self.del_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Tras marcar, borrar podcasts del Surfans",
                        variable=self.del_var).pack(anchor="w")
        ttk.Label(opts, text="Solo borra episodios de Podcasts; no toca Música ni el móvil.",
                  wraplength=210, justify="left",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        dev = ttk.LabelFrame(right, text=" Rockbox ", padding=12,
                             style="Card.TLabelframe")
        dev.pack(fill="x", pady=(10, 0))
        ttk.Button(dev, text="Cargar reproducidos de Rockbox",
                   command=self._load_rockbox_played).pack(fill="x", pady=(0, 6))
        ttk.Label(dev, text="Los selecciona aquí; tú decides si marcarlos en iTunes.",
                  wraplength=210, justify="left",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        ttk.Button(dev, text="Borrar del Surfans lo reproducido en iTunes",
                   command=self._cleanup_player).pack(fill="x")

        self.progress = ttk.Progressbar(root, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 8))

        logf = ttk.LabelFrame(root, text=" Actividad ", padding=8,
                              style="Card.TLabelframe")
        logf.pack(fill="x")
        self.logw = tk.Text(logf, wrap="word", state="disabled",
                            font=("Consolas", 9), height=5, relief="flat",
                            background="#F8FAFC", foreground="#334155",
                            borderwidth=0, padx=8, pady=6)
        lsb = ttk.Scrollbar(logf, orient="vertical", command=self.logw.yview)
        self.logw.configure(yscrollcommand=lsb.set)
        self.logw.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")

        self.status_var = tk.StringVar(value="")
        ttk.Label(root, textvariable=self.status_var, style="Muted.TLabel",
                  padding=(2, 8, 2, 0)).pack(fill="x")

    # ---------------- Log ----------------

    def _log(self, msg):
        self.q.put(("log", str(msg)))

    # ---------------- iTunes ----------------

    def _connect_itunes(self):
        if self._busy:
            return
        self._busy = True
        self.progress.start(10)
        self._log("Conectando con iTunes (puede tardar si esta cerrado)...")
        threading.Thread(target=self._load_worker, daemon=True).start()

    def _load_worker(self):
        try:
            it = win32com.client.Dispatch("iTunes.Application")
            eps = get_episodes(it)
            self.q.put(("episodes", eps))
            self.q.put(("log", f"{len(eps)} episodios de podcast en la biblioteca"))
        except Exception as e:
            self.q.put(("log", f"ERROR conectando con iTunes: {e}"))
        finally:
            self.q.put(("done",))

    def _visible_episodes(self) -> list[dict]:
        status_filter = self.status_filter_var.get()
        q = self.filter_var.get().strip().casefold()
        out = []
        for e in self.episodes:
            if status_filter == "Reproducidos" and not e["played"]:
                continue
            if status_filter == "Pendientes" and e["played"]:
                continue
            if q and q not in e["name"].casefold() and q not in e["show"].casefold():
                continue
            out.append(e)
        return out

    def _refresh_list(self):
        self.visible_episodes = self._visible_episodes()
        children = self.lb.get_children()
        if children:
            self.lb.delete(*children)
        for index, episode in enumerate(self.visible_episodes):
            played = episode["played"]
            status = "Escuchado" if played else "Pendiente"
            self.lb.insert(
                "", "end", iid=str(index),
                values=(status, episode["show"], episode["name"],
                        episode["date"], episode["plays"]),
                tags=("played" if played else "pending",))
        played = sum(1 for episode in self.episodes if episode["played"])
        pending = len(self.episodes) - played
        self.count_var.set(
            f"{len(self.episodes)} episodios · {played} reproducidos · {pending} pendientes")

    def _select_visible(self, val: bool):
        children = self.lb.get_children()
        if val:
            self.lb.selection_set(children)
        elif self.lb.selection():
            self.lb.selection_remove(*self.lb.selection())

    def _selected_episodes(self) -> list[dict]:
        return [
            self.visible_episodes[int(iid)]
            for iid in self.lb.selection()
            if iid.isdigit() and int(iid) < len(self.visible_episodes)
        ]

    # ---------------- Acciones ----------------

    def _mark(self, eps: list[dict], metodo: str = "manual"):
        if not eps:
            messagebox.showinfo("Nada", "No hay episodios seleccionados.")
            return
        if self._busy:
            return
        delete_from_player = False
        if self.del_var.get():
            action = messagebox.askyesnocancel(
                "Sincronizar con Surfans",
                f"Se marcarán {len(eps)} episodios en iTunes.\n\n"
                "¿También quieres borrar del Surfans las copias seleccionadas "
                "de Podcasts?\nNo se borrará música ni se tocará el móvil.\n\n"
                "Sí: marcar y borrar podcasts del Surfans\n"
                "No: marcar solo en iTunes\n"
                "Cancelar: no hacer nada")
            if action is None:
                return
            delete_from_player = action
        self._busy = True
        self.progress.start(10)
        threading.Thread(target=self._mark_worker,
                         args=(eps, metodo, delete_from_player),
                         daemon=True).start()

    def _mark_worker(self, eps, metodo, delete_from_player: bool = False):
        ok = fail = 0
        marked_eps = []
        try:
            it = win32com.client.Dispatch("iTunes.Application")
            by_key = {}
            for t in podcast_tracks(it):
                by_key[episode_identity(t)] = t
            for e in eps:
                t = by_key.get(e["key"])
                if t is None:
                    fail += 1
                    self.q.put(("log", f"  no encontrado en iTunes: {e['show']} - {e['name']}"))
                    continue
                try:
                    set_episode_played(t, True)
                    ok += 1
                    marked_eps.append(e)
                    registrar(e["show"], e["name"], metodo)
                    self.q.put(("log", f"  marcado: {e['show']} - {e['name']}"))
                except Exception as ex:
                    fail += 1
                    self.q.put(("log", f"  FALLO {e['name']}: {ex}"))
            self.q.put(("log", f"Marcados {ok} episodios ({fail} errores)."))
            if delete_from_player and marked_eps:
                self.q.put(("delete", marked_eps))
            self.q.put(("episodes_refresh",))
        except Exception as e:
            self.q.put(("log", f"ERROR: {e}"))
        finally:
            self.q.put(("done",))

    def _mark_selected(self):
        self._mark(self._selected_episodes(), "seleccion manual")

    def _unmark_selected(self):
        eps = self._selected_episodes()
        if not eps:
            return
        if self._busy:
            return
        self._busy = True
        self.progress.start(10)
        threading.Thread(target=self._unmark_worker, args=(eps,), daemon=True).start()

    def _unmark_worker(self, eps):
        ok = fail = 0
        try:
            it = win32com.client.Dispatch("iTunes.Application")
            by_key = {}
            for t in podcast_tracks(it):
                by_key[episode_identity(t)] = t
            for e in eps:
                t = by_key.get(e["key"])
                if t is None:
                    fail += 1
                    self.q.put(("log", f"  no encontrado en iTunes: {e['show']} - {e['name']}"))
                    continue
                try:
                    set_episode_played(t, False)
                    ok += 1
                    registrar(e["show"], e["name"], "desmarcado")
                    self.q.put(("log", f"  desmarcado: {e['show']} - {e['name']}"))
                except Exception as ex:
                    fail += 1
                    self.q.put(("log", f"  FALLO desmarcar {e['name']}: {ex}"))
            self.q.put(("log", f"Desmarcados {ok} episodios ({fail} errores)."))
            self.q.put(("episodes_refresh",))
        except Exception as e:
            self.q.put(("log", f"ERROR: {e}"))
        finally:
            self.q.put(("done",))

    def _import_txt(self):
        """Lee un .txt con titulos/lineas de episodios escuchados y los marca."""
        p = filedialog.askopenfilename(
            title="Lista de episodios escuchados",
            filetypes=[("Texto", "*.txt"), ("Todos", "*.*")])
        if not p:
            return
        try:
            lines = Path(p).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as e:
            self._log(f"No se pudo leer {p}: {e}")
            return
        wanted = [norm(l) for l in lines if norm(l)]
        if not wanted:
            self._log("El archivo esta vacio.")
            return
        hits = []
        for e in self.episodes:
            if e["played"]:
                continue
            en = norm(e["name"])
            es = norm(e["show"])
            for w in wanted:
                # coincidencia: el titulo del episodio aparece en la linea
                # o la linea (p.ej. solo el titulo) esta contenida en el
                if (en and en in w) or (w and len(w) > 8 and w in en) \
                        or (es and es in w and en and en[:20] in w):
                    hits.append(e)
                    break
        self._log(f"{p}: {len(wanted)} lineas -> {len(hits)} episodios coincidentes")
        if hits:
            self._mark(hits, f"txt:{Path(p).name}")

    # ---------------- Borrado en reproductor ----------------

    def _load_rockbox_played(self):
        player_root = detect_player_root()
        if not player_root:
            messagebox.showwarning(
                "Rockbox no detectado",
                "Conecta el reproductor Rockbox y vuelve a intentarlo.")
            return

        changelog = player_root / ".rockbox" / "database_changelog.txt"
        if not changelog.is_file():
            messagebox.showinfo(
                "Historial de Rockbox no exportado",
                "Rockbox todavía no ha exportado el historial.\n\n"
                "En el reproductor activa:\n"
                "Settings > General Settings > Database > Gather Runtime Data\n"
                "Después ejecuta Database > Export Modifications.\n\n"
                "Las reproducciones anteriores a activar Gather Runtime Data "
                "no se pueden reconstruir. Para esas, selecciónalas aquí y "
                "márcalas manualmente en iTunes.")
            return

        try:
            records = load_rockbox_played(changelog)
        except (OSError, ValueError) as exc:
            messagebox.showerror("No se pudo leer el historial", str(exc))
            self._log(f"ERROR leyendo historial Rockbox: {exc}")
            return

        if not self.episodes:
            messagebox.showinfo(
                "iTunes sin cargar",
                "Recarga primero los episodios de iTunes y vuelve a intentarlo.")
            return

        matched_records = match_rockbox_records(records, self.episodes)
        matches = set(matched_records)
        if not matches:
            self._log(
                f"Rockbox: {len(records)} episodios reproducidos exportados; "
                "ninguno coincide con iTunes.")
            messagebox.showinfo(
                "Sin coincidencias",
                f"Rockbox registra {len(records)} episodios reproducidos en Podcasts, "
                "pero no coinciden con los títulos de iTunes.")
            return

        for episode in self.episodes:
            episode.pop("rockbox_files", None)
            episode["rockbox_files"] = [
                str(record["filename"])
                for record in matched_records.get(episode["key"], [])
            ]

        self.status_filter_var.set("Todos")
        self.filter_var.set("")
        self._refresh_list()

        pending_iids = [
            str(index)
            for index, episode in enumerate(self.visible_episodes)
            if episode["key"] in matches and not episode["played"]
        ]
        already_marked = len(matches) - len(pending_iids)
        current_selection = self.lb.selection()
        if current_selection:
            self.lb.selection_remove(*current_selection)
        if pending_iids:
            self.lb.selection_set(pending_iids)
            self.lb.see(pending_iids[0])

        self.status_var.set(
            f"{len(matches)} escuchados en Rockbox · "
            f"{len(pending_iids)} pendientes de marcar en iTunes")
        self._log(
            f"Rockbox: {len(matches)} coincidencias; "
            f"{len(pending_iids)} seleccionadas para marcar en iTunes; "
            f"{already_marked} ya marcadas.")

    def _delete_worker(self, eps: list[dict]):
        player_root = detect_player_root()
        if not player_root:
            self.q.put(("log", "No se detecto el reproductor. No se borra nada."))
            return
        podcasts_dir = podcast_dir_for(player_root)
        if not podcasts_dir.is_dir():
            self.q.put(("log", f"No existe {podcasts_dir}. No se borra nada."))
            return

        targets = set()
        for episode in eps:
            record_paths = episode.get("rockbox_files", [])
            if record_paths:
                for filename in record_paths:
                    path = rockbox_record_path(player_root, filename)
                    if path is None:
                        self.q.put((
                            "log",
                            f"  no se encontró en Podcasts del Surfans: {filename}"))
                    else:
                        targets.add(path)
                continue

            candidates = [
                path for path in podcasts_dir.rglob("*")
                if path.is_file() and path.suffix.lower() in AUDIO_EXT
                and podcast_file_matches_episode(
                    path, podcasts_dir, episode["show"], episode["name"])
            ]
            if len(candidates) == 1:
                targets.add(candidates[0])
            elif len(candidates) > 1:
                self.q.put((
                    "log",
                    f"  borrado omitido: coincidencia ambigua para "
                    f"{episode['show']} - {episode['name']}"))
            else:
                self.q.put((
                    "log",
                    f"  no se encontró copia exacta para "
                    f"{episode['show']} - {episode['name']}"))

        deleted = failed = 0
        for path in sorted(targets):
            try:
                path.unlink()
                deleted += 1
                self.q.put(("log", f"  borrado del Surfans: {path.relative_to(player_root)}"))
            except OSError as ex:
                failed += 1
                self.q.put(("log", f"  no se pudo borrar {path.name}: {ex}"))
        self.q.put((
            "log",
            f"Surfans {player_root}: {deleted} episodios borrados, "
            f"{failed} errores; no se tocaron archivos del móvil."))

    def _cleanup_player(self):
        """Borra de Podcasts los episodios que iTunes marca como reproducidos."""
        if self._busy:
            return
        if not messagebox.askyesno(
                "Limpiar Podcasts del reproductor",
                "Se borraran de la carpeta Podcasts los archivos que coincidan\n"
                "con episodios ya escuchados en iTunes. ¿Continuar?"):
            return
        self._busy = True
        self.progress.start(10)
        threading.Thread(target=self._cleanup_worker, daemon=True).start()

    def _cleanup_worker(self):
        try:
            it = win32com.client.Dispatch("iTunes.Application")
            played_by_show: dict[str, set[str]] = {}
            for t in podcast_tracks(it):
                try:
                    if played_count(t) > 0:
                        show, title = episode_identity(t)
                        normalized_title = norm(title)
                        normalized_show = norm(show)
                        if normalized_title and normalized_show:
                            played_by_show.setdefault(
                                normalized_show, set()).add(normalized_title)
                except Exception:
                    continue
            played_count_total = sum(len(titles) for titles in played_by_show.values())
            self.q.put((
                "log",
                f"Episodios reproducidos en iTunes: {played_count_total}"))

            player_root = detect_player_root()
            if not player_root:
                self.q.put(("log", "No se detecto el reproductor. No se borra nada."))
                return
            podcasts_dir = podcast_dir_for(player_root)
            if not podcasts_dir.is_dir():
                self.q.put(("log", f"No existe {podcasts_dir}. No se borra nada."))
                return
            deleted = kept = 0
            for f in podcasts_dir.rglob("*"):
                if not f.is_file() or f.suffix.lower() not in AUDIO_EXT:
                    continue
                relative = f.relative_to(podcasts_dir)
                folder_names = {norm(part) for part in relative.parts[:-1]}
                candidate_titles = set()
                for show in folder_names:
                    candidate_titles.update(played_by_show.get(show, set()))
                filename_title = norm(f.stem)
                exact_matches = {
                    title for title in candidate_titles
                    if title == filename_title
                }
                if exact_matches:
                    hit = len(exact_matches) == 1
                else:
                    prefix_matches = {
                        title for title in candidate_titles
                        if title_matches_file(f.stem, title)
                    }
                    hit = len(prefix_matches) == 1
                    if len(prefix_matches) > 1:
                        self.q.put((
                            "log",
                            f"  borrado omitido por coincidencia ambigua: "
                            f"{f.relative_to(player_root)}"))
                if hit:
                    try:
                        f.unlink()
                        deleted += 1
                        self.q.put(("log", f"  borrado: {f.relative_to(player_root)}"))
                    except OSError as ex:
                        self.q.put(("log", f"  no se pudo borrar {f.name}: {ex}"))
                else:
                    kept += 1
            self.q.put(("log", f"Reproductor {player_root}: {deleted} borrados, "
                              f"{kept} conservados."))
        except Exception as e:
            self.q.put(("log", f"ERROR: {e}"))
        finally:
            self.q.put(("done",))

    # ---------------- Loop de eventos ----------------

    def _drain_events(self):
        try:
            while True:
                item = self.q.get_nowait()
                if not isinstance(item, tuple):
                    continue
                kind = item[0]
                if kind == "log":
                    self.logw.configure(state="normal")
                    self.logw.insert("end", item[1] + "\n")
                    self.logw.see("end")
                    self.logw.configure(state="disabled")
                elif kind == "episodes":
                    self.episodes = item[1]
                    self._refresh_list()
                elif kind == "episodes_refresh":
                    self.after(0, self._connect_itunes)
                elif kind == "delete":
                    threading.Thread(target=self._delete_worker,
                                     args=(item[1],), daemon=True).start()
                elif kind == "done":
                    self._busy = False
                    self.progress.stop()
                    self.status_var.set("Listo")
        except queue.Empty:
            pass
        self.after(100, self._drain_events)


def open_panel(parent) -> PodcastPanel:
    """Abre el panel de podcasts escuchados como ventana hija."""
    return PodcastPanel(parent)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    root = tk.Tk()
    root.withdraw()
    p = PodcastPanel(root)
    p.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
