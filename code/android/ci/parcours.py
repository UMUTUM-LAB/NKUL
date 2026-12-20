"""
parcours.py — Parcours de l'interface sur l'émulateur de GitHub Actions.

Pilote l'application comme le ferait une personne (adb + uiautomator) : création
de l'identité, liste des discussions, carte, ajout, réglages, console. Chaque
écran est photographié ; chaque étape écrit « PARCOURS <étape> = <verdict> ».

Usage : python3 parcours.py <paquet> <dossier-des-captures>
"""
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PAQUET = sys.argv[1] if len(sys.argv) > 1 else "cm.umutum.nkul.essai"
SORTIE = Path(sys.argv[2] if len(sys.argv) > 2 else "captures")
SORTIE.mkdir(parents=True, exist_ok=True)
releve = []


def adb(*args, texte=True):
    r = subprocess.run(["adb", *args], capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace") if texte else r.stdout


def noter(etape, verdict):
    ligne = f"PARCOURS {etape} = {verdict}"
    releve.append(ligne)
    print(ligne, flush=True)


def ecran():
    adb("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    xml = adb("exec-out", "cat", "/sdcard/ui.xml")
    try:
        return ET.fromstring(xml[xml.index("<"):])
    except Exception:
        return None


def noeuds(racine):
    return [] if racine is None else list(racine.iter("node"))


def centre(n):
    x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
    return (x1 + x2) // 2, (y1 + y2) // 2


def chercher(texte=None, desc=None, classe=None, delai=20.0, contient=True):
    fin = time.time() + delai
    while time.time() < fin:
        for n in noeuds(ecran()):
            t, d = n.get("text", ""), n.get("content-desc", "")
            if texte is not None and ((texte in t) if contient else t == texte):
                return n
            if desc is not None and desc.lower() in d.lower():
                return n
            if classe is not None and texte is None and desc is None and n.get("class") == classe:
                return n
        time.sleep(1)
    return None


def toucher(n):
    x, y = centre(n)
    adb("shell", "input", "tap", str(x), str(y))
    time.sleep(1.2)


def saisir(t):
    adb("shell", "input", "text", t.replace(" ", "%s"))
    time.sleep(0.6)


def photo(nom):
    (SORTIE / f"{nom}.png").write_bytes(adb("exec-out", "screencap", "-p", texte=False))


def retour():
    adb("shell", "input", "keyevent", "4")
    time.sleep(1.5)


def menu(entree):
    plus = chercher(desc="More options", delai=8) or chercher(desc="Plus d'options", delai=2)
    if plus is None:
        return False
    toucher(plus)
    n = chercher(texte=entree, delai=8)
    if n is None:
        retour()
        return False
    toucher(n)
    return True


def main():
    adb("shell", "pm", "grant", PAQUET, "android.permission.POST_NOTIFICATIONS")
    adb("shell", "am", "force-stop", PAQUET)
    adb("shell", "am", "start", "-n", f"{PAQUET}/cm.umutum.nkul.MainActivity")
    if chercher(texte="Créer votre identité", delai=60) is None:
        photo("01-accueil")
        noter("accueil", "échec (écran de création absent)")
        return
    photo("01-accueil")
    noter("accueil", "ok")

    champs = [n for n in noeuds(ecran()) if n.get("class") == "android.widget.EditText"]
    if len(champs) < 3:
        noter("creation", f"échec ({len(champs)} champ(s))")
        return
    # L'écran est relu avant chaque champ : le clavier qui s'ouvre fait défiler
    # la page, et les positions lues au départ visaient toutes le premier champ
    # (essai du 20/12 : les trois textes tapés dans le champ du nom).
    for rang, valeur in enumerate(["Aicha", "tambour-wouri-2026-essai", "tambour-wouri-2026-essai"]):
        champs = [n for n in noeuds(ecran()) if n.get("class") == "android.widget.EditText"]
        if len(champs) <= rang:
            noter("creation", f"échec (champ {rang + 1} introuvable)")
            return
        toucher(champs[rang])
        saisir(valeur)
        adb("shell", "input", "keyevent", "111")  # ferme le clavier avant le champ suivant
        time.sleep(0.8)
    adb("shell", "input", "keyevent", "111")      # ferme le clavier
    time.sleep(1)
    b = chercher(texte="Créer mon identité", delai=5)
    if b is None:
        noter("creation", "échec (bouton absent)")
        return
    toucher(b)
    if chercher(texte="Discussions", delai=120) is None:
        photo("02-discussions")
        noter("creation", "échec (liste des discussions absente)")
        return
    time.sleep(2)
    photo("02-discussions")
    noter("creation", "ok")

    n = chercher(texte="Montrer ma carte", delai=10)
    if n is not None:
        toucher(n)
        ok = chercher(texte="Empreinte", delai=30) is not None
        time.sleep(2)
        photo("03-carte")
        noter("carte", "ok" if ok else "échec")
        retour()
    else:
        noter("carte", "échec (bouton absent)")

    n = chercher(texte="Ajouter un correspondant", delai=10)
    if n is not None:
        toucher(n)
        ok = chercher(texte="Scanner sa carte", delai=20) is not None
        photo("04-ajout")
        noter("ajout", "ok" if ok else "échec")
        retour()
    else:
        noter("ajout", "échec (bouton absent)")

    if menu("Réglages"):
        ok = chercher(texte="Adresse cachée", delai=20) is not None
        time.sleep(2)
        photo("05-reglages")
        noter("reglages", "ok" if ok else "échec")
        retour()
    else:
        noter("reglages", "échec (menu)")

    if menu("Console"):
        champ = chercher(classe="android.widget.EditText", delai=10)
        if champ is not None:
            toucher(champ)
            saisir("/status")
            b = chercher(texte="Exécuter", delai=5)
            if b is not None:
                toucher(b)
            ok = chercher(texte="Identifiant", delai=30) is not None
            adb("shell", "input", "keyevent", "111")
            time.sleep(1)
            photo("06-console")
            noter("console", "ok" if ok else "échec")
        else:
            noter("console", "échec (champ absent)")
        retour()
    else:
        noter("console", "échec (menu)")

    n = chercher(texte="Groupes", contient=False, delai=10)
    if n is not None:
        toucher(n)
        time.sleep(2)
        photo("07-groupes")
        noter("groupes", "ok" if chercher(texte="Créer un groupe", delai=10) else "échec")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        noter("exception", f"{e.__class__.__name__}: {e}")
    (SORTIE / "parcours.txt").write_text("\n".join(releve) + "\n", encoding="utf-8")
    print("PARCOURS fin = terminé", flush=True)
