"""
pont.py — Passerelle entre le noyau NKUL et l'interface Android.

L'interface Kotlin appelle ces fonctions par Chaquopy. Toutes sont synchrones,
rapides, et rendent du JSON (une chaîne) : l'interface n'a jamais à manipuler
d'objet Python. Le noyau, lui, tourne dans sa propre boucle asyncio, sur un fil
dédié, exactement comme sous Windows et Linux : même code, même protocole,
mêmes garanties.

Les événements du noyau (message reçu, accusé, correspondant authentifié…)
sont recopiés dans une file numérotée que l'interface relève par
``evenements(depuis)``. Aucun rappel de Python vers Kotlin : c'est plus simple
et ne peut pas bloquer l'interface.

Auteur : Metsiem Éric Gabriel
"""
from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import shlex
import os
import threading
import time
import traceback
from pathlib import Path

VERSION_PONT = "1.0"
DELAI_S = 30.0

_etat = {
    "boucle": None, "fil": None, "noyau": None, "dossier": None,
    "registre": None, "console": None, "rapport": None, "demarrage": None,
}
_evenements: collections.deque = collections.deque(maxlen=500)
_seq = [0]
_verrou = threading.Lock()


# ------------------------------------------------------------------ outils
def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _ok(**donnees) -> str:
    return _json({"ok": True, **donnees})


def _err(message: str, **donnees) -> str:
    return _json({"ok": False, "erreur": message, **donnees})


def _noyau():
    k = _etat["noyau"]
    if k is None:
        raise RuntimeError("Le nœud n'est pas ouvert.")
    return k


def _executer(coro, delai: float = DELAI_S):
    """Exécute une coroutine dans la boucle du noyau et attend son résultat."""
    boucle = _etat["boucle"]
    if boucle is None:
        raise RuntimeError("Le nœud n'est pas ouvert.")
    return asyncio.run_coroutine_threadsafe(coro, boucle).result(delai)


def _dans_boucle(fonction, *args, **kwargs):
    """Exécute une fonction ordinaire dans le fil du noyau (accès sûr à son état)."""
    async def _f():
        return fonction(*args, **kwargs)
    return _executer(_f())


def _protege(fonction):
    """Toute exception devient une réponse d'erreur lisible : l'interface ne plante pas."""
    def enveloppe(*args, **kwargs):
        try:
            return fonction(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            _noter("erreur", fonction=fonction.__name__, detail=str(e),
                   trace=traceback.format_exc(limit=4))
            return _err(str(e) or e.__class__.__name__)
    enveloppe.__name__ = fonction.__name__
    enveloppe.__doc__ = fonction.__doc__
    return enveloppe


def _noter(nature: str, **donnees) -> None:
    with _verrou:
        _seq[0] += 1
        _evenements.append({"seq": _seq[0], "t": int(time.time()), "type": nature, **donnees})


def _resume(valeur):
    """Rend un argument d'événement transportable en JSON."""
    if hasattr(valeur, "call_id") and hasattr(valeur, "sortant"):
        return _fiche_appel(valeur)
    if hasattr(valeur, "peer_id") and hasattr(valeur, "label"):
        return {"peer_id": valeur.peer_id, "nom": valeur.label}
    if hasattr(valeur, "group_id"):
        return {"group_id": valeur.group_id, "nom": getattr(valeur, "name", "")}
    if hasattr(valeur, "message_id"):
        return {"message_id": valeur.message_id}
    if hasattr(valeur, "transfer_id"):
        return {"transfer_id": valeur.transfer_id}
    if isinstance(valeur, (str, int, float, bool)) or valeur is None:
        return valeur
    if isinstance(valeur, (list, tuple)):
        return [_resume(v) for v in valeur][:20]
    if isinstance(valeur, dict):
        return {str(k): _resume(v) for k, v in list(valeur.items())[:20]}
    return str(valeur)[:200]


EVENEMENTS_SUIVIS = (
    "message.received", "message.delivered", "message.lu", "messages.expires",
    "group.message", "group.invited", "group.invite_delivered", "group.joined", "media.lu",
    "peer.discovered", "peer.authenticated", "peer.auth_failed", "peer.etat", "peer.efface",
    "conversation.ephemere", "transfer.offered", "transfer.accepted", "transfer.progress",
    "transfer.finished", "transfer.rejected", "relais.etat", "config.modifiee",
    "identite.dupliquee", "security.rejected",
    "call.incoming", "call.outgoing", "call.active", "call.ended", "call.state",
    "call.rejected", "call.progress", "call.refused_untrusted", "call.micro_muet",
    "proximite.rapport", "maillage.voisin", "call.historique", "notifications.silence",
    "partage.progres", "partage.termine", "partage.echec",
)


def _abonner(noyau) -> None:
    for nom in EVENEMENTS_SUIVIS:
        def gestionnaire(*args, _nom=nom, **kwargs):
            donnees = {k: _resume(v) for k, v in kwargs.items()}
            if args:
                donnees["args"] = [_resume(a) for a in args]
            if _nom == "message.received":
                # aperçu pour la notification : jamais plus de 80 caractères
                pair = kwargs.get("peer") or (args[0] if args else None)
                texte = kwargs.get("text") or (args[1] if len(args) > 1 else "")
                donnees = {"peer_id": getattr(pair, "peer_id", ""), "nom": getattr(pair, "label", ""),
                           "apercu": str(texte)[:80]}
            _noter(_nom, **donnees)
        noyau.bus.subscribe(nom, gestionnaire)


# ------------------------------------------------------------------ cycle de vie
def _config(dossier: Path, alias: str, port: int):
    from nkul.core.kernel import ConfigManager
    chemin = dossier / "config.json"
    config = ConfigManager.load(chemin if chemin.exists() else None)
    if alias and not config.get("node.alias", ""):
        config.set("node.alias", alias)
    if port:
        config.set("network.dht_port", port)
        config.set("network.transport_port", port + 1000)
    # Sur téléphone : pas d'IPFS ni de radio par défaut ; l'interface reste sobre.
    config.set("ipfs.enabled", False)
    config.set("network.enable_ipfs_discovery", False)
    config.set("ui.color", False)
    return config


@_protege
def etat(dossier: str) -> str:
    """L'identité existe-t-elle déjà ? Le nœud est-il ouvert ?"""
    d = Path(dossier)
    return _ok(initialise=(d / "identity.key").exists(), ouvert=_etat["noyau"] is not None,
               version_pont=VERSION_PONT)


# Étape du démarrage à partir de laquelle seul le réseau reste à amorcer
# (« Amorçage de l'annuaire distribué », 84 %) : l'écran n'attend pas au-delà.
_PART_RESEAU = 84


@_protege
def ouvrir(dossier: str, phrase: str, alias: str = "", port: int = 0) -> str:
    """Démarre le nœud (crée l'identité au premier appel). Rend l'identité."""
    if _etat["noyau"] is not None:
        return moi()
    d = Path(dossier)
    d.mkdir(parents=True, exist_ok=True)
    # Restauration préparée lors de la session précédente : appliquée avant
    # que base et journaux ne soient ouverts, comme sur PC.
    from nkul.core.storage import sauvegarde as _sauvegarde
    if _sauvegarde.restauration_en_attente(d.resolve()):
        _etat["restauration"] = _sauvegarde.appliquer_restauration_en_attente(d.resolve())
        _noter("sauvegarde.restauree", detail=str(_etat["restauration"]))
    pret = threading.Event()
    resultat: dict = {}

    def fil():
        boucle = asyncio.new_event_loop()
        asyncio.set_event_loop(boucle)
        _etat["boucle"] = boucle
        noyau = None

        def rendre_la_main(noyau_pret) -> None:
            # Base, correspondants et transport sont prêts : l'écran peut
            # s'ouvrir. L'adresse publique et l'annuaire réparti s'amorcent
            # ensuite sans faire attendre (plusieurs secondes sur mobile).
            if not pret.is_set():
                _etat["noyau"], _etat["dossier"] = noyau_pret, d
                _abonner(noyau_pret)
                resultat["ok"] = True
                pret.set()

        def progression(texte, part) -> None:
            if part >= _PART_RESEAU and noyau is not None:
                rendre_la_main(noyau)

        def preparer_android(noyau_pret) -> None:
            # Micro et haut-parleur d'Android ; leur traitement de la voix
            # (annulation d'écho, réduction de bruit) remplace celui du noyau.
            # libopus de l'application (NKUL_OPUS : autre nom, pour les épreuves sur PC)
            from nkul.core.media import codecs as _codecs
            _codecs.BIBLIOTHEQUE_OPUS = os.environ.get("NKUL_OPUS", "libopus.so")
            from . import audio, bluetooth, lora, video
            audio.brancher(noyau_pret)
            video.brancher(noyau_pret)
            bluetooth.brancher(noyau_pret)
            lora.brancher(noyau_pret)
            for cle, valeur in (("calls.annulation_echo", False), ("calls.reduction_bruit", False),
                                ("calls.gain_automatique", False)):
                try:
                    noyau_pret.config.set(cle, valeur)
                except Exception:  # noqa: BLE001
                    pass

        async def demarrer():
            rapport = await noyau.boot(phrase, progression=progression)
            rendre_la_main(noyau)
            await noyau.start_background()
            _etat["rapport"] = rapport
            _noter("noeud.reseau", avertissements=len(rapport.get("warnings", [])))

        try:
            from nkul.core.kernel import Kernel
            noyau = Kernel(_config(d, alias, port), d)
            preparer_android(noyau)
            tache = boucle.create_task(demarrer())
            _etat["demarrage"] = tache
            while not pret.is_set() and not tache.done():
                boucle.run_until_complete(asyncio.sleep(0.05))
            if tache.done() and tache.exception() is not None:
                raise tache.exception()
        except Exception as e:  # noqa: BLE001
            resultat["erreur"] = _message_ouverture(e)
            if noyau is not None:
                try:
                    boucle.run_until_complete(noyau.shutdown())
                except Exception:  # noqa: BLE001
                    pass
            _etat["boucle"] = None
            _etat["noyau"] = None
            pret.set()
            boucle.close()
            return

        def fin_du_demarrage(t) -> None:
            if not t.cancelled() and t.exception() is not None:
                _noter("noeud.erreur", message=_message_ouverture(t.exception()))
        tache.add_done_callback(fin_du_demarrage)
        try:
            if noyau.config.get("ui.orthographe", True):
                from . import orthographe
                orthographe.preparer(d, noyau.config.get("ui.langues_orthographe", ["fr", "en"]) or ["fr", "en"])
        except Exception:  # noqa: BLE001
            pass
        boucle.run_forever()

    t = threading.Thread(target=fil, name="nkul-noyau", daemon=True)
    _etat["fil"] = t
    t.start()
    if not pret.wait(120):
        return _err("Le nœud ne répond pas (délai dépassé).")
    if not resultat.get("ok"):
        return _err(resultat.get("erreur", "Échec de l'ouverture."))
    _noter("noeud.ouvert")
    return moi()


def _message_ouverture(e: Exception) -> str:
    texte = str(e)
    if "phrase" in texte.lower() or "passphrase" in texte.lower() or "déchiffr" in texte.lower() \
            or e.__class__.__name__ in ("CryptoError", "KeystoreError", "InvalidTag"):
        return "Phrase secrète incorrecte."
    return texte or e.__class__.__name__


@_protege
def fermer() -> str:
    """Arrête proprement le nœud."""
    noyau, boucle = _etat["noyau"], _etat["boucle"]
    if noyau is None:
        return _ok()
    try:
        tache = _etat.get("demarrage")
        if tache is not None and not tache.done():
            # L'annuaire s'amorçait encore : on le laisse finir (quelques
            # secondes au plus), puis on l'interrompt s'il traîne.
            async def attendre():
                await asyncio.wait({tache}, timeout=12)
                if not tache.done():
                    tache.cancel()
                    await asyncio.gather(tache, return_exceptions=True)
            _executer(attendre(), 20)
        _executer(noyau.shutdown(), 20)
    finally:
        boucle.call_soon_threadsafe(boucle.stop)
        for cle in ("noyau", "boucle", "fil", "rapport", "registre", "console", "demarrage"):
            _etat[cle] = None
    return _ok()


@_protege
def diagnostic() -> str:
    """Mesures pour comprendre une lenteur : boucle du noyau, tâches, fils."""
    import time as _t
    info = {"fils": sorted(t.name for t in threading.enumerate()),
            "evenements_total": _seq[0]}
    boucle = _etat.get("boucle")
    if boucle is not None and _etat.get("noyau") is not None:
        async def mesure():
            return len(asyncio.all_tasks())
        mesures = []
        for _ in range(5):
            t0 = _t.perf_counter()
            n = asyncio.run_coroutine_threadsafe(mesure(), boucle).result(10)
            mesures.append((_t.perf_counter() - t0) * 1000)
        info["latence_boucle_ms"] = [round(m, 1) for m in mesures]
        info["taches_asyncio"] = n
        tache = _etat.get("demarrage")
        info["reseau_amorce"] = bool(tache is not None and tache.done())
        rapport = _etat.get("rapport") or {}
        info["avertissements"] = rapport.get("warnings", [])[:10]
        try:
            info["statut"] = _noyau().status()
        except Exception as e:  # noqa: BLE001
            info["statut"] = f"indisponible : {e}"
    return _ok(diagnostic=info)


@_protege
def verifier_phrase(phrase: str) -> str:
    """La phrase ouvre-t-elle bien la clé d'identité ? (avant d'activer l'empreinte)"""
    k = _noyau()
    from nkul.core.crypto.identity import Identity
    from nkul.core.crypto.keystore import KeyStore
    keystore = KeyStore(k.data_dir / k.config.get("node.salt_file", "keystore.salt"))
    keyfile = k.data_dir / k.config.get("node.identity_file", "identity.key")
    if not keyfile.exists():
        return _err("Clé d'identité introuvable.")
    try:
        Identity.load_or_create(keyfile, phrase, keystore)
    except Exception:  # noqa: BLE001
        return _err("Phrase secrète incorrecte.")
    return _ok()


@_protege
def verrouiller() -> str:
    _dans_boucle(_noyau().lock)
    return _ok()


@_protege
def deverrouiller(phrase: str, code: str = "") -> str:
    k = _noyau()
    _dans_boucle(k.unlock, phrase, code or None)
    return _ok()


@_protege
def evenements(depuis: int = 0) -> str:
    """Événements numérotés après ``depuis`` (l'interface garde le dernier vu)."""
    with _verrou:
        liste = [e for e in _evenements if e["seq"] > depuis]
        dernier = _seq[0]
    return _ok(evenements=liste, dernier=dernier)


# ------------------------------------------------------------------ identité
@_protege
def moi() -> str:
    k = _noyau()

    def lire():
        return {"peer_id": k.identity.peer_id, "empreinte": k.identity.fingerprint,
                "nom": k.config.get("node.alias", "") or "Moi",
                "adresse": k.adresse_a_partager() if hasattr(k, "adresse_a_partager") else None}
    return _ok(**_dans_boucle(lire))


@_protege
def carte(chemin_image: str = "") -> str:
    """Texte de la carte (pour le QR et le partage) et, si demandé, son image."""
    k = _noyau()
    from nkul.services import identity_card as ic

    def faire():
        alias = k.config.get("node.alias", "")
        adresse = k.adresse_a_partager()
        publique = k.adresse_publique_a_partager()
        texte = ic.build(k.identity, alias, adresse, None, publique)
        image = None
        if chemin_image:
            try:
                image = str(ic.render(k.identity, Path(chemin_image), alias, adresse, None, None, publique))
            except Exception:  # noqa: BLE001 — Pillow absent : le texte suffit
                image = None
        return texte, image
    texte, image = _dans_boucle(faire)
    return _ok(texte=texte, image=image)


@_protege
def renommer_moi(nom: str) -> str:
    k = _noyau()
    _dans_boucle(lambda: (k.config.set("node.alias", nom.strip()[:40]), _sauver_config(k)))
    return _ok()


def _sauver_config(k) -> None:
    for nom in ("save", "enregistrer", "persist"):
        f = getattr(k.config, nom, None)
        if callable(f):
            try:
                f(k.data_dir / "config.json")
            except TypeError:
                f()
            break
    temoin = getattr(k, "_temoin_config", None)
    if callable(temoin):
        temoin()


# ------------------------------------------------------------------ correspondants
def _fiche(k, p, non_lus: dict) -> dict:
    dernier = None
    try:
        hist = k.messages.conversation(p.peer_id, limit=1)
        if hist:
            m = hist[-1]
            dernier = {"texte": (m.content if m.msg_type == "text" else "📎 " + (m.nature or "fichier"))[:80],
                       "heure": m.timestamp, "sortant": m.direction == "out"}
    except Exception:  # noqa: BLE001
        pass
    return {
        "peer_id": p.peer_id, "nom": p.label, "etat": p.state(),
        "approuve": bool(p.trusted), "authentifie": bool(p.authenticated), "bloque": bool(p.blocked),
        "en_ligne": bool(p.is_alive()), "non_lus": int(non_lus.get(p.peer_id, 0)),
        "ephemere_s": int(getattr(p, "ephemere_s", 0) or 0), "categorie": getattr(p, "categorie", "") or "",
        "empreinte": p.fingerprint, "dernier": dernier, "vu": int(getattr(p, "last_seen", 0) or 0),
        # connecté · authentifié · joignable (à authentifier) · sans adresse · bloqué — comme sur PC
        "lien": k.link_state(p), "adresse": p.endpoint or "",
    }


@_protege
def contacts() -> str:
    k = _noyau()

    def lire():
        non_lus = dict(k.messages.unread_summary())
        visibles = [p for p in k.registry.all() if not getattr(p, "etat", "")]

        def rang(p):
            return (0 if non_lus.get(p.peer_id) else 1, 2 if p.blocked else (0 if p.is_alive() else 1), -p.last_seen)
        return [_fiche(k, p, non_lus) for p in sorted(visibles, key=rang)]
    return _ok(contacts=_dans_boucle(lire))


@_protege
def contact(peer_id: str) -> str:
    k = _noyau()

    def lire():
        p = k.registry.get(peer_id)
        if p is None:
            return None
        return _fiche(k, p, dict(k.messages.unread_summary()))
    f = _dans_boucle(lire)
    return _ok(contact=f) if f else _err("Correspondant inconnu.")


def _joindre(k, peer_id: str, delai: float = 12.0) -> dict:
    """
    Tente la connexion tout de suite, avec un délai court, et dit POURQUOI elle
    échoue — au lieu d'attendre longtemps en silence (rapport du 20/12 : réseau
    d'entreprise, « cela a duré une éternité sans succès, même avec la carte »).
    """
    import socket
    p = _dans_boucle(k.registry.get, peer_id)
    adresse = (p.endpoint if p else "") or ""
    if not adresse:
        return {"joignable": False, "adresse": "",
                "raison": "Sa carte ne porte pas d'adresse : NKUL le cherchera sur le réseau local et dans l'annuaire."}
    hote, _, port = adresse.rpartition(":")
    hote = hote.strip("[]")
    if "://" in adresse or hote.endswith(".onion") or not port.isdigit():
        try:                                       # relais ou service caché : pas de sonde directe
            _executer(k.connect(peer_id), delai * 2)
            return {"joignable": True, "adresse": adresse, "raison": ""}
        except Exception as e:  # noqa: BLE001
            return {"joignable": False, "adresse": adresse, "raison": str(e)}
    # Sonde TCP rapide : distingue « refusé » (nœud éteint ou pare-feu qui rejette)
    # de « silence » (réseau qui isole les appareils, ou pare-feu qui ignore).
    try:
        with socket.create_connection((hote, int(port)), timeout=4):
            pass
    except ConnectionRefusedError:
        return {"joignable": False, "adresse": adresse,
                "raison": f"{adresse} refuse la connexion : NKUL n'y tourne pas, ou son pare-feu la rejette."}
    except (socket.timeout, TimeoutError):
        moi = sorted(a for a in _adresses_locales_sures() if not a.startswith("127."))
        return {"joignable": False, "adresse": adresse,
                "raison": f"{adresse} ne répond pas (aucune réponse en 4 s). Sur un réseau d'entreprise, "
                          "le Wi-Fi isole souvent les appareils entre eux, ou un pare-feu filtre les connexions"
                          + (f" — votre adresse ici : {', '.join(moi)}" if moi else "") + "."}
    except OSError as e:
        return {"joignable": False, "adresse": adresse, "raison": f"{adresse} injoignable d'ici : {e.strerror or e}."}
    try:
        _executer(k.connect(peer_id), delai)
    except Exception as e:  # noqa: BLE001
        return {"joignable": False, "adresse": adresse, "raison": str(e)}
    return {"joignable": True, "adresse": adresse, "raison": ""}


def _adresses_locales_sures() -> set:
    try:
        from nkul.core.network.discovery import adresses_locales, masques_locaux
        return set(adresses_locales()) | set(masques_locaux())
    except Exception:  # noqa: BLE001
        return set()


@_protege
def ajouter(nom: str, identifiant: str, adresse: str = "") -> str:
    k = _noyau()
    identifiant = identifiant.strip().lower()
    if len(identifiant) != 64 or any(c not in "0123456789abcdef" for c in identifiant):
        return _err("L'identifiant doit compter 64 caractères hexadécimaux.")
    if identifiant == k.identity.peer_id:
        return _err("C'est votre propre identifiant.")

    def faire():
        p = k.registry.add(identifiant, endpoint=adresse.strip() or None, source="manuel")
        if nom.strip():
            k.registry.set_alias(identifiant, nom.strip()[:40])
        k._persist_peer(p)
        return p.peer_id
    pid = _dans_boucle(faire)
    # Injoignable pour l'instant : enregistré quand même, il sera réessayé.
    return _ok(peer_id=pid, **_joindre(k, pid))


@_protege
def importer_carte(texte: str, nom: str = "") -> str:
    """Enregistre un correspondant d'après le texte de sa carte (QR scanné ou collé)."""
    k = _noyau()
    from nkul.services import identity_card as ic

    def faire():
        verdict = ic.load(texte.strip(), k.registry)
        if not verdict.usable:
            return {"ok": False, "erreur": verdict.message}
        p = k.enregistrer_carte(verdict.card, source="carte")
        alias = nom.strip() or verdict.card.alias
        if alias:
            k.registry.set_alias(p.peer_id, alias[:40])
        k._persist_peer(p)
        return {"ok": True, "peer_id": p.peer_id, "message": verdict.message,
                "nom_annonce": verdict.card.alias}
    r = _dans_boucle(faire)
    if not r.get("ok"):
        return _err(r.get("erreur", "Carte illisible."))
    r.update(_joindre(k, r["peer_id"]))
    return _json(r)


@_protege
def code_verification(peer_id: str) -> str:
    """Les six mots (et leur variante en chiffres) à comparer de vive voix."""
    k = _noyau()
    from nkul.core.crypto import sas

    def faire():
        p = k.registry.get(peer_id)
        if p is None:
            return None
        return {"mots": sas.sas_words(k.identity, p.peer_id), "chiffres": sas.sas_digits_groupes(k.identity, p.peer_id),
                "mon_empreinte": k.identity.fingerprint, "son_empreinte": p.fingerprint,
                "nom": p.label, "authentifie": bool(p.authenticated), "approuve": bool(p.trusted)}
    r = _dans_boucle(faire)
    return _ok(**r) if r else _err("Correspondant inconnu.")


def _maj_pair(peer_id: str, **attributs) -> str:
    k = _noyau()

    def faire():
        p = k.registry.get(peer_id)
        if p is None:
            return False
        for nom, valeur in attributs.items():
            setattr(p, nom, valeur)
        k._persist_peer(p)
        k.bus.emit("peer.etat", peer_id=p.peer_id, etat=p.state())
        return True
    return _ok() if _dans_boucle(faire) else _err("Correspondant inconnu.")


@_protege
def authentifier(peer_id: str) -> str:
    """
    Le bouton « Authentifier » du PC : échange de preuves de possession de clé
    avec ce correspondant. Exigé avant un appel (qui révèle l'adresse réseau).
    Le résultat arrive par l'événement peer.authenticated.
    """
    k = _noyau()
    p = _dans_boucle(k.registry.get, peer_id)
    if p is None:
        return _err("Correspondant inconnu.")
    if p.blocked:
        return _err("Ce correspondant est bloqué.")
    if not p.endpoint:
        return _err("Adresse inconnue : cherchez-le sur le réseau (À proximité) ou chargez sa carte.")
    d = _joindre(k, peer_id)
    if not d["joignable"]:
        return _err(d["raison"])
    return _ok(adresse=d["adresse"], nom=p.label)


@_protege
def fermer_session(peer_id: str) -> str:
    """Ferme la session avec un correspondant sans l'oublier (l'authentification tombe avec elle)."""
    k = _noyau()
    p = _dans_boucle(k.registry.get, peer_id)
    if p is None:
        return _err("Correspondant inconnu.")
    if p.endpoint and k.transport is not None:
        _executer(k.transport.disconnect(p.endpoint), 10)

    def faire():
        p.authenticated = False
        k.sessions.drop(peer_id)
        k._persist_peer(p)
        k.bus.emit("peer.etat", peer_id=p.peer_id, etat=p.state())
    _dans_boucle(faire)
    return _ok()


@_protege
def approuver(peer_id: str) -> str:
    """À n'appeler qu'après comparaison des six mots de vive voix."""
    return _maj_pair(peer_id, trusted=True, blocked=False)


@_protege
def retirer_approbation(peer_id: str) -> str:
    return _maj_pair(peer_id, trusted=False)


@_protege
def bloquer(peer_id: str, oui: bool = True) -> str:
    return _maj_pair(peer_id, blocked=bool(oui), **({"trusted": False} if oui else {}))


@_protege
def renommer(peer_id: str, nom: str) -> str:
    k = _noyau()
    _dans_boucle(lambda: (k.registry.set_alias(peer_id, nom.strip()[:40]), k._persist_peer(k.registry.get(peer_id))))
    return _ok()


@_protege
def supprimer(peer_id: str, mode: str = "corbeille") -> str:
    """mode : corbeille, archive ou definitif — par la commande /del, comme sur PC."""
    option = {"corbeille": "", "archive": " --archive", "definitif": " --definitif"}.get(mode, "")
    return commande(f"/del {peer_id}{option}")


# ------------------------------------------------------------------ messages
def _msg(m) -> dict:
    return {"id": m.message_id, "sortant": m.direction == "out", "type": m.msg_type, "texte": m.content,
            "heure": m.timestamp, "remis": bool(m.delivered), "lu": bool(m.lu_par_pair),
            "expire_a": int(m.expire_a or 0), "nature": m.nature or ""}


@_protege
def conversation(peer_id: str, limite: int = 60) -> str:
    k = _noyau()

    def lire():
        liste = k.messages.conversation(peer_id, limit=int(limite))
        k.lire_conversation(peer_id)
        return [_msg(m) for m in liste if m.msg_type != "fichier"]
    return _ok(messages=_dans_boucle(lire))


@_protege
def envoyer(peer_id: str, texte: str) -> str:
    texte = texte.strip()
    if not texte:
        return _err("Message vide.")
    r = _executer(_noyau().send_text(peer_id, texte))
    return _ok(resultat=_resume(r))


@_protege
def ephemere(peer_id: str, secondes: int) -> str:
    r = _executer(_noyau().regler_ephemere(peer_id, int(secondes)))
    return _ok(resultat=_resume(r))


@_protege
def chercher(texte: str) -> str:
    k = _noyau()

    def faire():
        res = k.rechercher(texte)
        sortie = []
        for m in res[:100]:
            p = k.registry.get(m.peer_id) if m.peer_id else None
            sortie.append({**_msg(m), "peer_id": m.peer_id, "nom": p.label if p else "", "group_id": m.group_id})
        return sortie
    return _ok(resultats=_dans_boucle(faire))


# ------------------------------------------------------------------ fichiers
@_protege
def envoyer_fichier(peer_id: str, chemin: str) -> str:
    r = _executer(_noyau().send_file(peer_id, Path(chemin)), 120)
    return _ok(resultat=_resume(r))


@_protege
def transferts(peer_id: str = "") -> str:
    k = _noyau()

    def lire():
        sortie = []
        for t in k.transfers.all():
            if peer_id and getattr(t, "peer_id", "") != peer_id:
                continue
            man = getattr(t, "manifest", None)
            sortie.append({
                "transfer_id": t.transfer_id, "peer_id": getattr(t, "peer_id", ""),
                "sens": getattr(t, "direction", ""), "etat": str(getattr(t, "state", "")),
                "nom": getattr(man, "name", ""), "taille": int(getattr(man, "size", 0) or 0),
                "progres": float(getattr(t, "progress", 0) or 0),
                "chemin": str(t.path or ""),
            })
        return sortie
    return _ok(transferts=_dans_boucle(lire))


@_protege
def repondre_fichier(transfer_id: str, accepter: bool) -> str:
    r = _executer(_noyau().respond_to_offer(transfer_id, bool(accepter)))
    return _ok(resultat=_resume(r))


# ------------------------------------------------------------------ groupes
@_protege
def groupes() -> str:
    k = _noyau()

    def lire():
        sortie = []
        for g in k.groups.list_groups():
            dernier = None
            try:
                h = k.messages.group_history(g.group_id, limit=1)
                if h:
                    dernier = {"texte": h[-1].content[:80], "heure": h[-1].timestamp}
            except Exception:  # noqa: BLE001
                pass
            sortie.append({"group_id": g.group_id, "nom": g.name, "membres": len(g.members), "dernier": dernier})
        return sortie
    return _ok(groupes=_dans_boucle(lire))


@_protege
def conversation_groupe(group_id: str, limite: int = 60) -> str:
    k = _noyau()

    def lire():
        sortie = []
        for m in k.messages.group_history(group_id, limit=int(limite)):
            p = k.registry.get(m.peer_id) if m.peer_id else None
            sortie.append({**_msg(m), "auteur": "Moi" if m.direction == "out" else (p.label if p else m.peer_id[:8])})
        return sortie
    return _ok(messages=_dans_boucle(lire))


@_protege
def envoyer_groupe(group_id: str, texte: str) -> str:
    r = _executer(_noyau().send_group(group_id, texte.strip()))
    return _ok(resultat=_resume(r))


@_protege
def engendrer_totem() -> str:
    from nkul.core.protocol import groups as g
    for nom in ("engendrer_totem", "generer_totem", "new_totem", "totem_aleatoire"):
        f = getattr(g, nom, None)
        if callable(f):
            return _ok(totem=f())
    import secrets
    mots = ["baobab", "wouri", "tambour", "lune", "fleuve", "colline", "ndop", "kente", "manioc", "pirogue",
            "savane", "mangue", "soleil", "calebasse", "balafon", "safou"]
    return _ok(totem="-".join(secrets.choice(mots) for _ in range(3)) + "-" + str(secrets.randbelow(90) + 10))


@_protege
def creer_groupe(nom: str, totem: str) -> str:
    return commande(f"/group create {shlex.quote(nom)} {shlex.quote(totem)}")


@_protege
def inviter(group_id: str, peer_ids) -> str:
    """
    Invite des correspondants (liste, ou texte JSON depuis Kotlin) : l'invitation
    part tout de suite, ou attend dans la file hors ligne (7 jours) qu'ils
    reviennent. Chacun la valide ensuite avec le totem.
    """
    k = _noyau()
    if isinstance(peer_ids, str):
        peer_ids = json.loads(peer_ids)
    ids = [str(x) for x in peer_ids]
    if not ids:
        return _err("Aucun correspondant choisi.")
    r = _executer(k.inviter_au_groupe(group_id, ids), 30)
    return _ok(remises=list(r.get("remises", [])), en_attente=list(r.get("en_attente", [])))


@_protege
def rejoindre(groupe: str, totem: str) -> str:
    """Rejoindre un groupe (invitation reçue) avec le totem transmis de vive voix."""
    k = _noyau()

    def faire():
        from nkul.core.protocol.groups import GroupError
        try:
            g = k.groups.join_group(groupe.strip(), totem)
        except GroupError:
            return None
        k.groups_repo.save(g)
        k.bus.emit("group.joined", group=g)
        return {"group_id": g.group_id, "nom": g.name}
    r = _dans_boucle(faire)
    if r is None:
        return _err("Adhésion refusée : pas d'invitation pour ce groupe sur ce téléphone, ou totem incorrect. "
                    "Le totem se transmet de vive voix ; l'invitation, depuis l'écran du groupe chez un membre.")
    return _ok(**r)


@_protege
def invitations() -> str:
    """Invitations de groupe reçues, en attente du totem."""
    k = _noyau()

    def lire():
        sortie = []
        for gid, corps in list(k.groups._pending_invites.items()):
            fondateur = corps.get("founder", "")
            p = k.registry.get(fondateur) if fondateur else None
            sortie.append({"group_id": gid, "nom": corps.get("name", ""),
                           "fondateur": p.label if p else (fondateur[:12] + "…" if fondateur else ""),
                           "membres": len(corps.get("members", []) or [])})
        return sortie
    return _ok(invitations=_dans_boucle(lire))


# ------------------------------------------------------------------ réglages et état
@_protege
def statut() -> str:
    k = _noyau()

    def lire():
        s = k.status()
        a = k.anonymity_snapshot() if hasattr(k, "anonymity_snapshot") else {}
        return {"statut": _resume(s), "anonymat": _resume(a)}
    return _ok(**_dans_boucle(lire))


@_protege
def reglage(cle: str) -> str:
    k = _noyau()
    return _ok(valeur=_dans_boucle(k.config.get, cle, None))


@_protege
def regler(cle: str, valeur) -> str:
    """Par /config set : la copie témoin est mise à jour, aucune alerte au redémarrage."""
    if isinstance(valeur, bool):
        valeur = "true" if valeur else "false"
    return commande(f"/config set {cle} {shlex.quote(str(valeur))}")


@_protege
def commande(ligne: str) -> str:
    """Exécute une commande de la console — les 95 commandes du PC, à l'identique."""
    k = _noyau()
    from nkul.ui.console.registry import CommandContext, CommandError, CommandRegistry
    from nkul.ui.console.commands import ALL_COMMANDS
    if _etat["registre"] is None:
        r = CommandRegistry()
        r.register_all(ALL_COMMANDS)
        _etat["registre"] = r
        _etat["console"] = _Console(r)
    ligne = ligne.strip()
    if not ligne.startswith("/"):
        return _err("Les commandes commencent par « / ». Tapez /help.")
    try:
        jetons = shlex.split(ligne)
    except ValueError:
        jetons = ligne.split()
    cmd = _etat["registre"].resolve(jetons[0])
    if cmd is None:
        suggestion = _etat["registre"].suggest(jetons[0])
        return _err(f"Commande inconnue : {jetons[0]}" + (f" — vouliez-vous dire {suggestion} ?" if suggestion else ""))
    contexte = CommandContext(kernel=k, console=_etat["console"], raw=ligne)
    try:
        cmd.check(jetons[1:])
        sortie = _executer(cmd.execute(contexte, jetons[1:]), 60)
    except CommandError as e:
        return _err(str(e))
    texte = (sortie or "") + ("\n" + "\n".join(_etat["console"].tampon) if _etat["console"].tampon else "")
    _etat["console"].tampon.clear()
    return _ok(sortie=texte.strip())


class _Console:
    """Ce que les commandes attendent d'une console (comme _ConsoleBridge sur PC)."""

    def __init__(self, registre) -> None:
        self.registry = registre
        self.passphrase = None
        self.active_peer = None
        self.debug = False
        self.log_buffer: list[str] = []
        self.tampon: list[str] = []

    def stop(self) -> None:
        threading.Thread(target=fermer, daemon=True).start()

    def append(self, texte, *_a, **_k) -> None:
        self.tampon.append(str(texte))


# ------------------------------------------------------------------ appels

def _fiche_appel(session) -> dict:
    etat = getattr(session, "state", None)
    pair = None
    try:
        pair = _noyau().registry.get(session.peer_id)
    except Exception:  # noqa: BLE001
        pass
    media = getattr(session, "media", None) or {}
    voix = media.get("audio") if isinstance(media, dict) else None
    return {"call_id": session.call_id, "peer_id": session.peer_id,
            "nom": getattr(pair, "label", "") if pair else "",
            "sortant": bool(session.sortant), "video": bool(getattr(session, "video", False)),
            "etat": getattr(etat, "value", str(etat)), "actif": bool(getattr(session, "actif", False)),
            "etape": getattr(session, "etape", ""),
            "cree_a": getattr(session, "cree_a", None), "muet": bool(getattr(voix, "muet", False)),
            "camera_coupee": bool(getattr(media.get("video") if isinstance(media, dict) else None,
                                          "coupee", False))}


@_protege
def appeler(peer_id: str, video: bool = False) -> str:
    """Propose un appel vocal ou vidéo. Micro et caméra s'ouvrent quand l'appel est accepté."""
    r = _executer(_noyau().place_call(peer_id, bool(video)), 30)
    return _ok(appel=_resume(r))


@_protege
def repondre_appel(call_id: str, accepter: bool) -> str:
    r = _executer(_noyau().answer_call(call_id, bool(accepter)), 30)
    return _ok(reponse=_resume(r))


@_protege
def raccrocher(call_id: str = "") -> str:
    n = _executer(_noyau().end_call(call_id or None), 15)
    return _ok(termines=n)


@_protege
def appel_en_cours() -> str:
    """L'appel qui sonne ou qui est actif, s'il y en a un."""
    k = _noyau()

    def lire():
        sessions = list(getattr(k, "calls", {}).values())
        sessions.sort(key=lambda x: (not getattr(x, "actif", False), -(getattr(x, "cree_a", 0) or 0)))
        return _fiche_appel(sessions[0]) if sessions else None
    return _ok(appel=_dans_boucle(lire))


@_protege
def appel_muet(oui: bool) -> str:
    k = _noyau()

    def faire():
        session = k.active_call()
        voix = (getattr(session, "media", None) or {}).get("audio") if session else None
        if voix is None:
            return False
        voix.muet = bool(oui)
        return True
    return _ok() if _dans_boucle(faire) else _err("Aucun appel actif.")


@_protege
def historique_appels(peer_id: str = "", limite: int = 100) -> str:
    k = _noyau()

    def lire():
        sortie = []
        for a in k.historique_appels(peer_id or None, int(limite)):
            p = k.registry.get(a.get("peer_id", ""))
            sortie.append({"call_id": a.get("call_id"), "peer_id": a.get("peer_id"),
                           "nom": p.label if p else str(a.get("peer_id", ""))[:12],
                           "sortant": bool(a.get("sortant")), "video": bool(a.get("video")),
                           "debut": a.get("debut"), "duree_s": a.get("duree_s") or 0,
                           "issue": a.get("issue", "")})
        return sortie
    return _ok(appels=_dans_boucle(lire))


# Ces deux fonctions sont appelées 50 fois par seconde par le moteur audio
# Kotlin : pas de JSON, pas de boucle asyncio, des octets bruts.

def audio_micro(trame) -> None:
    from . import audio
    audio.SOURCE.pousser(bytes(trame))


def audio_son(n: int) -> bytes:
    from . import audio
    try:
        return audio.SORTIE.tirer(int(n))
    except Exception:  # noqa: BLE001
        return b"\x00" * int(n)


def video_camera(jpeg) -> str:
    """
    Image JPEG de la caméra (fil Kotlin, hors boucle). Renvoie la consigne
    « images/s,octets,largeur » pour la suivante ; « 0,0,0 » = ne rien filmer.
    """
    from . import video
    v = video.ACTIVE
    if v is None:
        return "0,0,0"
    try:
        return "%d,%d,%d" % v.image_camera(bytes(jpeg))
    except Exception:  # noqa: BLE001
        return "0,0,0"


def video_consigne() -> str:
    from . import video
    v = video.ACTIVE
    return "%d,%d,%d" % v.consigne() if v is not None else "0,0,0"


def video_image(deja: int):
    """Dernière image reçue (JPEG), ou None si rien de plus récent que `deja`."""
    from . import video
    v = video.ACTIVE
    if v is None:
        return None
    rang, image = v.image_distante(int(deja))
    return None if image is None else [rang, image]


@_protege
def appel_camera(coupee: bool) -> str:
    """Couper ou rouvrir sa caméra pendant un appel vidéo (le correspondant voit l'image se figer)."""
    from . import video
    v = video.ACTIVE
    if v is None:
        return _err("Aucun appel vidéo en cours.")
    v.coupee = bool(coupee)
    return _ok(coupee=v.coupee)


def audio_actif() -> bool:
    from . import audio
    return audio.SOURCE.actif or audio.SORTIE.actif


# ------------------------------------------------------------------ Bluetooth

def _lien_bt(k):
    from nkul.core.network.proximite import LienBluetooth as Base
    return next((l for l in k.maillage.liens if isinstance(l, Base) and l.actif), None)


@_protege
def bluetooth_etat() -> str:
    from . import bluetooth
    k = _noyau()

    def lire():
        lien = _lien_bt(k)
        voisins = []
        for pid, adresse in list(k.maillage.voisins.items()):
            if not str(adresse).startswith("bt://"):
                continue
            p = k.registry.get(pid)
            voisins.append({"peer_id": pid, "nom": p.label if p else pid[:12], "adresse": adresse,
                            "connecte": bool(lien and lien.is_connected(adresse))})
        return {"souhaite": bool(k.config.get("proximite.bluetooth", False)),
                "actif": lien is not None, "voisins": voisins,
                "stats": dict(getattr(lien, "stats", {}) or {})}
    etat = _dans_boucle(lire)
    etat["allume"] = bluetooth.disponible()
    etat["appairés"] = len(bluetooth.appareils())
    return _ok(**etat)


@_protege
def bluetooth_activer(oui: bool) -> str:
    k = _noyau()

    async def faire():
        k.config.set("proximite.bluetooth", bool(oui))
        _sauver_config(k)
        if oui:
            return await k.demarrer_proximite()
        lien = _lien_bt(k)
        if lien is not None:
            await lien.stop()
            if lien in k.maillage.liens:
                k.maillage.liens.remove(lien)
        return {"bluetooth": "arrêté"}
    return _ok(rapport=_resume(_executer(faire(), 30)))


@_protege
def bluetooth_chercher() -> str:
    r = _executer(_noyau().decouvrir_bluetooth(), 120)
    return _ok(resultat=_resume(r))


# ------------------------------------------------------------------ à proximité

_SOURCES = {"lan": "Wi-Fi local", "dht": "Annuaire réparti", "ipfs": "Annuaire IPFS",
            "rendez-vous": "Rendez-vous", "manuel": "Ajouté à la main", "entrant": "Vous a contacté"}


@_protege
def proximite() -> str:
    """Les nœuds NKUL joignables en ce moment, et par quel moyen."""
    k = _noyau()

    def lire():
        non_lus = dict(k.messages.unread_summary())
        voisins_bt = {pid: a for pid, a in k.maillage.voisins.items()} if hasattr(k, "maillage") else {}
        liste = []
        for p in k.registry.all():
            if getattr(p, "etat", "") or p.blocked:
                continue
            par_bt = p.peer_id in voisins_bt or str(p.endpoint or "").startswith("bt://")
            if not (p.is_alive() or par_bt):
                continue
            f = _fiche(k, p, non_lus)
            f["source"] = "Bluetooth" if par_bt else _SOURCES.get(p.source, p.source)
            f["adresse"] = voisins_bt.get(p.peer_id) or p.endpoint or ""
            liste.append(f)
        liste.sort(key=lambda f: (f["source"] != "Wi-Fi local", f["source"] != "Bluetooth", f["nom"].lower()))
        return liste
    return _ok(noeuds=_dans_boucle(lire))


@_protege
def rechercher() -> str:
    """Annonce immédiate sur le réseau local (et recherche Bluetooth si active)."""
    k = _noyau()

    async def lancer():
        asyncio.ensure_future(k._rafale_annonces())
        if _lien_bt(k) is not None:
            asyncio.ensure_future(k.decouvrir_bluetooth())
        return True
    _executer(lancer(), 10)
    return _ok()


# ------------------------------------------------------------------ radio LoRa (BLE)

def lora_depuis_radio(donnees) -> None:
    from . import lora
    lora.depuis_radio(donnees)


def lora_radio_perdue() -> None:
    from . import lora
    lora.radio_perdue()


@_protege
def lora_etat() -> str:
    k = _noyau()

    def lire():
        lien = k.lien_lora() if hasattr(k, "lien_lora") else None
        voisins = []
        for pid, adresse in list(k.maillage.voisins.items()):
            if str(adresse).startswith("lora://"):
                p = k.registry.get(pid)
                voisins.append({"peer_id": pid, "nom": p.label if p else pid[:12], "adresse": adresse})
        return {"souhaite": bool(k.config.get("lora.actif", False)),
                "radio": k.config.get("lora.port") or "",
                "actif": bool(lien is not None and lien.actif),
                "noeud": getattr(lien, "noeud", None) if lien else None,
                "etat": _resume(lien.etat()) if lien is not None and hasattr(lien, "etat") else {},
                "voisins": voisins}
    return _ok(**_dans_boucle(lire))


@_protege
def lora_activer(adresse: str) -> str:
    """Adresse BLE de la radio : l'active ; chaîne vide : arrête la radio."""
    k = _noyau()

    async def faire():
        if adresse:
            if k.lien_lora() is not None:
                await k.arreter_lora()
            k.config.set("lora.port", adresse.strip().upper())
            k.config.set("lora.actif", True)
            _sauver_config(k)
            return await k.demarrer_proximite()
        k.config.set("lora.actif", False)
        _sauver_config(k)
        await k.arreter_lora()
        return {"lora": "arrêtée"}
    return _ok(rapport=_resume(_executer(faire(), 60)))


@_protege
def marquer_lu(peer_id: str) -> str:
    """Messages de ce correspondant lus : l'accusé de lecture (✓✓) lui part."""
    k = _noyau()
    return _ok(lus=_dans_boucle(k.lire_conversation, peer_id))


# ------------------------------------------------------------------ orthographe

@_protege
def orthographe(texte: str) -> str:
    """Mots à souligner, avec leurs suggestions (correcteur hors ligne de NKUL)."""
    from . import orthographe as o
    c = o.CORRECTEUR
    if c is None or not c.charge:
        return _ok(pret=False, fautes=[])
    fautes = [{"debut": d, "longueur": n, "mot": m, "suggestions": c.suggestions(m)}
              for d, n, m in c.fautes(texte)[:12]]
    return _ok(pret=True, fautes=fautes)


@_protege
def orthographe_ajouter(mot: str) -> str:
    from . import orthographe as o
    if o.CORRECTEUR is not None:
        o.CORRECTEUR.ajouter(mot)
    return _ok()


# ------------------------------------------------------------------ messages

@_protege
def supprimer_message(message_id: str) -> str:
    """Supprime un message de CE téléphone (le correspondant garde le sien)."""
    k = _noyau()
    return _ok(supprime=_dans_boucle(k.messages.supprimer, message_id))


@_protege
def supprimer_selection(ids_json: str) -> str:
    """
    Supprime de CE téléphone plusieurs éléments d'un fil : messages (id) et
    fichiers (« fichier:<transfer_id> »). Le correspondant garde les siens.
    """
    ids = json.loads(ids_json) if isinstance(ids_json, str) else list(ids_json)
    k = _noyau()

    def faire():
        n = 0
        for i in ids:
            i = str(i)
            if i.startswith("fichier:"):
                n += bool(k.transfers.supprimer(i[len("fichier:"):]))
            elif i:
                n += bool(k.messages.supprimer(i))
        return n
    return _ok(supprimes=_dans_boucle(faire), demandes=len(ids))


@_protege
def transferer(message_id: str, vers: str) -> str:
    """Envoie à un autre correspondant le texte d'un message."""
    k = _noyau()
    m = _dans_boucle(k.messages.find, message_id)
    if m is None or m.msg_type != "text":
        return _err("Seuls les messages texte se transfèrent pour l'instant.")
    return envoyer(vers, m.content)


# ------------------------------------------------------------------ fil complet

def _fiche_fichier(t) -> dict:
    m = t.manifest
    import base64
    return {"genre": "fichier", "transfer_id": t.transfer_id, "nom": m.name, "taille": m.size,
            "mime": m.mime or "", "nature": getattr(m, "nature", "") or "", "duree_s": getattr(m, "duree_s", 0.0) or 0.0,
            "sens": t.direction, "sortant": t.direction == "out", "etat": t.state,
            "progres": round(t.progress, 3), "chemin": str(t.path) if t.path else "",
            "heure": m.created_at, "lu_a": int(getattr(t, "lu_a", 0) or 0),
            "largeur": getattr(m, "width", 0) or 0, "hauteur": getattr(m, "height", 0) or 0,
            "vignette": base64.b64encode(m.thumbnail).decode() if getattr(m, "thumbnail", None) else ""}


@_protege
def fil(peer_id: str, limite: int = 80) -> str:
    """
    La conversation telle que le PC l'affiche : messages, appels et fichiers
    (photos, vidéos, messages vocaux…) rangés par date.
    """
    k = _noyau()

    def lire():
        stockes = k.messages.conversation(peer_id, limit=int(limite))
        k.lire_conversation(peer_id)
        entrees = []
        for m in stockes:
            if m.msg_type == "file":
                continue
            e = _msg(m)
            e["genre"] = "notice" if m.msg_type == "notice" else "message"
            entrees.append(e)
        debut = stockes[0].timestamp if len(stockes) >= int(limite) else 0
        for a in k.historique_appels(peer_id, 200):
            if a.get("debut", 0) >= debut:
                entrees.append({"genre": "appel", "heure": a.get("debut"), "sortant": bool(a.get("sortant")),
                                "issue": a.get("issue", ""), "duree_s": a.get("duree_s") or 0,
                                "video": bool(a.get("video"))})
        for t in k.transfers.all():
            if t.peer_id == peer_id and not t.manifest.groupe_id and t.manifest.created_at >= debut:
                entrees.append(_fiche_fichier(t))
        entrees.sort(key=lambda e: e.get("heure") or 0)
        return entrees
    return _ok(fil=_dans_boucle(lire))


@_protege
def media_ecoute(transfer_id: str) -> str:
    """Un fichier reçu vient d'être ouvert (vocal, vidéo, photo, document) : l'expéditeur voit ✓✓."""
    return _ok(note=_executer(_noyau().marquer_media_lu(transfer_id), 15))


@_protege
def envoyer_media(peer_id: str, chemin: str, nature: str, duree_s: float = 0.0, vignette_b64: str = "") -> str:
    """
    Message vocal (« vocal ») ou vidéo (« video ») enregistré par Android : même
    format et même manifeste que sur PC — la durée et la vignette sont fournies
    par le téléphone (PyAV n'est pas embarqué).
    """
    import base64
    from pathlib import Path
    from nkul.core.media import messages_media
    k = _noyau()
    origine_duree, origine_vignette = messages_media.duree, messages_media.vignette
    vignette = base64.b64decode(vignette_b64) if vignette_b64 else None
    messages_media.duree = lambda _c: float(duree_s)
    messages_media.vignette = lambda _c, *a, **kw: vignette
    try:
        r = _executer(k.envoyer_message_media(peer_id, Path(chemin), nature), 120)
    finally:
        messages_media.duree, messages_media.vignette = origine_duree, origine_vignette
    return _ok(transfer_id=r.get("transfer_id"))



# ===================================================== sauvegarde et restauration

@_protege
def sauvegarder(destination: str, phrase: str = "", fichiers: bool = True) -> str:
    """Sauvegarde chiffrée du nœud (identité, correspondants, messages, fichiers reçus)."""
    k = _noyau()
    r = _dans_boucle(k.sauvegarder, Path(destination), phrase or None, bool(fichiers))
    taille = Path(destination).stat().st_size if Path(destination).exists() else 0
    return _ok(taille=taille, resume={c: v for c, v in (r or {}).items() if isinstance(v, (int, float, str, bool))})


@_protege
def restaurer(source: str, phrase: str) -> str:
    """Nœud ouvert : la sauvegarde est vérifiée puis appliquée au prochain lancement."""
    r = _executer(_noyau().restaurer(Path(source), phrase), 300)
    m = r.get("manifeste") or {}
    return _ok(manifeste={c: v for c, v in m.items() if isinstance(v, (int, float, str, bool))})


@_protege
def restaurer_initial(dossier: str, source: str, phrase: str) -> str:
    """
    Premier lancement (aucune identité sur ce téléphone) : la sauvegarde devient
    le dossier du nœud. On l'ouvre ensuite avec la phrase secrète du nœud
    sauvegardé.
    """
    from nkul.core.storage import sauvegarde as _sauvegarde
    d = Path(dossier)
    if _etat["noyau"] is not None and _etat.get("dossier") and Path(_etat["dossier"]).resolve() == d.resolve():
        return _err("Le nœud est ouvert sur ce dossier : utilisez la restauration des Réglages.")
    d.parent.mkdir(parents=True, exist_ok=True)
    r = _sauvegarde.restaurer(Path(source), phrase, d)
    m = r.get("manifeste") or {}
    return _ok(manifeste={c: v for c, v in m.items() if isinstance(v, (int, float, str, bool))})


@_protege
def sauvegardes() -> str:
    """Sauvegardes automatiques présentes sur ce téléphone, et leur réglage."""
    from nkul.core.storage import sauvegarde as _sauvegarde
    k = _noyau()
    liste = [{"chemin": str(c), "nom": c.name, "taille": c.stat().st_size, "date": int(c.stat().st_mtime)}
             for c in reversed(_sauvegarde.sauvegardes_existantes(k.dossier_sauvegardes()))]
    jours = int(k.config.get("donnees.sauvegarde_auto_jours", 0) or 0)
    return _ok(sauvegardes=liste, auto_jours=jours,
               restauration=_etat.get("restauration"))


@_protege
def sauvegarde_auto_maintenant() -> str:
    from nkul.core.storage import sauvegarde as _sauvegarde
    k = _noyau()
    r = _dans_boucle(_sauvegarde.sauvegarde_automatique, k, k.dossier_sauvegardes())
    return _ok(chemin=str((r or {}).get("chemin", "")))


# ======================================================================= groupes

def _groupe(k, ref):
    g = k.groups.get(ref)
    if g is None:
        raise RuntimeError(f"Groupe introuvable : {ref}")
    return g


@_protege
def groupe(group_id: str) -> str:
    """Fiche d'un groupe : nom, fondateur, membres."""
    k = _noyau()

    def lire():
        g = _groupe(k, group_id)
        moi_id = k.identity.peer_id
        membres = []
        for m in sorted(g.members):
            p = k.registry.get(m)
            membres.append({"peer_id": m, "nom": "Moi" if m == moi_id else (p.label if p else m[:16] + "…"),
                            "moi": m == moi_id, "fondateur": m == g.founder, "connu": p is not None,
                            "en_ligne": bool(p.is_alive()) if p else False})
        return {"group_id": g.group_id, "nom": g.name, "fondateur": g.founder == moi_id, "membres": membres}
    return _ok(groupe=_dans_boucle(lire))


@_protege
def quitter_groupe(group_id: str) -> str:
    k = _noyau()

    def faire():
        g = _groupe(k, group_id)
        if not k.groups.leave(g.group_id):
            raise RuntimeError("Groupe introuvable.")
        k.groups_repo.delete(g.group_id)
        return g.name
    return _ok(nom=_dans_boucle(faire))


@_protege
def renommer_groupe(group_id: str, nom: str) -> str:
    """Nom d'affichage du groupe sur CE téléphone (le totem et l'identifiant ne changent pas)."""
    nom = nom.strip()
    if not nom:
        return _err("Nom vide.")
    k = _noyau()

    def faire():
        g = _groupe(k, group_id)
        g.name = nom
        k.groups_repo.save(g)
        return g.name
    return _ok(nom=_dans_boucle(faire))


@_protege
def inviter_groupe(group_id: str, peer_id: str) -> str:
    return inviter(group_id, [peer_id])


def _transferts_du_groupe(k, gid):
    vus, resultat = set(), []
    for t in k.transfers.all():
        if t.manifest.groupe_id != gid:
            continue
        if t.direction == "out":
            cle = (t.manifest.sha256, t.manifest.name)
            if cle in vus:
                continue
            vus.add(cle)
        resultat.append(t)
    return resultat


@_protege
def fil_groupe(group_id: str, limite: int = 80) -> str:
    """Fil d'un groupe : messages et fichiers (photos, vocaux, vidéos) mêlés, par date."""
    k = _noyau()

    def lire():
        g = _groupe(k, group_id)
        entrees = []
        for m in k.messages.group_history(g.group_id, limit=int(limite)):
            if m.msg_type == "file":
                continue
            p = k.registry.get(m.peer_id) if m.peer_id else None
            e = _msg(m)
            e["genre"] = "notice" if m.msg_type == "notice" else "message"
            e["auteur"] = "Moi" if m.direction == "out" else (p.label if p else (m.peer_id or "")[:8])
            entrees.append(e)
        for t in _transferts_du_groupe(k, g.group_id):
            f = _fiche_fichier(t)
            p = k.registry.get(t.peer_id)
            f["auteur"] = "Moi" if t.direction == "out" else (p.label if p else t.peer_id[:8])
            entrees.append(f)
        entrees.sort(key=lambda e: e.get("heure") or 0)
        return entrees
    return _ok(fil=_dans_boucle(lire))


@_protege
def envoyer_fichier_groupe(group_id: str, chemin: str) -> str:
    r = _executer(_noyau().send_file_to_group(group_id, Path(chemin)), 300)
    return _ok(proposes=r.get("proposes", []), echecs=[f"{n} ({e})" for n, e in r.get("echecs", [])])


@_protege
def envoyer_media_groupe(group_id: str, chemin: str, nature: str, duree_s: float = 0.0,
                         vignette_b64: str = "") -> str:
    import base64
    vignette = base64.b64decode(vignette_b64) if vignette_b64 else None
    r = _executer(_noyau().send_file_to_group(group_id, Path(chemin), nature=nature,
                                              duree_s=float(duree_s), vignette=vignette), 300)
    return _ok(proposes=r.get("proposes", []), echecs=[f"{n} ({e})" for n, e in r.get("echecs", [])])


# ============================================ rangement : archives, catégories, corbeille

@_protege
def archiver(peer_id: str) -> str:
    k = _noyau()
    _dans_boucle(k.donnees.archiver, peer_id)
    return _ok()


@_protege
def desarchiver(peer_id: str) -> str:
    k = _noyau()
    _dans_boucle(k.donnees.desarchiver, peer_id)
    return _ok()


@_protege
def archives() -> str:
    k = _noyau()
    return _ok(archives=_dans_boucle(k.donnees.archives))


@_protege
def corbeille() -> str:
    k = _noyau()
    return _ok(corbeille=_dans_boucle(k.donnees.corbeille),
               jours=int(getattr(k.donnees, "jours_corbeille", 30)))


@_protege
def corbeille_restaurer(peer_id: str) -> str:
    k = _noyau()
    if not _dans_boucle(k.donnees.restaurer, peer_id):
        return _err("Ce correspondant n'est pas à la corbeille.")
    return _ok()


@_protege
def corbeille_effacer(peer_id: str) -> str:
    k = _noyau()
    _dans_boucle(k.donnees.effacer_definitivement, peer_id)
    return _ok()


@_protege
def corbeille_vider() -> str:
    k = _noyau()
    return _ok(effaces=_dans_boucle(k.donnees.purger_corbeille, True))


@_protege
def ranger(peer_id: str, categorie: str) -> str:
    k = _noyau()
    _dans_boucle(k.ranger, peer_id, categorie.strip())
    return _ok()


@_protege
def categories() -> str:
    k = _noyau()

    def lire():
        noms = {getattr(p, "categorie", "") or "" for p in k.registry.all()}
        return sorted(n for n in noms if n)
    return _ok(categories=_dans_boucle(lire))


# =========================================================== ne pas déranger

@_protege
def silence(actif=None) -> str:
    """Ne pas déranger : sons et notifications coupés (les appels sonnent sans bruit)."""
    k = _noyau()
    if actif is not None:
        _dans_boucle(k.config.set, "notifications.silencieux", bool(actif))
        try:
            _dans_boucle(k.config.save)
        except Exception:  # noqa: BLE001
            pass
        k.bus.emit("notifications.silence", actif=bool(actif))
    return _ok(actif=bool(_dans_boucle(k.config.get, "notifications.silencieux", False)))


# ============================================================ partage en essaim

@_protege
def partages() -> str:
    k = _noyau()

    def lire():
        sortie = []
        for p in k.essaim.partages.values():
            r = p.resume()
            try:
                r["lien"] = p.lien.texte()
            except Exception:  # noqa: BLE001
                r["lien"] = ""
            sortie.append({c: v for c, v in r.items() if isinstance(v, (int, float, str, bool)) or v is None})
        return sortie
    return _ok(partages=_dans_boucle(lire))


@_protege
def partage_creer(chemin: str) -> str:
    p = _executer(_noyau().essaim.creer(Path(chemin)), 600)
    return _ok(lien=p.lien.texte(), nom=p.nom, empreinte=p.empreinte)


@_protege
def partage_ouvrir(lien: str, source: bool = True) -> str:
    k = _noyau()
    p = _dans_boucle(k.essaim.ouvrir, lien.strip(), devenir_source=bool(source))
    return _ok(nom=p.nom, empreinte=p.empreinte, etat=p.etat)


@_protege
def partage_arreter(empreinte: str, oublier: bool = False) -> str:
    k = _noyau()
    if not _dans_boucle(k.essaim.arreter, empreinte, oublier=bool(oublier)):
        return _err("Partage introuvable.")
    return _ok()


# ============================================================ sécurité avancée

@_protege
def panique() -> str:
    """Effacement immédiat des secrets déchiffrables ; l'application se ferme ensuite."""
    k = _noyau()
    r = _dans_boucle(k.panic)
    return _ok(bilan={c: v for c, v in (r or {}).items() if isinstance(v, (int, float, str, bool))})


@_protege
def renouveler_cles(peer_id: str = "") -> str:
    k = _noyau()
    return _ok(nombre=_dans_boucle(k.rotate_keys, peer_id or None))


@_protege
def nouvelle_identite(phrase: str) -> str:
    """Remplace l'identité de long terme (l'ancienne est archivée) — phrase du nœud exigée."""
    k = _noyau()
    r = _dans_boucle(k.rotate_identity, phrase)
    return _ok(nouveau=r.get("nouveau", ""), empreinte=r.get("empreinte", ""))


@_protege
def anonymat() -> str:
    """État de la couche d'anonymat (routage en oignon, relais, bruit de couverture) et de Tor."""
    k = _noyau()

    def lire():
        a = {c: v for c, v in k.anonymity_snapshot().items() if isinstance(v, (int, float, str, bool))}
        tor = getattr(k, "tor", None)
        a["tor"] = bool(tor and getattr(tor, "actif", False))
        return a
    return _ok(anonymat=_dans_boucle(lire))


@_protege
def anonymat_regler(actif: bool) -> str:
    return commande("/anon on" if actif else "/anon off")


# ============================================================ relais Internet

@_protege
def relais_etat() -> str:
    """
    Où en est-on pour être joint par Internet (17.18) : inscrit chez quel relais,
    à quelle adresse, et la liste « Vos relais ».
    """
    k = _noyau()
    etat = _dans_boucle(k.etat_relais)
    client = k.client_relais
    adresse = client.adresse or ""
    from nkul.core.network.relais import adresse_publique_valide, lire_adresse
    cible = lire_adresse(adresse)
    # Joignable depuis Internet : le relais est désigné par une adresse publique.
    hors_maison = bool(cible and adresse_publique_valide(cible[1]))
    return _ok(inscrit=bool(etat.get("cachee")), relais=etat.get("relais") or "",
               relais_id=etat.get("relais_id") or "", adresse=adresse,
               internet=bool(etat.get("cachee")) and hors_maison,
               serveurs=list(k.config.get("relais.serveurs", []) or []),
               demande=bool(etat.get("demande")))


@_protege
def ajouter_relais(texte: str) -> str:
    """Carte relais scannée ou collée (« nkul-relais:id@adresse:port ») → en tête de « Vos relais »."""
    k = _noyau()
    try:
        entree = _dans_boucle(k.ajouter_relais, texte)
    except ValueError as erreur:
        return _err(str(erreur))
    k.config.set("relais.adresse_cachee", True)
    with contextlib.suppress(Exception):
        k.config.save()
    return _ok(entree=entree)


@_protege
def retirer_relais(entree: str) -> str:
    k = _noyau()
    serveurs = [e for e in (k.config.get("relais.serveurs", []) or []) if e != entree]
    k.config.set("relais.serveurs", serveurs)
    with contextlib.suppress(Exception):
        k.config.save()
    return _ok(serveurs=serveurs)


@_protege
def tester_relais(texte: str = "") -> str:
    """Essai d'inscription depuis le réseau actuel — à faire en données mobiles."""
    k = _noyau()
    rapport = dict(_executer(k.tester_relais(texte or None), 20))
    if not rapport.pop("ok", False):
        return _err(rapport.pop("raison", "Relais injoignable."), **rapport)
    return _ok(**rapport)


# ============================================================== réseau local

@_protege
def reseau_local() -> str:
    """Découverte sur le Wi-Fi local (annonces) : compteur et voisins vus."""
    k = _noyau()

    def lire():
        d = getattr(k, "discovery", None)
        compteurs = dict(getattr(d, "counters", {}) or {})
        return {"lan": bool(getattr(d, "enable_lan", False)), "annonces": int(compteurs.get("lan", 0)),
                "visibilite": str(getattr(d, "visibility", ""))}
    return _ok(reseau=_dans_boucle(lire))


@_protege
def chercher_local() -> str:
    return commande("/discover --lan")
