# -*- mode: python ; coding: utf-8 -*-
"""
empaquetage/nkul.spec — Exécutable de NKUL (PyInstaller), 17.14.

    pyinstaller --noconfirm --clean empaquetage/nkul.spec

Produit dist/NKUL/NKUL.exe (dossier complet à copier tel quel).

Pourquoi un fichier de construction et non une ligne de commande : la ligne du
README d'avant 17.14 n'embarquait pas les DLL que Python trouve seul en code
source — lecture du code-barres des cartes (libzbar), son (PortAudio), PDF
(pdfium) — ni les dictionnaires du correcteur. L'exécutable démarrait, mais la
carte d'identité « ne chargeait plus » (rapport du 13/11).
"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files, collect_dynamic_libs, collect_submodules,
)

RACINE = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(RACINE))

binaires, donnees, caches = [], [], []


def optionnel(fonction, *args, **kwargs):
    """Une bibliothèque optionnelle absente du poste de construction n'arrête pas tout."""
    try:
        return fonction(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"  (absent du poste de construction : {args[0]} — {exc})")
        return []


# DLL chargées par ctypes/cffi : PyInstaller ne les voit pas tout seul.
for paquet in ("pyzbar", "_sounddevice_data", "pypdfium2_raw", "pypdfium2", "av", "cv2",
               "nacl", "argon2", "_cffi_backend"):
    binaires += optionnel(collect_dynamic_libs, paquet)

# Fichiers de données des bibliothèques (dictionnaires, binaires PortAudio…).
for paquet in ("spellchecker", "_sounddevice_data", "pypdfium2_raw", "qrcode", "kademlia"):
    donnees += optionnel(collect_data_files, paquet)

# Données de NKUL lui-même.
donnees += [(str(RACINE / "nkul" / "ui" / "qt" / "langues"), "nkul/ui/qt/langues")] \
    if (RACINE / "nkul" / "ui" / "qt" / "langues").exists() else []
donnees += [(str(RACINE / "docs" / "logo" / "nkul.ico"), "docs/logo")]
donnees += [(str(RACINE / "LICENCE.txt"), ".")]

# Modules importés au besoin (import différé dans les fonctions) : tous inclus.
caches += collect_submodules("nkul")
caches += ["sounddevice", "_sounddevice", "pyzbar.pyzbar", "qasync", "cbor2",
           "kademlia.network", "rpcudp", "aiohttp", "aiohttp_socks", "stem", "spellchecker",
           "pypdfium2", "argon2", "winreg"]
# Radio LoRa (17.15) : embarquée si la bibliothèque est présente sur le poste de construction.
caches += optionnel(collect_submodules, "meshtastic")
caches += optionnel(collect_submodules, "pubsub")

a = Analysis(
    [str(RACINE / "gui.py")],
    pathex=[str(RACINE)],
    binaries=binaires,
    datas=donnees,
    hiddenimports=caches,
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="NKUL",
    icon=str(RACINE / "docs" / "logo" / "nkul.ico"),
    console=False,
    # UPX compresse les DLL… et déclenche des faux positifs d'antivirus.
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="NKUL")
