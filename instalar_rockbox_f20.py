# -*- coding: utf-8 -*-
"""
Asistente para instalar Rockbox (puerto nativo erosqnative) en Surfans F20 hw4.

Automatiza: backup de la tarjeta, copia de update.upt + .rockbox, verificacion.
Manual:   descargar 2 archivos, formatear la tarjeta desde el propio Surfans,
          flashear el bootloader desde el firmware original.

    python instalar_rockbox_f20.py
"""

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# ---------- Config ----------

TRABAJO = Path(__file__).parent / "rockbox_instalacion"
BACKUP_DIR = Path("D:/surfans_backup")   # F: solo tiene ~10 GB libres
BOOTLOADER_URL = ("https://download.rockbox.org/bootloader/aigo/native/"
                  "erosqnative-hw4-erosq_2024.upt")
ROCKBOX_DOWNLOAD_PAGE = "https://download.rockbox.org/daily/"


def pausar(msg=""):
    if msg:
        print(f"\n>>> {msg}")
    input("    [Enter para continuar] ")


def fs_de_unidad(letra: str) -> str:
    buf = ctypes.create_unicode_buffer(64)
    ctypes.windll.kernel32.GetVolumeInformationW(
        f"{letra}:\\", None, 0, None, None, None, buf, 64)
    return buf.value


def listar_unidades():
    """[(letra, fs, etiqueta, libre_GB, total_GB)] de unidades con letra."""
    out = []
    for letra in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letra}:/")
        if not root.exists():
            continue
        try:
            fs = fs_de_unidad(letra)
            usage = shutil.disk_usage(root)
            out.append((letra, fs, root, usage.free / 2**30, usage.total / 2**30))
        except OSError:
            continue
    return out


def detectar_surfans():
    """La tarjeta del Surfans: exFAT (antes) o FAT32 extraible/grande."""
    cands = []
    for letra, fs, root, libre, total in listar_unidades():
        if letra in "CF":      # C: sistema, F: disco de trabajo
            continue
        if fs.lower() in ("exfat", "fat32") and total > 4:
            cands.append((letra, fs, root, libre, total))
    return cands


def robocopy(origen: Path, destino: Path) -> bool:
    """Copia recursiva saltando System Volume Information."""
    cmd = ["robocopy", str(origen), str(destino), "/E", "/COPY:DAT",
           "/DCOPY:T", "/R:1", "/W:1", "/NFL", "/NDL", "/NP",
           "/XD", "System Volume Information"]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    # robocopy devuelve <8 en exito
    return r.returncode < 8


def esperar_archivos():
    """Localiza update.upt y la carpeta .rockbox en TRABAJO o Descargas."""
    upt = rb = None
    dirs = [TRABAJO, Path.home() / "Downloads"]
    for d in dirs:
        if not d.exists():
            continue
        if upt is None:
            for f in d.rglob("*.upt"):
                upt = f
                break
        if rb is None:
            for cand in d.rglob(".rockbox"):
                if cand.is_dir():
                    rb = cand
                    break
            # a veces el zip extrae como 'rockbox' o '.rockbox' en raiz
            if rb is None and (d / ".rockbox").is_dir():
                rb = d / ".rockbox"
    return upt, rb


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    print("=" * 60)
    print("  INSTALADOR ROCKBOX - Surfans F20 (hw4 / V3.4)")
    print("=" * 60)

    # ---------- 1. Archivos ----------
    print("""
PASO 1/5 - Descarga estos 2 archivos con tu navegador:

  a) Bootloader hw4 (renombralo a 'update.upt'):
     https://download.rockbox.org/bootloader/aigo/native/erosqnative-hw4-erosq_2024.upt

  b) Rockbox nativo: en  https://download.rockbox.org/daily/
     busca 'erosqnative.zip' y descomprimelo.
     Debe quedar una carpeta llamada '.rockbox' (esta oculta).

Coloca 'update.upt' y la carpeta '.rockbox' en una de estas carpetas:
  - """ + str(TRABAJO) + """
  - o en tu carpeta Descargas
""")
    TRABAJO.mkdir(exist_ok=True)
    pausar("Descarga los 2 archivos y pulsa Enter")

    upt, rb = esperar_archivos()
    if upt is None:
        print("ERROR: no encuentro ningun archivo .upt. Descargalo y reintenta.")
        return 1
    if rb is None:
        print("ERROR: no encuentro la carpeta '.rockbox'.")
        print("  Descomprime erosqnative.zip y dejala en la carpeta indicada.")
        return 1
    print(f"  update.upt : {upt} ({upt.stat().st_size} bytes)")
    print(f"  .rockbox   : {rb}")
    pausar()

    # ---------- 2. Detectar tarjeta ----------
    print("\nPASO 2/5 - Detectando la tarjeta del Surfans...")
    cands = detectar_surfans()
    if not cands:
        print("  Conecta el Surfans por USB y pulsa Enter.")
        pausar()
        cands = detectar_surfans()
    for letra, fs, root, libre, total in cands:
        print(f"  {letra}:\\  fs={fs}  libre={libre:.1f} GB  total={total:.1f} GB")
    if not cands:
        print("ERROR: no se detecto ninguna unidad candidata.")
        return 1
    if len(cands) > 1:
        print("  ¿Cual es la tarjeta del Surfans? (letra)")
        letra = input("  Letra: ").strip().upper()
        card = next((c for c in cands if c[0] == letra), None)
        if not card:
            print("Letra no valida.")
            return 1
    else:
        card = cands[0]
    letra, fs, card_root, libre, total = card
    usado = total - libre
    print(f"  Tarjeta: {letra}:\\ ({fs})  usado={usado:.1f} GB")

    # ---------- 3. Backup ----------
    free_d = shutil.disk_usage("D:/").free / 2**30
    print(f"\nPASO 3/5 - Backup de la tarjeta")
    if usado > free_d * 0.9:
        print(f"  AVISO: D: tiene {free_d:.1f} GB libres y la tarjeta usa {usado:.1f} GB.")
        print("  El backup puede no caber. Pulsa Enter para intentar igualmente.")
        pausar()
    else:
        pausar(f"Se copiara {usado:.1f} GB de {letra}:\\ a {BACKUP_DIR}. Enter para empezar")
    dest_backup = BACKUP_DIR
    n = 1
    while dest_backup.exists():
        dest_backup = BACKUP_DIR.parent / f"surfans_backup_{n}"
        n += 1
    dest_backup.mkdir(parents=True, exist_ok=True)
    print("  Copiando (robocopy)...")
    t0 = time.time()
    if not robocopy(card_root, dest_backup):
        print("ERROR en la copia. Revisa el log de robocopy.")
        return 1
    print(f"  Backup OK en {dest_backup} ({time.time()-t0:.0f}s)")

    # ---------- 4. Formatear FAT32 en el propio Surfans ----------
    print("""
PASO 4/5 - Formatear la tarjeta a FAT32 (OBLIGATORIO para Rockbox)

  El firmware del Surfans la formatea el solo:
  1. Expulsa la tarjeta del PC (icono de expulsar).
  2. Metela en el Surfans y enciendelo con el FIRMWARE ORIGINAL
     (Power solo, o Play+Power si ya hubiera algo instalado).
  3. System Settings -> Reset -> Format TF Card.
  4. Cuando termine, APAGA el Surfans, saca la tarjeta y metela en el PC.
""")
    pausar("Pulsa Enter cuando la tarjeta formateada este de vuelta en el PC")

    # Esperar a que aparezca una FAT32 nueva
    nueva = None
    for _ in range(60):
        for l2, fs2, root2, libre2, total2 in listar_unidades():
            if l2 == "C" or l2 == "F":
                continue
            if fs2.lower() == "fat32" and abs(total2 - total) / total < 0.2:
                nueva = (l2, fs2, root2)
                break
        if nueva:
            break
        time.sleep(2)
    if not nueva:
        print("No detecte la tarjeta FAT32. Revisa la letra y pulsa Enter para reintentar.")
        pausar()
        cands2 = [c for c in detectar_surfans() if c[1].lower() == "fat32"]
        if not cands2:
            print("ERROR: sigue sin aparecer una unidad FAT32.")
            return 1
        nueva = (cands2[0][0], cands2[0][1], cands2[0][2])
    print(f"  Tarjeta detectada: {nueva[0]}:\\ ({nueva[1]})")
    card_root2 = nueva[2]

    # ---------- 5. Copiar bootloader + rockbox ----------
    print("\nPASO 5/5 - Copiando update.upt y .rockbox a la raiz de la tarjeta...")
    shutil.copy2(upt, card_root2 / "update.upt")
    dest_rb = card_root2 / ".rockbox"
    if dest_rb.exists():
        shutil.rmtree(dest_rb)
    shutil.copytree(rb, dest_rb)
    # asegurar que no quede update.upt.upt ni similar
    for f in card_root2.iterdir():
        if f.name.lower().startswith("update.upt."):
            f.unlink()
    print("  Copiado. Contenido de la raiz de la tarjeta:")
    for item in sorted(card_root2.iterdir(), key=lambda p: p.name.lower()):
        print(f"    {item.name}{'/' if item.is_dir() else ''}")

    print("""
============================================================
  ULTIMOS PASOS (en el Surfans):

  1. Expulsa la tarjeta del PC y metela en el Surfans.
  2. Enciende con el FIRMWARE ORIGINAL -> System Settings ->
     Firmware Update -> selecciona 'update.upt' -> confirma.
  3. Se reinicia en ROCKBOX. Ya puedes borrar 'update.upt'
     de la tarjeta si quieres.
  4. Controles de arranque:
       Power            -> Rockbox
       Play + Power     -> firmware original
       Vol+ + Power     -> menu bootloader

  Tu musica sigue en la tarjeta; si quieres recuperarla,
  copia {backup} -> raiz de la tarjeta formateada.
============================================================
""".format(backup=dest_backup))
    return 0


if __name__ == "__main__":
    sys.exit(main())
