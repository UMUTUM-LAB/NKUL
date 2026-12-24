"""
autotest.py — Épreuve du noyau sur l'appareil lui-même.

Lancée par la version d'essai de l'APK (et par les tests sur PC), elle démarre
deux nœuds réels dans le même processus — « Alpha » par la passerelle, comme
l'interface, et « Bêta » à côté —, les relie par la boucle locale et parcourt la
messagerie : identité, ajout par carte, code de vérification, message, accusé,
éphémère, groupe, commande de console. Chaque étape écrit une ligne
« AUTOTEST <étape> = <verdict> » que l'émulateur relève dans le journal.

Auteur : Metsiem Éric Gabriel
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path

from . import pont


def _log(etape: str, verdict: str, sortie) -> None:
    ligne = f"AUTOTEST {etape} = {verdict}"
    sortie.append(ligne)
    print(ligne, flush=True)


def _ton(frequence: int, n: int = 320, amplitude: int = 8000) -> bytes:
    import math
    import struct
    return b"".join(struct.pack("<h", int(amplitude * math.sin(2 * math.pi * frequence * i / 16000)))
                    for i in range(n))


def _fort(pcm: bytes) -> bool:
    import struct
    if len(pcm) < 2:
        return False
    ech = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2])
    return max(abs(e) for e in ech) > 1000


def _eprouver_appel(pont, j, bk, beta, beta_f, beta_id) -> str:
    import threading

    class Source:
        peripherique = "essai"

        def __init__(self):
            self.rappel = None

        def demarrer(self, rappel):
            self.rappel = rappel
            ton = _ton(660)

            def pousser():
                while self.rappel is not None:
                    self.rappel(ton)
                    time.sleep(0.02)
            threading.Thread(target=pousser, daemon=True).start()

        def arreter(self):
            self.rappel = None

    class Sortie:
        peripherique = "essai"

        def __init__(self):
            self.fournir, self.fortes = None, 0

        def demarrer(self, fournir):
            self.fournir = fournir

            def tirer():
                while self.fournir is not None:
                    if _fort(self.fournir(640)):
                        self.fortes += 1
                    time.sleep(0.02)
            threading.Thread(target=tirer, daemon=True).start()

        def arreter(self):
            self.fournir = None

    sortie_beta = Sortie()
    bk._source_micro, bk._sortie_son, bk._sonder_micros = Source(), sortie_beta, (lambda: [])

    def decrocher(peer=None, session=None, **_):
        import asyncio
        asyncio.ensure_future(bk.answer_call(session.call_id, True))
    beta_f(lambda: bk.bus.subscribe("call.incoming", decrocher))

    r = j(pont.appeler(beta_id))
    if not r.get("ok"):
        return f"échec {r.get('erreur')}"
    actif = None
    for _ in range(40):
        a = j(pont.appel_en_cours()).get("appel")
        if a and a.get("actif"):
            actif = a
            break
        time.sleep(0.25)
    if actif is None:
        j(pont.raccrocher(""))
        return "échec (jamais actif)"

    def codec(k):
        session = k.active_call()
        voix = (getattr(session, "media", None) or {}).get("audio") if session else None
        return "opus" if voix is not None and voix.opus_sortant else "pcm"
    codec_alpha = pont._dans_boucle(codec, pont._noyau())

    # Le « moteur Kotlin » d'Alpha : 3 s de voix envoyée et de son reçu
    ton, entendues = _ton(440), 0
    for _ in range(150):
        pont.audio_micro(ton)
        if _fort(pont.audio_son(640)):
            entendues += 1
        time.sleep(0.02)
    j(pont.raccrocher(actif["call_id"]))
    time.sleep(0.5)
    fini = not (j(pont.appel_en_cours()).get("appel") or {}).get("actif")
    historique = j(pont.historique_appels("", 5)).get("appels") or []
    inscrit = bool(historique) and historique[0].get("issue") == "terminé"
    if entendues > 10 and sortie_beta.fortes > 10 and fini and inscrit:
        return (f"ok ({codec_alpha} · Alpha entend {entendues} trames, Bêta {sortie_beta.fortes} · "
                f"historique : {historique[0]['issue']} {historique[0]['duree_s']} s)")
    return (f"échec (Alpha entend {entendues}, Bêta {sortie_beta.fortes}, raccroché {fini}, "
            f"historique {historique[:1]})")


def _eprouver_appel_video(pont, j, bk, beta_id) -> str:
    """
    Appel vidéo : Alpha (moteur Kotlin simulé par la passerelle) et Bêta
    échangent des images JPEG dans les deux sens, au format « v2 » du PC.
    """
    import os
    import threading
    from . import video
    bk._fabrique_video = lambda s, b, voix=None: video.VideoAndroid(s, b, voix=voix, globale=False)
    image_a = b"\xff\xd8" + os.urandom(9000) + b"\xff\xd9"   # plusieurs fragments
    image_b = b"\xff\xd8" + os.urandom(3000) + b"\xff\xd9"
    r = j(pont.appeler(beta_id, True))
    if not r.get("ok"):
        return f"échec {r.get('erreur')}"
    actif = None
    for _ in range(40):
        a = j(pont.appel_en_cours()).get("appel")
        if a and a.get("actif") and video.ACTIVE is not None:
            actif = a
            break
        time.sleep(0.25)
    if actif is None or not actif.get("video"):
        j(pont.raccrocher(""))
        return f"échec (appel vidéo jamais actif : {actif})"

    arret = threading.Event()
    recues_beta = {"n": 0, "intactes": 0}

    def camera_beta():
        while not arret.is_set():
            s = bk.active_call()
            v = (getattr(s, "media", None) or {}).get("video") if s else None
            if v is not None:
                v.image_camera(image_b)
                rang, img = v.image_distante(recues_beta["n"])
                if img is not None:
                    recues_beta["n"] = rang
                    recues_beta["intactes"] += img == image_a
            time.sleep(0.07)
    threading.Thread(target=camera_beta, daemon=True).start()

    rang, intactes, consignes = 0, 0, set()
    for _ in range(45):
        consignes.add(pont.video_camera(image_a))
        reponse = pont.video_image(rang)
        if reponse is not None:
            rang = reponse[0]
            intactes += bytes(reponse[1]) == image_b
        time.sleep(0.07)
    coupe = j(pont.appel_camera(True)).get("coupee")
    en_pause = pont.video_camera(image_a) == "0,0,0"
    arret.set()
    j(pont.raccrocher(actif["call_id"]))
    time.sleep(0.5)
    v_alpha = video.ACTIVE
    bk._fabrique_video = None
    if intactes > 5 and recues_beta["intactes"] > 5 and coupe and en_pause and v_alpha is None:
        return (f"ok (Alpha reçoit {intactes} images, Bêta {recues_beta['intactes']} · "
                f"consigne {sorted(consignes)[-1]} · caméra coupée = pause)")
    return (f"échec (Alpha {intactes}, Bêta {recues_beta['intactes']}, consignes {consignes}, "
            f"coupée {coupe}/{en_pause}, libérée {v_alpha is None})")


def _eprouver_fichiers(pont, j, bk, beta, beta_id, base) -> str:
    from pathlib import Path
    alpha_id = j(pont.moi()).get("peer_id")
    photo = Path(base) / "photo-essai.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0" + bytes(range(256)) * 40 + b"\xff\xd9")
    beta(bk.send_file(alpha_id, photo))
    recu = None
    for _ in range(60):
        elements = j(pont.fil(beta_id)).get("fil") or []
        recu = next((e for e in elements if e.get("genre") == "fichier" and not e.get("sortant")), None)
        if recu and recu.get("etat") == "complet":
            break
        time.sleep(0.25)
    if not recu or recu.get("etat") != "complet":
        return f"échec réception ({recu and recu.get('etat')})"
    if Path(recu["chemin"]).read_bytes() != photo.read_bytes():
        return "échec (contenu différent)"
    vocal = Path(base) / "vocal-essai.ogg"
    vocal.write_bytes(b"OggS" + bytes(2000))
    r = j(pont.envoyer_media(beta_id, str(vocal), "vocal", 4.2, ""))
    if not r.get("ok"):
        return f"échec vocal ({r.get('erreur')})"
    return f"ok (photo reçue {recu['taille']} octets · vocal envoyé)"


def _eprouver_outils(pont, j, bk, beta, beta_id, base, totem) -> str:
    """
    Lot « outils » : sauvegarde et restauration, groupe complet (invitation,
    fichier et vocal dans le groupe, renommer), recherche, archives, corbeille,
    catégories, ne pas déranger, partage par lien, clés, anonymat.
    """
    from pathlib import Path
    notes, echecs = [], []

    def verifier(nom, condition, detail=""):
        (notes if condition else echecs).append(nom + ("" if condition else f" ({detail})"))

    # Sauvegarde, puis restauration sur un « nouveau téléphone » (dossier vierge)
    fichier = Path(base) / "essai.nkulsave"
    r = j(pont.sauvegarder(str(fichier), "phrase-de-sauvegarde-essai", True))
    verifier("sauvegarde", r.get("ok") and fichier.stat().st_size > 1000, r.get("erreur"))
    r = j(pont.sauvegardes())
    verifier("liste_sauvegardes", r.get("ok"), r.get("erreur"))
    r = j(pont.restaurer(str(fichier), "mauvaise-phrase-xxxxx"))
    verifier("phrase_refusee", not r.get("ok"), "acceptée à tort")
    r = j(pont.restaurer(str(fichier), "phrase-de-sauvegarde-essai"))
    from nkul.core.storage import sauvegarde as _s
    dossier_alpha = Path(base) / "alpha"
    verifier("restauration_preparee", r.get("ok") and _s.restauration_en_attente(dossier_alpha.resolve()), r.get("erreur"))
    import shutil
    shutil.rmtree(_s._dossier_attente(dossier_alpha.resolve()), ignore_errors=True)   # ne pas l'appliquer pour de vrai
    neuf = Path(base) / "telephone-neuf"
    r = j(pont.restaurer_initial(str(neuf), str(fichier), "phrase-de-sauvegarde-essai"))
    verifier("restauration_initiale", r.get("ok") and (neuf / "identity.key").is_file(), r.get("erreur"))

    # Groupe complet : Bêta invité et membre, fichier et vocal dans le groupe
    gid = next((g["group_id"] for g in j(pont.groupes()).get("groupes", []) if g["nom"] == "autotest"), "")
    r = j(pont.inviter(gid, json.dumps([beta_id])))
    verifier("invitation_remise", r.get("ok") and r.get("remises"), r)
    en_attente = False
    for _ in range(20):
        if gid in bk.groups._pending_invites:
            en_attente = True
            break
        time.sleep(0.25)
    verifier("invitation_recue", en_attente)
    try:
        g_beta = beta(_rejoindre(bk, gid, totem))
    except Exception as e:  # noqa: BLE001
        g_beta = None
        echecs.append(f"rejoindre ({e})")
    for _ in range(20):
        fiche = j(pont.groupe(gid)).get("groupe") or {}
        if len(fiche.get("membres", [])) >= 2:
            break
        time.sleep(0.25)
    verifier("membres", len(fiche.get("membres", [])) >= 2 or g_beta is not None, fiche)
    doc = Path(base) / "compte-rendu.txt"
    doc.write_text("Réunion du groupe.\n" * 50)
    r = j(pont.envoyer_fichier_groupe(gid, str(doc)))
    verifier("fichier_groupe", r.get("ok") and r.get("proposes"), r.get("erreur") or r.get("echecs"))
    vocal = Path(base) / "vocal-groupe.ogg"
    vocal.write_bytes(b"OggS" + bytes(3000))
    r = j(pont.envoyer_media_groupe(gid, str(vocal), "vocal", 3.0, ""))
    verifier("vocal_groupe", r.get("ok"), r.get("erreur"))
    fil = j(pont.fil_groupe(gid)).get("fil") or []
    verifier("fil_groupe", sum(1 for e in fil if e.get("genre") == "fichier") >= 2, [e.get("genre") for e in fil])
    r = j(pont.renommer_groupe(gid, "autotest-renommé"))
    verifier("renommer_groupe", r.get("ok") and j(pont.groupe(gid))["groupe"]["nom"] == "autotest-renommé", r)

    # Accusé d'ouverture pour une photo (pas seulement les vocaux)
    photo = next((e for e in (j(pont.fil(beta_id)).get("fil") or [])
                  if e.get("genre") == "fichier" and e.get("sens") == "in" and e.get("etat") == "complet"), None)
    if photo is None:
        echecs.append("accuse_photo (aucune photo reçue)")
    else:
        j(pont.media_ecoute(photo["transfer_id"]))
        vu = False
        for _ in range(20):
            t_beta = bk.transfers.get(photo["transfer_id"])
            if t_beta is not None and t_beta.lu_a:
                vu = True
                break
            time.sleep(0.25)
        verifier("accuse_photo", vu)

    # Ajout d'un pair injoignable : réponse rapide, avec la raison
    debut = time.monotonic()
    r = j(pont.ajouter("Fantôme", "ab" * 32, "127.0.0.1:9"))
    verifier("diagnostic_injoignable", r.get("ok") and r.get("joignable") is False and r.get("raison")
             and time.monotonic() - debut < 8, (r, round(time.monotonic() - debut, 1)))

    # Recherche
    j(pont.envoyer(beta_id, "le baobab de Douala"))
    time.sleep(0.5)
    res = j(pont.chercher("baobab")).get("resultats") or []
    verifier("recherche", any("baobab" in x.get("texte", "") for x in res), len(res))

    # Sélection : un message et un fichier supprimés d'un coup (de ce téléphone seulement)
    fil_pair = j(pont.fil(beta_id)).get("fil") or []
    msg = next((e for e in fil_pair if e.get("genre") == "message"), None)
    fic = next((e for e in fil_pair if e.get("genre") == "fichier" and e.get("sens") == "in"), None) \
        or next((e for e in fil_pair if e.get("genre") == "fichier"), None)
    choix = [x for x in ([msg["id"]] if msg else []) + ([f"fichier:{fic['transfer_id']}"] if fic else [])]
    r = j(pont.supprimer_selection(json.dumps(choix)))
    reste = j(pont.fil(beta_id)).get("fil") or []
    partis = not any(e.get("id") == (msg or {}).get("id") for e in reste if e.get("genre") == "message") and \
        not any(e.get("transfer_id") == (fic or {}).get("transfer_id") for e in reste if e.get("genre") == "fichier")
    verifier("selection", r.get("ok") and len(choix) == 2 and r.get("supprimes") == 2 and partis,
             (r, len(choix), partis))

    # Authentifier (bouton du PC) puis fermer la session
    fiche = next((c for c in j(pont.contacts()).get("contacts", []) if c["peer_id"] == beta_id), {})
    verifier("lien_expose", fiche.get("lien") in ("connecté", "authentifié", "joignable"), fiche.get("lien"))
    j(pont.fermer_session(beta_id))
    lien_apres = next((c for c in j(pont.contacts()).get("contacts", []) if c["peer_id"] == beta_id), {}).get("lien")
    r = j(pont.authentifier(beta_id))
    authentifie = False
    for _ in range(40):
        c = next((c for c in j(pont.contacts()).get("contacts", []) if c["peer_id"] == beta_id), {})
        if c.get("authentifie"):
            authentifie = True
            break
        time.sleep(0.25)
    verifier("authentifier", lien_apres == "joignable" and r.get("ok") and authentifie, (lien_apres, r, authentifie))

    # Catégories, archives, corbeille
    j(pont.ranger(beta_id, "Famille"))
    verifier("categorie", "Famille" in j(pont.categories()).get("categories", []))
    j(pont.archiver(beta_id))
    verifier("archive", any(a.get("peer_id") == beta_id for a in j(pont.archives()).get("archives", [])))
    j(pont.desarchiver(beta_id))
    verifier("desarchive", not any(a.get("peer_id") == beta_id for a in j(pont.archives()).get("archives", [])))

    # Ne pas déranger
    verifier("silence", j(pont.silence(True)).get("actif") is True and j(pont.silence(False)).get("actif") is False)

    # Partage par lien : Alpha sert, Bêta télécharge par le lien
    gros = Path(base) / "partage.bin"
    gros.write_bytes(os.urandom(300_000))
    r = j(pont.partage_creer(str(gros)))
    lien = r.get("lien", "")
    verifier("partage_creer", r.get("ok") and lien, r.get("erreur"))
    if lien:
        try:
            p_beta = beta(_ouvrir_partage(bk, lien))
            fini = False
            for _ in range(80):
                if p_beta.complet:
                    fini = True
                    break
                time.sleep(0.25)
            verifier("partage_telecharge", fini and Path(p_beta.chemin).read_bytes() == gros.read_bytes(),
                     getattr(p_beta, "etat", "?"))
        except Exception as e:  # noqa: BLE001
            echecs.append(f"partage_telecharge ({e})")
    verifier("partages", len(j(pont.partages()).get("partages", [])) >= 1)

    # Sécurité avancée (sans le bouton panique, qui viderait l'épreuve)
    verifier("cles", j(pont.renouveler_cles("")).get("ok"))
    verifier("anonymat", "actif" in (j(pont.anonymat()).get("anonymat") or {}))
    verifier("reseau_local", j(pont.reseau_local()).get("ok"))

    # Relais Internet (17.18) : carte relais, état, test d'un relais injoignable
    verifier("relais_etat", j(pont.relais_etat()).get("ok"))
    verifier("carte_relais_refusee", not j(pont.ajouter_relais("n'importe quoi")).get("ok"))
    faux = "nkul-relais:" + "ab" * 32 + "@127.0.0.1:9"
    r = j(pont.ajouter_relais(faux))
    verifier("carte_relais", r.get("ok") and r.get("entree") in j(pont.relais_etat()).get("serveurs", []),
             r.get("erreur"))
    r = j(pont.tester_relais(r.get("entree") or ""))
    verifier("relais_injoignable", not r.get("ok") and r.get("etape") == "connexion", r)
    j(pont.retirer_relais("ab" * 32 + "@127.0.0.1:9"))
    verifier("relais_retire", not j(pont.relais_etat()).get("serveurs"))

    if echecs:
        return "échec : " + " ; ".join(echecs) + f"  (réussis : {len(notes)})"
    return f"ok ({len(notes)} vérifications : " + ", ".join(notes) + ")"


async def _rejoindre(bk, nom, totem):
    g = bk.groups.join_group(nom, totem)
    bk.groups_repo.save(g)
    return g


async def _ouvrir_partage(bk, lien):
    return bk.essaim.ouvrir(lien, devenir_source=False)


def lancer(dossier_base: str = "", port_base: int = 18950) -> str:
    """Rend le relevé complet (une ligne par étape) ; « AUTOTEST fin » à la fin."""
    sortie: list[str] = []
    base = Path(dossier_base) if dossier_base else Path(tempfile.mkdtemp(prefix="nkul-autotest-"))
    shutil.rmtree(base, ignore_errors=True)
    # Un reste de l'essai précédent (fichier encore ouvert) ne doit pas l'arrêter :
    # essai sur émulateur du 20/12, « FileExistsError: …/cache/autotest ».
    if base.exists():
        base = base.with_name(f"{base.name}-{os.getpid()}-{int(time.time())}")
    base.mkdir(parents=True, exist_ok=True)
    beta_noyau = {}

    def j(texte):
        return json.loads(texte)

    try:
        # 1. Les bibliothèques natives du noyau sont-elles là ?
        import nacl.public  # noqa: F401
        import cryptography  # noqa: F401
        import cbor2  # noqa: F401
        import aiohttp  # noqa: F401
        try:
            import argon2  # noqa: F401
            kdf = "argon2id"
        except ImportError:
            kdf = "pbkdf2 (argon2 absent)"
        _log("bibliotheques", f"ok ({kdf})", sortie)

        # 2. Alpha, par la passerelle — exactement comme l'interface
        r = j(pont.ouvrir(str(base / "alpha"), "phrase-autotest-alpha-1", "Alpha", port_base))
        _log("ouverture", "ok" if r.get("ok") else f"échec {r.get('erreur')}", sortie)
        if not r.get("ok"):
            return "\n".join(sortie)
        alpha_id = r["peer_id"]

        # 3. Bêta, un second nœud réel dans sa propre boucle
        pret = threading.Event()

        def fil_beta():
            boucle = asyncio.new_event_loop()
            asyncio.set_event_loop(boucle)
            from nkul.core.kernel import ConfigManager, Kernel
            cfg = ConfigManager({"node": {"alias": "Bêta"},
                                 "network": {"dht_port": port_base + 1, "transport_port": port_base + 1001,
                                             "enable_dht": False, "enable_ipfs_discovery": False,
                                             "enable_lan_discovery": False, "stun_servers": []},
                                 "ipfs": {"enabled": False}})
            k = Kernel(cfg, base / "beta")
            boucle.run_until_complete(k.boot("phrase-autotest-beta-22"))
            boucle.run_until_complete(k.start_background())
            beta_noyau["k"], beta_noyau["boucle"] = k, boucle
            pret.set()
            boucle.run_forever()
        threading.Thread(target=fil_beta, daemon=True).start()
        pret.wait(90)
        bk, bb = beta_noyau["k"], beta_noyau["boucle"]

        def beta(coro, delai=30):
            return asyncio.run_coroutine_threadsafe(coro, bb).result(delai)

        def beta_f(f, *a):
            async def g():
                return f(*a)
            return beta(g())
        _log("second_noeud", "ok", sortie)

        # 4. Ajout par la carte de Bêta (le texte du QR)
        from nkul.services import identity_card as ic
        carte_beta = beta_f(lambda: ic.build(bk.identity, "Bêta", f"127.0.0.1:{port_base + 1001}"))
        r = j(pont.importer_carte(carte_beta, "Bêta"))
        _log("carte", "ok" if r.get("ok") else f"échec {r.get('erreur')}", sortie)
        beta_id = bk.identity.peer_id
        beta_f(lambda: bk.registry.add(alpha_id, endpoint=f"127.0.0.1:{port_base + 1000}", source="manuel"))
        time.sleep(2.5)

        # 5. Authentification
        ok = False
        for _ in range(20):
            c = j(pont.contact(beta_id)).get("contact") or {}
            if c.get("authentifie"):
                ok = True
                break
            time.sleep(1)
        _log("authentification", "ok" if ok else "échec", sortie)

        # 6. Code de vérification : les deux côtés voient les mêmes six mots
        mots_a = j(pont.code_verification(beta_id)).get("mots")
        from nkul.core.crypto import sas
        mots_b = beta_f(sas.sas_words, bk.identity, alpha_id)
        _log("verification", "ok" if mots_a and mots_a == mots_b else f"échec {mots_a} / {mots_b}", sortie)
        pont.approuver(beta_id)

        # 7. Message d'Alpha à Bêta, et accusé de remise
        r = j(pont.envoyer(beta_id, "Bonjour Bêta, ceci est l'autotest Android."))
        recu = False
        for _ in range(20):
            hist = beta_f(lambda: bk.messages.conversation(alpha_id, limit=5))
            if any("autotest Android" in m.content for m in hist):
                recu = True
                break
            time.sleep(0.5)
        _log("message", "ok" if recu else f"échec {r}", sortie)
        remis = False
        for _ in range(20):
            msgs = j(pont.conversation(beta_id)).get("messages", [])
            if any(m["sortant"] and m["remis"] for m in msgs):
                remis = True
                break
            time.sleep(0.5)
        _log("accuse", "ok" if remis else "échec", sortie)

        # 8. Réponse de Bêta, vue par Alpha et signalée en événement
        dernier = j(pont.evenements(0)).get("dernier", 0)
        beta(bk.send_text(alpha_id, "Bien reçu, Alpha."))
        evt = False
        for _ in range(20):
            ev = j(pont.evenements(dernier)).get("evenements", [])
            if any(e["type"] == "message.received" for e in ev):
                evt = True
                break
            time.sleep(0.5)
        _log("reception", "ok" if evt else "échec", sortie)

        # 9. Éphémère
        r = j(pont.ephemere(beta_id, 300))
        _log("ephemere", "ok" if r.get("ok") else f"échec {r.get('erreur')}", sortie)

        # 10. Groupe par la console
        totem = j(pont.engendrer_totem()).get("totem", "")
        r = j(pont.creer_groupe("autotest", totem))
        g = j(pont.groupes()).get("groupes", [])
        _log("groupe", "ok" if any(x["nom"] == "autotest" for x in g) else f"échec {r}", sortie)

        # 11. Une commande de console quelconque
        r = j(pont.commande("/status"))
        _log("console", "ok" if r.get("ok") and "Identifiant" in r.get("sortie", "") else f"échec {r}", sortie)

        # 12. Carte en image (Pillow)
        r = j(pont.carte(str(base / "carte.png")))
        _log("carte_image", "ok" if r.get("image") else "texte seul (Pillow absent)", sortie)

        # 13. Appel vocal : Alpha appelle, Bêta décroche, la voix passe dans
        # les deux sens. Le micro et le haut-parleur d'Alpha sont alimentés
        # par la passerelle, comme le fait le moteur audio Kotlin.
        _log("appel", _eprouver_appel(pont, j, bk, beta, beta_f, beta_id), sortie)

        # 14. Fichiers : Bêta envoie une photo à Alpha (réception côté Android),
        # Alpha envoie un message vocal à Bêta (manifeste fourni par le téléphone).
        _log("fichiers", _eprouver_fichiers(pont, j, bk, beta, beta_id, base), sortie)

        # 15. Appel vidéo : images JPEG dans les deux sens, caméra coupée.
        _log("appel_video", _eprouver_appel_video(pont, j, bk, beta_id), sortie)

        # 16. Outils : sauvegarde, groupe complet, recherche, rangement, partage…
        _log("outils", _eprouver_outils(pont, j, bk, beta, beta_id, base, totem), sortie)
    except Exception as e:  # noqa: BLE001
        import traceback
        _log("exception", f"{e.__class__.__name__}: {e} | {traceback.format_exc(limit=3)!r}", sortie)
    finally:
        try:
            pont.fermer()
        except Exception:  # noqa: BLE001
            pass
        if beta_noyau.get("k"):
            try:
                asyncio.run_coroutine_threadsafe(beta_noyau["k"].shutdown(), beta_noyau["boucle"]).result(20)
            except Exception:  # noqa: BLE001
                pass
            beta_noyau["boucle"].call_soon_threadsafe(beta_noyau["boucle"].stop)
        echecs = [s for s in sortie if " = ok" not in s and "texte seul" not in s]
        _log("bilan", "ok" if not echecs else f"{len(echecs)} échec(s)", sortie)
        _log("fin", "terminé", sortie)
    return "\n".join(sortie)
