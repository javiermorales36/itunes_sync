"""
Sincroniza la biblioteca de iTunes con un reproductor USB o Rockbox.

Uso:
    python sync_itunes_to_wolfang.py                # sincroniza toda la biblioteca
    python sync_itunes_to_wolfang.py --playlist "Nombre"   # solo una lista
    python sync_itunes_to_wolfang.py --m3u           # genera .m3u8 por lista
    python sync_itunes_to_wolfang.py --dry-run       # solo muestra que haria
"""

import argparse
import plistlib
import re
import shutil
import sys
import urllib.parse
from ctypes import windll
from pathlib import Path

# --------------------------- CONFIGURACION ---------------------------

ITUNES_XML = Path.home() / "Music" / "iTunes" / "iTunes Music Library.xml"

# Los reproductores Rockbox se detectan por .rockbox en la raiz.
# Puedes fijar una ruta a mano si lo prefieres:
PLAYER_DIR = None  # ej: Path("E:/")

# Formatos habituales compatibles con Rockbox.
ALLOWED_EXT = {".mp3", ".wav", ".flac"}

# Subcarpetas destino en el reproductor: musica y podcasts van separadas
TARGET_SUBDIR = "MUSIC"
TARGET_SUBDIR_PODCAST = "PODCAST"
MUSIC_DIR_ALIASES = ("MUSICA",)
PODCAST_DIR_ALIASES = ("PODCASTS",)

# Carpetas/archivos del sistema que no se copian aunque esten en iTunes
SKIP_KINDS = {"audiobook", "pdf", "movie", "tv show"}

# --------------------------------------------------------------------

DRIVE_REMOVABLE = 2
ADB_PATH = Path("C:/platform-tools/adb.exe")


def is_removable(drive_letter: str) -> bool:
    return windll.kernel32.GetDriveTypeW(f"{drive_letter}:\\") == DRIVE_REMOVABLE


def detect_adb_devices() -> list[str]:
    """Devuelve lista de IDs de dispositivos ADB conectados."""
    if not ADB_PATH.exists():
        return []
    import subprocess
    try:
        result = subprocess.run(
            [str(ADB_PATH), "devices"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10
        )
        devices = []
        for line in result.stdout.strip().splitlines()[1:]:  # salta "List of devices attached"
            if "\tdevice" in line:
                devices.append(line.split("\t")[0])
        return devices
    except Exception:
        return []


def adb_push(local_path: Path, device_id: str, remote_path: str) -> bool:
    """Copia un archivo local al dispositivo ADB. Crea carpetas si hace falta."""
    import subprocess
    try:
        # Crear directorio remoto si no existe
        remote_dir = str(Path(remote_path).parent).replace("\\", "/")
        subprocess.run(
            [str(ADB_PATH), "-s", device_id, "shell", "mkdir", "-p", remote_dir],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10
        )
        # Push del archivo
        result = subprocess.run(
            [str(ADB_PATH), "-s", device_id, "push", str(local_path), remote_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
        )
        return result.returncode == 0
    except Exception:
        return False


def detect_player() -> Path | None:
    """Busca una unidad Rockbox o un reproductor USB compatible."""
    if PLAYER_DIR:
        return PLAYER_DIR if PLAYER_DIR.exists() else None

    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        if letter == Path.cwd().anchor[0].upper():
            continue  # no copiar sobre la unidad donde esta este script
        root = Path(f"{letter}:/")
        if (root / ".rockbox").is_dir() and root.exists():
            return root
        if is_removable(letter) and root.exists():
            markers = list(root.glob("USERPL*.PL")) + list(root.glob("MUSIC.LIB"))
            if markers or (root / TARGET_SUBDIR).exists():
                return root
    return None


def existing_or_default_dir(parent: Path, name: str,
                            aliases: tuple[str, ...] = ()) -> Path:
    """Usa una carpeta existente equivalente o devuelve el nombre preferido."""
    children = {
        child.name.casefold(): child
        for child in parent.iterdir()
        if child.is_dir()
    }
    for candidate_name in (name, *aliases):
        candidate = children.get(candidate_name.casefold())
        if candidate is not None:
            return candidate
    return parent / name


def music_dir_for(device_root: Path) -> Path:
    return existing_or_default_dir(device_root, TARGET_SUBDIR, MUSIC_DIR_ALIASES)


def podcast_dir_for(device_root: Path) -> Path:
    return existing_or_default_dir(
        device_root, TARGET_SUBDIR_PODCAST, PODCAST_DIR_ALIASES)


def detect_targets() -> list[tuple[str, Path | str]]:
    """Devuelve [(etiqueta, destino), ...] para todos los destinos detectados.
    destino puede ser Path (USB/CrossDevice) o str "adb:device_id:path" (ADB)."""
    targets: list[tuple[str, Path | str]] = []
    cwd_letter = Path.cwd().anchor[0].upper()

    # Dispositivos ADB (moviles con depuración USB)
    adb_devices = detect_adb_devices()
    for dev_id in adb_devices:
        targets.append((f"ADB {dev_id} (movil)", f"adb:{dev_id}:/sdcard/Music"))

    # Reproductores con Rockbox (Surfans F20, EROS Q...): se detectan por
    # la carpeta .rockbox en la raiz. Rockbox escanea todo el disco.
    handled = set()
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        if letter == cwd_letter:
            continue
        root = Path(f"{letter}:/")
        if (root / ".rockbox").is_dir():
            targets.append((f"USB {letter}:\\ ({root.name or 'reproductor'}) [Rockbox]",
                            music_dir_for(root)))
            handled.add(letter)

    # Otros reproductores USB extraibles (Wolfang, etc.)
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        if letter == cwd_letter or letter in handled:
            continue  # no copiar sobre la unidad donde esta este script
        root = Path(f"{letter}:/")
        if is_removable(letter) and root.exists():
            markers = list(root.glob("USERPL*.PL")) + list(root.glob("MUSIC.LIB"))
            if markers or (root / TARGET_SUBDIR).exists():
                targets.append((f"USB {letter}:\\ ({root.name or 'reproductor'})",
                                music_dir_for(root)))

    # Moviles vinculados por "Vincular el telefono" (CrossDevice / Phone Link)
    crossdevice = Path.home() / "CrossDevice"
    if crossdevice.exists():
        for storage in sorted(crossdevice.glob("*/storage")):
            phone_name = storage.parent.name
            for sub in ("synctunes", "Music"):
                base = storage / sub
                if base.exists():
                    targets.append((f"{phone_name} ({sub})", base))
                    break

    return targets


def file_url_to_path(url: str) -> Path | None:
    """Convierte 'file://localhost/D:/ruta/cancion.mp3' a Path de Windows."""
    if not url.startswith("file://"):
        return None
    parsed = urllib.parse.urlparse(url)
    # urlparse deja /D:/ruta/... -> quitamos la barra inicial
    p = urllib.parse.unquote(parsed.path)
    if p.startswith("/") and len(p) > 2 and p[2] == ":":
        p = p[1:]
    return Path(p) if p else None


def load_library(xml_path: Path) -> tuple[dict[int, dict], list[dict]]:
    """Devuelve (tracks por TrackID, playlists con sus TrackIDs ordenados)."""
    with xml_path.open("rb") as f:
        data = plistlib.load(f)

    tracks: dict[int, dict] = {}
    for tid, t in data.get("Tracks", {}).items():
        loc = file_url_to_path(t.get("Location", ""))
        if loc is None:
            continue
        kind = t.get("Kind", "")
        tracks[int(tid)] = {
            "path": loc,
            "name": t.get("Name", loc.stem),
            "artist": t.get("Artist", "Unknown Artist"),
            "album": t.get("Album", "Unknown Album"),
            "kind": kind,
            "is_podcast": bool(t.get("Podcast")) or "podcast" in kind.lower(),
            "played": bool(t.get("Played")),
            "play_count": int(t.get("Play Count", 0) or 0),
            "track_number": t.get("Track Number", 0),
        }

    playlists = []
    for pl in data.get("Playlists", []):
        items = [int(i["Track ID"]) for i in pl.get("Playlist Items", [])
                 if "Track ID" in i and int(i["Track ID"]) in tracks]
        if items:
            playlists.append({
                "name": pl.get("Name", "Sin nombre"),
                "items": items,
                "master": bool(pl.get("Master", False)),
            })

    podcast_ids = {
        track_id
        for playlist in playlists
        if "podcast" in str(playlist["name"]).casefold()
        for track_id in playlist["items"]
    }
    for track_id in podcast_ids:
        tracks[track_id]["is_podcast"] = True

    return tracks, playlists


def norm_name(s: str) -> str:
    """Normaliza un nombre para comparar titulo de iTunes vs archivo en disco."""
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


CLEANUP_EXT = ALLOWED_EXT | {".m4a", ".aac", ".ogg", ".wma", ".opus"}


def cleanup_played_podcasts(device_root: Path, played_titles: set, log=print) -> int:
    """Borra del reproductor los audio que coincidan con episodios ya
    escuchados en iTunes, solo dentro de Podcasts. Devuelve cuantos borró."""
    wanted = {norm_name(t) for t in played_titles}
    wanted.discard("")
    if not wanted:
        return 0
    podcasts_dir = podcast_dir_for(device_root)
    if not podcasts_dir.is_dir():
        log(f"  [sin carpeta de podcasts] {podcasts_dir}; no se borra nada")
        return 0
    deleted = 0
    for f in podcasts_dir.rglob("*"):
        if not f.is_file() or f.suffix.lower() not in CLEANUP_EXT:
            continue
        if ".rockbox" in [p.lower() for p in f.parts]:
            continue
        fn = norm_name(f.stem)
        if any(w and (w in fn or fn in w) for w in wanted):
            try:
                f.unlink()
                deleted += 1
                log(f"  [borrado] {f.relative_to(device_root)}")
            except OSError as ex:
                log(f"  [error borrando {f.name}] {ex}")
    return deleted


def clean_component(s: str) -> str:
    """Quita caracteres invalidos en FAT32/exFAT."""
    return "".join(c for c in s if c not in '<>:"/\\|?*').strip() or "Unknown"


def dest_path_for(track: dict, base_dir: Path) -> Path:
    # Podcasts van en una carpeta hermana de MUSIC (ej: E:\\PODCAST)
    base = base_dir.parent / TARGET_SUBDIR_PODCAST if track.get("is_podcast") else base_dir
    rel = Path(clean_component(track["artist"])) / clean_component(track["album"])
    fname = clean_component(track["name"]) or track["path"].stem
    ext = track["path"].suffix.lower() if track["path"].suffix.lower() in ALLOWED_EXT else ".mp3"
    num = track["track_number"]
    prefix = f"{num:02d} - " if isinstance(num, int) and 0 < num < 100 else ""
    return base / rel / f"{prefix}{fname}{ext}"


def adb_remote_exists(device_id: str, remote_path: str) -> tuple[bool, int]:
    """Comprueba si existe un archivo en el dispositivo ADB y devuelve (existe, tamaño)."""
    import subprocess
    try:
        remote_path_unix = remote_path.replace("\\", "/")
        result = subprocess.run(
            [str(ADB_PATH), "-s", device_id, "shell", "ls", "-l", remote_path_unix],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10
        )
        if result.returncode != 0:
            return False, 0
        # Formato típico: -rw-r--r-- 1 root root SIZE DATE TIME PATH
        parts = result.stdout.strip().split()
        if len(parts) >= 5:
            size = int(parts[4])
            return True, size
        return False, 0
    except Exception:
        return False, 0


def run_sync(tracks: dict, playlists: list, wanted: set, dest_base: Path | str,
             dry_run: bool = False, write_m3u: bool = False,
             log=print) -> dict:
    """Copia las pistas con TrackID en `wanted` al destino.
    dest_base puede ser Path (USB/CrossDevice) o str "adb:device_id:path".
    Devuelve estadisticas. `log` recibe cada linea de progreso."""
    copied = skipped_dup = missing = unsupported = 0
    pending: list[tuple[Path, Path]] = []  # (origen, destino) USB pendientes

    # Detectar si es ADB
    is_adb = isinstance(dest_base, str) and dest_base.startswith("adb:")
    if is_adb:
        parts = dest_base.split(":", 2)
        if len(parts) != 3:
            log(f"ERROR: formato ADB invalido: {dest_base}")
            return {"copied": 0, "skipped_dup": 0, "missing": 0, "unsupported": 0}
        adb_device_id = parts[1]
        adb_base_path = parts[2]
        log(f"Usando ADB dispositivo {adb_device_id}, ruta base: {adb_base_path}")

    for tid in sorted(wanted):
        track = tracks[tid]
        src: Path = track["path"]

        if src.suffix.lower() not in ALLOWED_EXT:
            unsupported += 1
            continue
        if track["kind"].lower() in SKIP_KINDS:
            continue
        if not src.exists():
            missing += 1
            log(f"  [falta] {src}")
            continue

        # Calcular ruta de destino
        if is_adb:
            # Para ADB, construimos la ruta remota
            if track.get("is_podcast"):
                # /sdcard/Music -> /sdcard/Podcast
                adb_track_base = adb_base_path.rsplit("/", 1)[0] + "/Podcast"
            else:
                adb_track_base = adb_base_path
            rel = Path(clean_component(track["artist"])) / clean_component(track["album"])
            fname = clean_component(track["name"]) or src.stem
            ext = src.suffix.lower() if src.suffix.lower() in ALLOWED_EXT else ".mp3"
            num = track["track_number"]
            prefix = f"{num:02d} - " if isinstance(num, int) and 0 < num < 100 else ""
            remote_filename = f"{prefix}{fname}{ext}"
            remote_path = f"{adb_track_base}/{rel.as_posix()}/{remote_filename}".replace("//", "/")

            # Comprobar si ya existe con mismo tamaño
            exists, remote_size = adb_remote_exists(adb_device_id, remote_path)
            if exists and remote_size == src.stat().st_size:
                skipped_dup += 1
                continue

            if not dry_run:
                success = adb_push(src, adb_device_id, remote_path)
                if not success:
                    log(f"  [error] {src.name} -> {remote_path}")
                    continue
            copied += 1
            log(f"  {'[dry]' if dry_run else '[ok]'} {src.name} -> {remote_path}")
        else:
            # USB / CrossDevice (comportamiento original)
            dest = dest_path_for(track, dest_base)
            if dest.exists() and dest.stat().st_size == src.stat().st_size:
                skipped_dup += 1
                continue

            if dry_run:
                copied += 1
                try:
                    shown = dest.relative_to(dest_base)
                except ValueError:
                    shown = dest
                log(f"  [dry] {src.name} -> {shown}")
            else:
                pending.append((src, dest))

    # Copia paralela de los pendientes (USB/CrossDevice): el cuello de
    # botella es el dispositivo, no el script; 8 hilos solapan latencias.
    if pending:
        from concurrent.futures import ThreadPoolExecutor

        def _cp(item):
            src, dest = item
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            return src, dest

        with ThreadPoolExecutor(max_workers=8) as ex:
            for src, dest in ex.map(_cp, pending):
                copied += 1
                try:
                    shown = dest.relative_to(dest_base)
                except ValueError:
                    shown = dest
                log(f"  [ok] {src.name} -> {shown}")

    # Listas de reproduccion .m3u8 (solo para destinos de archivo, no ADB)
    if write_m3u and playlists and not is_adb:
        device_root = dest_base.parent
        root_playlists = device_root / "Playlists"
        m3u_dir = (root_playlists if (device_root / ".rockbox").is_dir()
                   and root_playlists.is_dir() else dest_base / "Playlists")
        for pl in playlists:
            lines = []
            for tid in pl["items"]:
                if tid not in wanted:
                    continue
                track = tracks[tid]
                if track["path"].suffix.lower() not in ALLOWED_EXT:
                    continue
                dest = dest_path_for(track, dest_base)
                # rutas relativas al .m3u (relpath funciona aunque el podcast
                # este en PODCAST/, fuera de MUSIC/)
                import os
                rel = Path("..") / Path(os.path.relpath(dest, m3u_dir.parent))
                lines.append(str(rel).replace("\\", "/"))
            if lines and not dry_run:
                m3u_dir.mkdir(parents=True, exist_ok=True)
                safe = clean_component(pl["name"])
                (m3u_dir / f"{safe}.m3u8").write_text(
                    "#EXTM3U\n" + "\n".join(lines), encoding="utf-8")
            log(f"  [m3u] {pl['name']}: {len(lines)} pistas")

    stats = {"copied": copied, "skipped_dup": skipped_dup,
             "missing": missing, "unsupported": unsupported}
    log(f"\nResumen: {copied} copiadas, {skipped_dup} ya existian, "
        f"{missing} sin archivo, {unsupported} formato no soportado")
    return stats


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xml", type=Path, default=ITUNES_XML, help="Ruta al iTunes Music Library.xml")
    ap.add_argument("--playlist", help="Sincroniza solo los TrackID de la lista indicada")
    ap.add_argument("--player", type=Path, help="Forzar letra/ruta del reproductor")
    ap.add_argument("--m3u", action="store_true", help="Genera .m3u8 por lista de reproduccion")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.xml.exists():
        print(f"No se encuentra la biblioteca de iTunes: {args.xml}", file=sys.stderr)
        return 1

    global PLAYER_DIR
    if args.player:
        PLAYER_DIR = args.player

    player = detect_player()
    if player is None:
        print("No se detecto el reproductor. Conectalo por USB "
              "o usa --player E:/", file=sys.stderr)
        return 1
    # Si --player apunta ya a la carpeta de musica (p.ej. synctunes del movil),
    # se usa directamente; si es la raiz del reproductor, se anade MUSIC/.
    if player.name.lower() in ("synctunes", "music", "musica"):
        dest_base = player
    else:
        dest_base = music_dir_for(player)

    tracks, playlists = load_library(args.xml)
    print(f"Biblioteca: {len(tracks)} pistas | {len(playlists)} listas")

    # Seleccion de pistas a copiar
    if args.playlist:
        pl = next((p for p in playlists if p["name"] == args.playlist), None)
        if pl is None:
            print(f"Lista no encontrada: {args.playlist!r}", file=sys.stderr)
            return 1
        wanted = set(pl["items"])
    else:
        wanted = set(tracks)

    run_sync(tracks, playlists, wanted, dest_base,
             dry_run=args.dry_run, write_m3u=args.m3u)
    return 0


if __name__ == "__main__":
    sys.exit(main())
