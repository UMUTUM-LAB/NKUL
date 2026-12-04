"""
tests/integration/test_correctifs_17141.py — Fabrication de l'exécutable (17.14.1).

Remarque de l'auteur (20/11) : « J'ai déjà un environnement qui permet
d'exécuter nkul. Ton fichier qui transforme en exe devrait prendre en compte
cet environnement au lieu de tout télécharger ! »

Les scripts .bat ne s'exécutent pas sous Linux : ces tests en vérifient le
contenu — l'ordre de recherche, et l'absence de toute installation des
bibliothèques de NKUL par build_exe.bat.
"""

from pathlib import Path

RACINE = Path(__file__).resolve().parents[2] / "empaquetage"


def _lignes(nom):
    texte = (RACINE / nom).read_bytes().decode("utf-8")
    assert "\r\n" in texte and "\n" not in texte.replace("\r\n", ""), "fins de ligne Windows (CRLF)"
    return [l for l in texte.split("\r\n") if not l.lower().startswith("rem") and l.strip()]


def test_build_exe_reutilise_l_environnement_existant():
    code = "\n".join(_lignes("build_exe.bat"))
    assert "requirements.txt" not in code, "n'installe plus les bibliothèques de NKUL"
    assert "venv .venv-construction" not in code, "ne crée plus d'environnement"
    commandes = "\n".join(l for l in code.splitlines() if not l.lstrip().startswith("echo"))
    assert commandes.count("pip install") == 1 and "pip install pyinstaller" in commandes, \
        "seul PyInstaller est installé, et seulement s'il manque"
    # Ordre de recherche : argument, environnement activé, dossier de NKUL, système.
    positions = [code.index(m) for m in ('"%~1"', "VIRTUAL_ENV", "CONDA_PREFIX",
                                         "(.venv venv env)", "py -3", "python -c")]
    assert positions == sorted(positions)
    # PyInstaller tourne DANS cet environnement (ses bibliothèques sont embarquées).
    assert '"%PY%" -m PyInstaller --noconfirm' in code
    # L'environnement est vérifié avant la construction.
    assert code.index("import nacl, cbor2, aiohttp, cryptography, PyQt5, qasync") \
        < code.index("-m PyInstaller --noconfirm")


def test_lancer_nkul_reutilise_aussi_l_environnement():
    code = "\n".join(_lignes("lancer_nkul.bat"))
    etiquette = code.index("\n:installer")
    assert code.index("VIRTUAL_ENV") < etiquette
    assert code.index("import nacl, cbor2, aiohttp, cryptography, PyQt5, qasync") < etiquette
    assert etiquette < code.index("requirements.txt"), "installation en dernier recours"


def test_blocs_sans_parentheses_fragiles():
    """
    Un chemin comme « C:\\Program Files (x86)\\… » dans un bloc ( … ) de cmd.exe
    casse le script : les chemins variables n'apparaissent jamais dans un bloc.
    """
    for nom in ("build_exe.bat", "lancer_nkul.bat"):
        profondeur = 0
        for ligne in _lignes(nom):
            if ligne.lstrip().startswith("echo"):
                continue
            avant = profondeur
            profondeur += ligne.count("(") - ligne.count(")") if ligne.rstrip().endswith("(") \
                or ligne.strip() == ")" else 0
            if avant > 0:
                assert "%PY%" not in ligne and "%~1" not in ligne, f"{nom} : {ligne}"
