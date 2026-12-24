"""
nkul/core/kernel/reseau.py — Adresse cachée, liste blanche, journal des
accès, statistiques, maillage de proche en proche (lot 6, 17.7).

Ces capacités sont rassemblées ici plutôt que dans kernel.py, déjà long : le
noyau hérite de `ReseauMixin`. Elles s'appuient sur ses services (transport,
registre, sécurité, base) sans en changer le fonctionnement.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

import cbor2

from ..network.relais import (
    INTERVALLE_RENOUVELLEMENT_S, encoder, est_cachee, lire_adresse,
)
from ..protocol.message import Message, MessageType

RETENTION_ACCES_JOURS = 30
MAX_ACCES = 5000


class ReseauMixin:
    """Capacités réseau et de protection ajoutées au noyau."""

    # ================================================================ relais

    def hote_public(self) -> str:
        """Hôte à annoncer pour le passage UDP d'un relais."""
        choisi = self.config.get("relais.hote_public")
        if choisi:
            return str(choisi)
        if self.public_ip:
            return self.public_ip
        annonce = (self.security.local_endpoint or "")
        if annonce and not est_cachee(annonce) and ":" in annonce:
            return annonce.rsplit(":", 1)[0].strip("[]")
        return self._adresse_locale() or "127.0.0.1"

    def _message_relais(self, destinataire: str, corps: dict, allegee: bool = True) -> bytes:
        msg = Message.create(self.identity.peer_id, destinataire, encoder(corps),
                             MessageType.RELAIS, ttl=120)
        # Une trame de relais annonce l'adresse RÉELLE (le relais en a besoin
        # pour répondre) — jamais l'adresse « relais: » elle-même.
        msg.header.advertised_endpoint = self._adresse_directe()
        # Preuve allégée seulement là où l'autre bout l'admet : la connexion à
        # NOTRE relais (il y écrit) et les réponses d'un relais à ses inscrits.
        # Un relais tiers, qui ne nous connaît pas, exige la preuve complète.
        self.security.prepare_outbound(msg, self.identity.signing_key, allegee=allegee)
        return msg.to_bytes()

    def _adresse_directe(self) -> str | None:
        annonce = self.security.local_endpoint
        if annonce and not est_cachee(annonce):
            return annonce
        return getattr(self, "_adresse_directe_memo", None)

    async def envoyer_relais(self, pair_id: str, fiche: dict, corps: dict) -> bool:
        """Rôle relais : écrit à un client, par la connexion qu'il a ouverte."""
        retour, canal = fiche.get("retour"), fiche.get("canal")
        brut = self._message_relais(pair_id, corps)
        interne = getattr(self.transport, "interne", self.transport)
        if canal:
            return await interne.send(retour or "", brut, canal)
        if retour:
            return await interne.send(retour, brut)
        return False

    async def envoyer_au_relais(self, corps: dict) -> bool:
        """Rôle client : écrit à NOTRE relais, en direct (lui seul connaît notre adresse)."""
        client = self.client_relais
        if client.relais is None:
            return False
        relais_id, relais_endpoint = client.relais
        return await self.envoyer_a_un_relais(relais_id, relais_endpoint, corps)

    async def envoyer_a_un_relais(self, relais_id: str, relais_endpoint: str, corps: dict) -> bool:
        client = self.client_relais
        le_notre = bool(client.inscrit and client.relais and client.relais[0] == relais_id)
        brut = self._message_relais(relais_id, corps, allegee=le_notre)
        interne = getattr(self.transport, "interne", self.transport)
        if await interne.send(relais_endpoint, brut):     # direct : seul le relais nous voit
            return True
        # 17.18 : l'adresse d'un relais change (réseau local ↔ Internet, box
        # redémarrée). On essaie les autres adresses qu'on lui connaît.
        pair = self.registry.get(relais_id)
        if pair is None:
            return False
        from ..network.relais import adresses_pour
        for autre in adresses_pour(pair):
            if autre != relais_endpoint and await interne.send(autre, brut):
                return True
        return False

    def memoriser_adresse_internet(self, pair) -> None:
        """Garde l'adresse Internet d'un pair (base comprise) : elle survit au redémarrage."""
        with contextlib.suppress(Exception):
            if self.peers_repo is not None:
                self.peers_repo.set_adresse_internet(pair.peer_id, pair.adresse_internet or "")

    def noter_adresse_internet(self, pair, texte) -> bool:
        """
        Adresse Internet annoncée par un pair dans une trame SIGNÉE (sonde,
        carte, réponse de relais). Retourne True si elle est nouvelle.
        """
        from ..network.relais import adresse_publique_valide
        adresse = adresse_publique_valide(texte)
        if pair is None or not adresse or adresse == pair.adresse_internet:
            return False
        pair.adresse_internet = adresse
        self.memoriser_adresse_internet(pair)
        return True

    async def _sur_relais(self, emetteur: str, msg, retour: str | None, canal: str | None) -> None:
        try:
            corps = cbor2.loads(msg.payload)
        except Exception:
            self._reject("MALFORMED", emetteur, "", -1.0)
            return
        if not isinstance(corps, dict):
            return
        op = corps.get("op")
        if op in ("inscrire", "quitter", "vers", "allouer", "liberer"):
            await self.serveur_relais.recevoir(emetteur, corps, retour, canal)
            return
        client = self.client_relais
        if op == "de":
            if client.relais is None or emetteur != client.relais[0]:
                return                          # remise d'un relais qui n'est pas le nôtre
            donnees = corps.get("d")
            if isinstance(donnees, bytes):
                await self.handle_raw(donnees, f"relais:{emetteur}", None)
            return
        if client.sur_reponse(emetteur, corps):
            if op == "refus" and corps.get("appel") is None:
                self.noter_acces("relais : inscription refusée", emetteur, retour, "avert")

    def adresse_cachee(self) -> bool:
        """Notre adresse est-elle effectivement cachée derrière un relais ?"""
        return bool(self.config.get("relais.adresse_cachee", True)
                    and self.client_relais.inscrit and self.client_relais.adresse)

    def _appliquer_adresse(self) -> None:
        """Adresse annoncée (enveloppes, annuaire) : celle du relais quand on se cache."""
        if self.adresse_cachee():
            directe = self.security.local_endpoint
            if directe and not est_cachee(directe):
                self._adresse_directe_memo = directe
            self.security.local_endpoint = self.client_relais.adresse
            if self.discovery is not None:
                self.discovery.adresse_relais = self.client_relais.adresse
        else:
            if est_cachee(self.security.local_endpoint):
                self.security.local_endpoint = None
                self._annoncer_adresse()
            if self.discovery is not None:
                self.discovery.adresse_relais = None

    async def activer_relais(self) -> dict:
        """Cherche un relais et s'y inscrit. Retourne l'état."""
        if self.config.get("relais.adresse_cachee", True):
            avant = self.client_relais.relais if self.client_relais.inscrit else None
            ok = await self.client_relais.inscrire()
            self._appliquer_adresse()
            apres = self.client_relais.relais if ok else None
            if apres != avant:
                self.bus.emit("relais.etat", etat=self.etat_relais())
                if ok:
                    pair = self.registry.get(apres[0])
                    self.noter_acces("adresse cachée par le relais " +
                                     (pair.label if pair else apres[0][:12]), apres[0], apres[1])
        return self.etat_relais()

    def etat_relais(self) -> dict:
        client = self.client_relais
        relais = self.registry.get(client.relais[0]) if client.relais else None
        return {
            "demande": bool(self.config.get("relais.adresse_cachee", True)),
            "cachee": self.adresse_cachee(),
            "relais": (relais.label if relais else (client.relais[0][:16] if client.relais else None)),
            "relais_id": client.relais[0] if client.relais else None,
            "adresse_annoncee": self.security.local_endpoint,
            "depuis": client.depuis if client.inscrit else 0,
            "serveur": self.serveur_relais.etat(),
        }

    # ======================================================= relais de la maison

    VERDICTS_RELAIS_MAISON = {
        "pret": "Ce PC est joignable depuis Internet : il peut servir de relais à vos contacts.",
        "cgnat": ("Votre box n'a pas de véritable adresse publique : l'opérateur la partage "
                  "entre plusieurs abonnés (CGNAT). Rien ne peut entrer depuis Internet. "
                  "Demandez une adresse IP publique (ou « fixe ») à votre fournisseur, ou "
                  "installez le relais chez un proche qui en a une."),
        "double": ("Un second équipement traduit les adresses entre votre box et Internet "
                   "(double NAT : routeur derrière la box, ou opérateur). Ouvrez le port sur "
                   "chaque équipement, ou passez la box en mode « bridge »."),
        "fermé": ("La box n'a pas accepté d'ouvrir le port automatiquement (UPnP absent ou "
                  "désactivé). Activez l'UPnP dans l'interface de la box, ou créez à la main "
                  "une redirection du port {port} (TCP et UDP) vers ce PC, puis indiquez "
                  "ci-dessous l'adresse publique ou le nom fixe (DynDNS)."),
        "désactivé": "L'ouverture automatique du port est désactivée dans les réglages.",
    }

    async def relais_maison(self, actif: bool | None = None, nom_public: str | None = None) -> dict:
        """
        « Ce PC sert de relais Internet » (17.18).

        Le relais doit être joignable depuis Internet : on ouvre le port de la
        box (TCP pour les messages, UDP pour l'annuaire et les appels), on cesse
        de se cacher derrière un autre relais (un relais se joint en direct) et
        l'on sert ses contacts. Retourne le verdict — prêt, CGNAT, double NAT,
        port fermé — et la « carte relais » à donner à ses appareils.
        """
        if nom_public is not None:
            self.config.set("relais.nom_public", nom_public.strip()[:80])
        if actif is not None:
            self.config.set("relais.maison", bool(actif))
            if actif:
                self.config.set("network.ouverture_auto_port", True)
                self.config.set("relais.adresse_cachee", False)
                if self.config.get("relais.servir", "contacts") == "off":
                    self.config.set("relais.servir", "contacts")
                if not int(self.config.get("relais.port_udp", 0) or 0) and self.transport:
                    # Port fixe pour le passage des appels : il faut pouvoir l'ouvrir sur la box.
                    self.config.set("relais.port_udp", int(self.transport.port) + 3)
        with contextlib.suppress(Exception):
            self.config.save()
        if self.config.get("relais.maison", False):
            with contextlib.suppress(Exception):
                await self._ouvrir_relais_maison()
            if self.client_relais.inscrit and not self.config.get("relais.adresse_cachee", True):
                with contextlib.suppress(Exception):
                    await self.envoyer_au_relais({"op": "quitter"})
                self.client_relais.inscrit = False
                self._appliquer_adresse()
        return self.etat_relais_maison()

    async def _ouvrir_relais_maison(self) -> None:
        if not self._ouverture_box_voulue():
            return
        await self.ouvrir_ports_box()
        port_udp = int(self.config.get("relais.port_udp", 0) or 0)
        serveur = self.serveur_relais
        if port_udp:
            with contextlib.suppress(OSError):
                await serveur.demarrer_udp(self.config.get("network.transport_host", "0.0.0.0"),
                                           port_udp)
        if serveur.passage is not None and self.ports_box is not None and self.ports_box.redirections:
            from ...services.port_mapping import PortMappingError
            with contextlib.suppress(PortMappingError, OSError):
                await self.ports_box.ouvrir(serveur.passage.port, "UDP")

    def carte_relais(self) -> str | None:
        """« identifiant@adresse:port » — à saisir ou scanner dans « Vos relais »."""
        from ..network.relais import adresse_internet_noeud
        adresse = adresse_internet_noeud(self)
        if not adresse or self.identity is None:
            return None
        return f"{self.identity.peer_id}@{adresse}"

    def etat_relais_maison(self) -> dict:
        from ..network.relais import adresse_internet_noeud
        box = dict(getattr(self, "etat_box", None) or {})
        etat_box = box.get("etat", "fermé")
        adresse = adresse_internet_noeud(self)
        if adresse:
            verdict = "pret"
        elif etat_box in ("cgnat", "double", "désactivé"):
            verdict = etat_box
        else:
            verdict = "fermé"
        port = getattr(self.transport, "port", 0) if self.transport else 0
        return {
            "actif": bool(self.config.get("relais.maison", False)),
            "verdict": verdict,
            "explication": self.VERDICTS_RELAIS_MAISON.get(verdict, "").format(port=port),
            "adresse": adresse,
            "carte": self.carte_relais(),
            "nom_public": self.config.get("relais.nom_public", "") or "",
            "box": box,
            "ip_publique": self.public_ip,
            "port": port,
            "port_udp": self.serveur_relais.passage.port if self.serveur_relais.passage else
                        int(self.config.get("relais.port_udp", 0) or 0),
            "politique": self.serveur_relais.politique,
            "inscrits": len(self.serveur_relais.etat().get("inscrits", [])),
        }

    def ajouter_relais(self, texte: str) -> str:
        """Ajoute « identifiant@hôte:port » à « Vos relais » (en tête). Retourne l'entrée retenue."""
        from ..network.relais import lire_udp
        texte = (texte or "").strip()
        if texte.lower().startswith("nkul-relais:"):
            texte = texte.split(":", 1)[1].strip()
        ident, _, endpoint = texte.partition("@")
        ident = ident.strip().lower()
        endpoint = endpoint.strip()
        if len(ident) != 64 or any(c not in "0123456789abcdef" for c in ident) \
                or lire_udp(endpoint) is None:
            raise ValueError("Carte relais illisible : attendu « identifiant@adresse:port ».")
        entree = f"{ident}@{endpoint}"
        serveurs = [e for e in (self.config.get("relais.serveurs", []) or [])
                    if isinstance(e, str) and not e.startswith(ident + "@")]
        self.config.set("relais.serveurs", [entree] + serveurs)
        self.client_relais.essais.pop(ident, None)
        with contextlib.suppress(Exception):
            self.config.save()
        return entree

    async def tester_relais(self, texte: str | None = None, delai_s: float = 6.0) -> dict:
        """
        Essaie, depuis le réseau où l'on est EN CE MOMENT, de s'inscrire auprès
        d'un relais (le premier de « Vos relais » par défaut). À faire en
        données mobiles : c'est le seul moyen de prouver que le relais de la
        maison est joignable depuis Internet.
        """
        import time as _t
        from ..network.relais import lire_udp
        if texte:
            entree = texte.strip()
        else:
            serveurs = self.config.get("relais.serveurs", []) or []
            if not serveurs:
                return {"ok": False, "raison": "Aucun relais dans vos réglages."}
            entree = serveurs[0]
        ident, _, endpoint = entree.partition("@")
        hote_port = lire_udp(endpoint)
        if len(ident) != 64 or hote_port is None:
            return {"ok": False, "raison": "Carte relais illisible."}
        debut = _t.monotonic()
        try:
            _l, ecrivain = await asyncio.wait_for(asyncio.open_connection(*hote_port), 5.0)
            ecrivain.close()
        except asyncio.TimeoutError:
            return {"ok": False, "etape": "connexion",
                    "raison": f"{endpoint} ne répond pas : port fermé sur la box, PC éteint, "
                              "ou box en CGNAT."}
        except OSError as erreur:
            return {"ok": False, "etape": "connexion",
                    "raison": f"{endpoint} refuse la connexion ({erreur.strerror or erreur})."}
        client = self.client_relais
        ok = await client._inscrire_aupres(ident, endpoint, delai_s) if not (
            client.inscrit and client.relais and client.relais[0] == ident) else True
        duree = round((_t.monotonic() - debut) * 1000)
        if not ok:
            return {"ok": False, "etape": "inscription", "duree_ms": duree,
                    "raison": "Le relais répond, mais n'a pas accepté l'inscription : sur le "
                              "PC relais, ce téléphone doit être un contact authentifié "
                              "(ou le relais doit servir « à tout le monde »)."}
        self._appliquer_adresse()
        self.bus.emit("relais.etat", etat=self.etat_relais())
        return {"ok": True, "duree_ms": duree, "adresse": client.adresse,
                "raison": "Relais joignable depuis ce réseau : inscription acceptée."}

    async def _veiller_relais(self) -> None:
        """Inscription tenue à jour ; changement de relais si le nôtre se tait."""
        await asyncio.sleep(1.0)
        while self.running:
            with contextlib.suppress(Exception):
                if self.config.get("relais.adresse_cachee", True):
                    await self.activer_relais()
                elif self.client_relais.inscrit:
                    with contextlib.suppress(Exception):
                        await self.envoyer_au_relais({"op": "quitter"})
                    self.client_relais.inscrit = False
                    self._appliquer_adresse()
                    self.bus.emit("relais.etat", etat=self.etat_relais())
            await asyncio.sleep(INTERVALLE_RENOUVELLEMENT_S if self.client_relais.inscrit else 15)

    # ============================================================ appels cachés

    def _appel_masque(self, peer) -> bool:
        """
        L'appel avec ce correspondant doit-il cacher notre adresse ?

        Oui dès que nous nous cachons — sauf si ce correspondant est NOTRE relais :
        il connaît déjà notre adresse, et faire transiter le flux par lui pour
        aller… chez lui n'apporterait que de la latence.
        """
        if peer is None or not self.adresse_cachee():
            return False
        relais = self.client_relais.relais
        return not (relais and relais[0] == peer.peer_id)

    async def _passage_appel(self, session, call_id: str):
        """Appelant caché : (passage proposé, adresses à annoncer, port à annoncer)."""
        from ..network.relais import lire_udp
        alloc = await self.client_relais.allouer(call_id)
        adresse = lire_udp(alloc["udp"]) if alloc else None
        if adresse is not None:
            session.relais_udp = (adresse, alloc["jetons"][0])
            session.passage_alloue = True
            rel = {"udp": alloc["udp"], "j": alloc["jetons"][1], "rid": self.client_relais.relais[0]}
            return rel, [adresse[0]], adresse[1]
        # Pas de passage UDP : le flux suivra la messagerie, elle-même relayée.
        session.masque = True
        return None, ["0.0.0.0"], session.port_local

    async def _passage_reponse(self, session, peer) -> dict | None:
        """
        Appelé : choisit le chemin du flux. Retourne le passage à proposer à
        l'appelant (s'il ne se cache pas et que nous si), sinon None.
        """
        from ..network.relais import lire_udp
        client = self.client_relais
        rel = session.rel_distant
        if rel:
            adresse = lire_udp(rel.get("udp"))
            jeton = rel.get("j")
            if adresse is None:
                session.masque = True
                return None
            if not self._appel_masque(peer):
                session.relais_udp = (adresse, jeton)           # son relais, à visage découvert
                return None
            if client.relais and rel.get("rid") == client.relais[0]:
                session.relais_udp = (adresse, jeton)           # même relais : un seul passage
                return None
            # Deux relais en chaîne : le nôtre fait suivre vers le sien. Aucun des
            # deux correspondants n'apprend l'adresse de l'autre, ni son relais la nôtre.
            alloc = await client.allouer(session.call_id, suite={"udp": rel["udp"], "j": jeton})
            if alloc and lire_udp(alloc["udp"]):
                session.relais_udp = (lire_udp(alloc["udp"]), alloc["jetons"][0])
                session.passage_alloue = True
            else:
                session.masque = True
            return None
        if session.masque_distant:
            session.masque = True                               # l'appelant n'a pas de passage
            return None
        if not self._appel_masque(peer):
            return None
        alloc = await client.allouer(session.call_id)
        if alloc and lire_udp(alloc["udp"]):
            session.relais_udp = (lire_udp(alloc["udp"]), alloc["jetons"][0])
            session.passage_alloue = True
            return {"udp": alloc["udp"], "j": alloc["jetons"][1], "rid": client.relais[0]}
        session.masque = True
        return None

    # ========================================================== liste blanche

    def liste_blanche_admet(self, pair_id: str, type_message=None) -> bool:
        """
        « off » (défaut) : tout correspondant authentifiable est admis.
        « contacts » : seuls ceux que vous avez adoptés (nommés, ajoutés, cartes).
        « approuves » : seuls ceux dont l'empreinte est vérifiée — les contacts
        non encore vérifiés peuvent seulement s'authentifier, pour permettre la
        vérification.
        """
        mode = self.config.get("securite.liste_blanche", "off")
        if mode == "off":
            return True
        peer = self.registry.get(pair_id)
        if peer is None or peer.blocked:
            return False
        if mode == "approuves" and not peer.trusted:
            return self._est_connu(peer) and type_message in (
                MessageType.HANDSHAKE_INIT, MessageType.HANDSHAKE_RESP, MessageType.ACK,
                MessageType.PING, MessageType.PONG)
        return self._est_connu(peer)

    # ========================================================== journal des accès

    def noter_acces(self, evenement: str, pair_id: str | None = None,
                    adresse: str | None = None, gravite: str = "info") -> None:
        """
        Consigne un accès. Les rafales identiques (une inondation) ne laissent
        qu'une ligne par minute : le journal sert à comprendre, pas à remplir le disque.
        """
        if getattr(self, "db", None) is None:
            return
        cle = (evenement, pair_id or "", (adresse or "").rsplit(":", 1)[0])
        maintenant = time.time()
        recents = self.__dict__.setdefault("_acces_recents", {})
        if maintenant - recents.get(cle, 0) < 60:
            return
        recents[cle] = maintenant
        if len(recents) > 2000:
            for k in sorted(recents, key=recents.get)[:1000]:
                recents.pop(k, None)
        with contextlib.suppress(Exception):
            self.db.execute(
                "INSERT INTO acces (ts, evenement, peer_id, adresse, gravite) VALUES (?, ?, ?, ?, ?)",
                (int(maintenant), evenement[:120], pair_id or "",
                 self.db.encrypt(adresse) if adresse else None, gravite))
            self.bus.emit("acces.note", evenement=evenement, peer_id=pair_id, gravite=gravite)

    def _brancher_journal(self) -> None:
        """Les événements de sécurité du noyau alimentent le journal des accès."""
        bus = self.bus
        bus.subscribe("peer.authenticated", lambda peer, **_: self.noter_acces(
            "authentification réussie", peer.peer_id, peer.endpoint))
        bus.subscribe("peer.auth_failed", lambda peer, **_: self.noter_acces(
            "échec d'authentification", peer.peer_id, peer.endpoint, "avert"))
        bus.subscribe("access.locked", lambda raison="", **_: self.noter_acces(
            f"poste verrouillé ({raison})" if raison else "poste verrouillé"))
        bus.subscribe("call.refused_untrusted", lambda peer, connu=False, **_: self.noter_acces(
            "appel d'un correspondant non authentifié refusé", peer.peer_id, None, "avert"))

        graves = {"BAD_SIGNATURE", "DECRYPT_FAIL", "REPLAY", "PEER_BANNED", "BAD_POW",
                  "RATE_LIMIT_ORIGIN", "RATE_LIMIT", "PEER_BLOCKED", "LISTE_BLANCHE"}

        def _rejet(code, peer_id=None, **_):
            if code in graves:
                self.noter_acces(f"trame rejetée : {code}", peer_id, None,
                                 "alerte" if code in ("BAD_SIGNATURE", "DECRYPT_FAIL", "REPLAY") else "avert")
        bus.subscribe("security.rejected", _rejet)

    def journal_acces(self, limite: int = 300, pair_id: str | None = None,
                      gravite: str | None = None) -> list[dict]:
        if getattr(self, "db", None) is None:
            return []
        sql, params = "SELECT * FROM acces", []
        conditions = []
        if pair_id:
            conditions.append("peer_id = ?")
            params.append(pair_id)
        if gravite:
            conditions.append("gravite = ?")
            params.append(gravite)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(int(limite))
        lignes = []
        for r in self.db.query(sql, tuple(params)):
            adresse = ""
            if r["adresse"]:
                with contextlib.suppress(Exception):
                    adresse = self.db.decrypt(r["adresse"]).decode("utf-8", "replace")
            pair = self.registry.get(r["peer_id"]) if r["peer_id"] else None
            lignes.append({"ts": r["ts"], "evenement": r["evenement"], "peer_id": r["peer_id"],
                           "nom": pair.label if pair else (r["peer_id"][:12] if r["peer_id"] else ""),
                           "adresse": adresse, "gravite": r["gravite"]})
        return lignes

    def purger_acces(self) -> int:
        if getattr(self, "db", None) is None:
            return 0
        limite = int(time.time()) - RETENTION_ACCES_JOURS * 86400
        n = self.db.execute("DELETE FROM acces WHERE ts < ?", (limite,)).rowcount
        trop = self.db.query_one("SELECT COUNT(*) AS n FROM acces")["n"] - MAX_ACCES
        if trop > 0:
            n += self.db.execute(
                "DELETE FROM acces WHERE id IN (SELECT id FROM acces ORDER BY ts ASC LIMIT ?)",
                (trop,)).rowcount
        return n

    # ========================================================== statistiques

    def statistiques(self, jours: int = 30) -> dict:
        """Activité des `jours` derniers jours, calculée sur la base locale."""
        db = self.db
        depuis = int(time.time()) - jours * 86400
        resultat: dict = {"jours": jours}
        if db is None:
            return resultat
        par_jour: dict[str, dict] = {}
        for r in db.query(
                "SELECT strftime('%Y-%m-%d', timestamp, 'unixepoch', 'localtime') AS j, "
                "direction, COUNT(*) AS n FROM messages WHERE timestamp >= ? "
                "GROUP BY j, direction", (depuis,)):
            par_jour.setdefault(r["j"], {"envoyes": 0, "recus": 0})[
                "envoyes" if r["direction"] == "out" else "recus"] += r["n"]
        resultat["messages_par_jour"] = dict(sorted(par_jour.items()))
        totaux = db.query_one(
            "SELECT SUM(direction = 'out') AS envoyes, SUM(direction = 'in') AS recus "
            "FROM messages WHERE timestamp >= ?", (depuis,))
        resultat["messages"] = {"envoyes": totaux["envoyes"] or 0, "recus": totaux["recus"] or 0}
        appels = db.query_one(
            "SELECT COUNT(*) AS n, SUM(duree_s) AS duree, SUM(issue = 'manqué') AS manques, "
            "SUM(video) AS videos FROM appels WHERE debut >= ?", (depuis,))
        resultat["appels"] = {"nombre": appels["n"] or 0, "duree_s": appels["duree"] or 0,
                              "manques": appels["manques"] or 0, "video": appels["videos"] or 0}
        principaux = []
        for r in db.query(
                "SELECT peer_id, COUNT(*) AS n FROM messages WHERE timestamp >= ? AND group_id IS NULL "
                "GROUP BY peer_id ORDER BY n DESC LIMIT 5", (depuis,)):
            pair = self.registry.get(r["peer_id"])
            principaux.append({"nom": pair.label if pair else r["peer_id"][:12], "messages": r["n"]})
        resultat["principaux"] = principaux
        transferts = [t for t in self.transfers.all()
                      if (t.manifest.created_at or 0) >= depuis]
        resultat["fichiers"] = {
            "envoyes": sum(1 for t in transferts if t.direction == "out"),
            "recus": sum(1 for t in transferts if t.direction == "in"),
            "octets": sum(t.manifest.size for t in transferts if t.state == "complet"),
        }
        resultat["securite"] = {"rejets": sum(self.security.rejections.values()),
                                "par_motif": dict(sorted(self.security.rejections.items(),
                                                         key=lambda kv: -kv[1])[:8])}
        resultat["reseau"] = {"correspondants": len(self.registry),
                              "en_ligne": len(self.registry.alive()),
                              "envoyes_session": self.stats.get("envoyés", 0),
                              "recus_session": self.stats.get("reçus", 0),
                              "differes_session": self.stats.get("différés", 0)}
        resultat["relais"] = self.etat_relais()
        acces = db.query_one("SELECT COUNT(*) AS n, SUM(gravite != 'info') AS alertes "
                             "FROM acces WHERE ts >= ?", (depuis,))
        resultat["acces"] = {"evenements": acces["n"] or 0, "alertes": acces["alertes"] or 0}
        resultat["demarre_depuis_s"] = int(time.time() - getattr(self, "_demarre_a", time.time()))
        return resultat

    # ========================================================== maillage

    async def demarrer_proximite(self) -> dict:
        """Ouvre les liens de proximité demandés (Bluetooth, lien simulé des essais)."""
        from ..network.proximite import LienBluetooth, LienSimule, bluetooth_disponible
        rapport = {}
        actifs = {type(l).__name__ for l in self.maillage.liens if l.actif}
        nom_simule = self.config.get("proximite.simule")
        if nom_simule and "LienSimule" not in actifs:
            lien = LienSimule(str(nom_simule))
            self._brancher_salut(lien)
            self.maillage.ajouter(lien)
            await lien.start()
            rapport["simule"] = True
        # Un hôte peut fournir son propre lien Bluetooth (l'application Android :
        # l'API Bluetooth du système, pas les sockets de Python).
        fabrique = getattr(self, "_fabrique_bluetooth", None)
        deja = any(isinstance(l, LienBluetooth) and l.actif for l in self.maillage.liens)
        if self.config.get("proximite.bluetooth", False) and not deja:
            if fabrique is None and not bluetooth_disponible():
                rapport["bluetooth"] = "indisponible sur ce système"
            else:
                lien = (fabrique or LienBluetooth)(int(self.config.get("proximite.canal", 5) or 5))
                self._brancher_salut(lien)
                try:
                    await lien.start()
                    self.maillage.ajouter(lien)
                    rapport["bluetooth"] = f"en écoute, canal {lien.canal}"
                except OSError as erreur:
                    rapport["bluetooth"] = f"échec : {erreur}"
        await self._demarrer_lora(actifs, rapport)
        # Les voisins connus (adresse de proximité) sont salués : ils deviennent
        # des voisins identifiés du maillage. (La radio LoRa, elle, diffuse son
        # salut à tous : un salut par correspondant gaspillerait l'antenne.)
        for pair in self.registry.all():
            if pair.endpoint and pair.endpoint.startswith(("bt://", "sim://")) and not pair.blocked:
                asyncio.ensure_future(self._saluer_voisin(pair.peer_id))
        if "bluetooth" in rapport or "lora" in rapport:
            # L'état du Bluetooth était calculé… puis ignoré au démarrage : un
            # échec d'ouverture restait invisible (17.14).
            from ..network.proximite import journal_bt
            for cle, nom in (("bluetooth", "Bluetooth"), ("lora", "LoRa")):
                if cle in rapport:
                    journal_bt(f"démarrage du {nom} : {rapport[cle]}")
            self.bus.emit("proximite.rapport", rapport=rapport)
        return rapport

    async def _demarrer_lora(self, actifs: set, rapport: dict) -> None:
        """Radio LoRa Meshtastic (17.15) — ou radio simulée des essais."""
        from ..network.lora import (LienLoRa, RadioMeshtastic, RadioSimulee,
                                    meshtastic_disponible)
        if "LienLoRa" in actifs:
            return
        simulee = self.config.get("lora.simule")
        if not simulee and not self.config.get("lora.actif", False):
            return
        fabrique = getattr(self, "_fabrique_radio", None)      # hôte : radio par BLE (Android)
        if simulee:
            radio = RadioSimulee(str(simulee))
        elif fabrique is not None:
            radio = fabrique(self.config.get("lora.port") or None)
        elif not meshtastic_disponible():
            rapport["lora"] = ("indisponible : la bibliothèque « meshtastic » manque "
                               "(pip install meshtastic)")
            return
        else:
            radio = RadioMeshtastic(self.config.get("lora.port") or None)
        lien = LienLoRa(radio,
                        intervalle_s=float(self.config.get("lora.intervalle_s", 3.0)),
                        annonce_s=float(self.config.get("lora.annonce_s", 600)),
                        annoncer=bool(self.config.get("lora.annonce", True)))
        self._brancher_salut(lien)
        try:
            await lien.start()
        except OSError as erreur:
            rapport["lora"] = f"échec : {erreur}"
            return
        self.maillage.ajouter(lien)
        rapport["lora"] = f"radio {lien.noeud} prête" + (
            f" sur {radio.port}" if getattr(radio, "port", None) else "")
        if self.maillage.est_passerelle():
            # Passerelle : les postes du réseau local doivent le savoir tout de suite.
            rapport["lora"] += " — passerelle pour le réseau local"
            asyncio.ensure_future(self._rafale_annonces())

    # ===================================================== Wi-Fi sans routeur (17.15)

    def point_acces(self):
        """Le réseau Wi-Fi que ce poste ouvre lui-même (créé à la demande)."""
        if getattr(self, "_point_acces", None) is None:
            from ..network.wifi_local import PointAcces
            self._point_acces = PointAcces(self.config.get("wifi.methode") or None)
        return self._point_acces

    async def creer_wifi(self, ssid: str | None = None, cle: str | None = None) -> dict:
        """Ouvre le réseau (ErreurWifi en cas d'échec), puis s'y annonce aussitôt."""
        boucle = asyncio.get_running_loop()
        point = self.point_acces()
        etat = await boucle.run_in_executor(None, point.creer, ssid, cle)
        if point.methode and point.methode != self.config.get("wifi.methode"):
            # La méthode qui marche sur CETTE carte sera essayée d'abord la prochaine fois.
            self.config.set("wifi.methode", point.methode)
            point.preferee = point.methode
        self.noter_acces(f"réseau Wi-Fi sans routeur ouvert : {etat['ssid']}"
                         + (f" ({etat.get('methode_libelle')})" if etat.get("methode_libelle") else ""),
                         None, None)
        asyncio.ensure_future(self._rafale_annonces())
        return etat

    async def fermer_wifi(self) -> bool:
        if getattr(self, "_point_acces", None) is None:
            return False
        return await asyncio.get_running_loop().run_in_executor(None, self._point_acces.arreter)

    async def rejoindre_wifi(self, ssid: str, cle: str) -> str:
        from ..network.wifi_local import rejoindre
        texte = await asyncio.get_running_loop().run_in_executor(None, rejoindre, ssid, cle)
        asyncio.ensure_future(self._rafale_annonces())
        return texte

    async def _rafale_annonces(self) -> None:
        """
        Nouveau réseau : on s'y annonce tout de suite, puis encore quelques fois
        — le temps que l'adresse IP soit attribuée (DHCP), au lieu d'attendre
        le tour normal de 30 s.
        """
        decouverte = getattr(self, "discovery", None)
        if decouverte is None:
            return
        for attente in (2, 3, 5, 10):
            await asyncio.sleep(attente)
            with contextlib.suppress(Exception):
                decouverte.broadcast_once()

    def lien_lora(self):
        """Le lien LoRa actif, ou None."""
        return next((l for l in self.maillage.liens
                     if l.actif and type(l).__name__ == "LienLoRa"), None)

    async def arreter_lora(self) -> bool:
        arrete = False
        for lien in list(self.maillage.liens):
            if type(lien).__name__ == "LienLoRa":
                if lien.actif:
                    await lien.stop()
                    arrete = True
                self.maillage.liens.remove(lien)
        return arrete

    # ===================================================== découverte de proximité (17.8)

    def _brancher_salut(self, lien) -> None:
        """Le lien se présente par un salut signé et signale ceux qu'il reçoit."""
        from ..network.proximite import fabriquer_salut
        canal = getattr(lien, "canal", 0)
        lien.salut = lambda: fabriquer_salut(self.identity, canal,
                                             self.config.get("node.alias") or "")
        lien.on_salut = self._sur_salut

    def _sur_salut(self, contenu: dict, adresse: str) -> None:
        """
        Un appareil voisin s'est présenté (signature vérifiée par le lien).

        Inconnu : il rejoint les pairs découverts, comme une annonce du réseau
        local — l'utilisateur décide de l'adopter. Correspondant connu : son
        adresse de proximité devient une route (directe s'il n'en a pas
        d'autre, de secours sinon, par le maillage).
        """
        from ..network.proximite import est_proche
        pair_id = str(contenu.get("peer_id") or "")
        if not pair_id or self.identity is None or pair_id == self.identity.peer_id:
            return
        mode = self.config.get("securite.liste_blanche", "off")
        connu = pair_id in self.registry
        if not connu and mode != "off":
            self.noter_acces("salut de proximité refusé (liste blanche)", pair_id, adresse, "avert")
            return
        peer = self.registry.get(pair_id) if connu else None
        if peer is not None and peer.blocked:
            return
        from ..network.proximite import nom_propre
        nom = nom_propre(contenu.get("nom"))
        if peer is None:
            if adresse.startswith("lora://") and not self._decouverte_radio_permise():
                # À plusieurs kilomètres, n'importe qui peut fabriquer des milliers
                # d'identités : la radio n'ajoute que 20 inconnus par heure (17.15).
                self.noter_acces("salut radio ignoré (trop de découvertes par radio)",
                                 pair_id, adresse, "avert")
                return
            peer = self.registry.add(pair_id, endpoint=adresse,
                                     source="lora" if adresse.startswith("lora://") else "bluetooth")
            peer.nom_annonce = nom
            peer.touch()
            self.noter_acces("appareil NKUL découvert à proximité", pair_id, adresse)
            self._on_discovered(peer)
        else:
            if not peer.endpoint or (est_proche(peer.endpoint)
                                     and self._route_proche_preferable(peer.endpoint, adresse)):
                peer.endpoint = adresse
            if nom:
                peer.nom_annonce = nom
            peer.touch()
            self._persist_peer(peer)
        if nom:
            with contextlib.suppress(Exception):
                self.peers_repo.set_nom_annonce(pair_id, nom)
        self.maillage.noter_voisin(pair_id, adresse)
        self.bus.emit("proximite.voisin", peer=peer, adresse=adresse, nouveau=not connu)
        if connu:
            asyncio.ensure_future(self._saluer_voisin(pair_id))

    DECOUVERTES_RADIO_PAR_HEURE = 20

    def _decouverte_radio_permise(self) -> bool:
        maintenant = time.monotonic()
        recentes = [t for t in self.__dict__.get("_decouvertes_radio", []) if maintenant - t < 3600]
        if len(recentes) >= self.DECOUVERTES_RADIO_PAR_HEURE:
            self._decouvertes_radio = recentes
            return False
        self._decouvertes_radio = recentes + [maintenant]
        return True

    def _route_proche_preferable(self, actuelle: str, nouvelle: str) -> bool:
        """
        Un voisin entendu par la radio LoRa ne remplace pas sa route Bluetooth :
        le Bluetooth porte fichiers et images, la radio non (17.15). Hors de
        portée Bluetooth, le maillage prend le relais — par la radio s'il le faut.
        """
        return not nouvelle.startswith("lora://") or actuelle.startswith(("lora://", "maille://"))

    async def decouvrir_bluetooth(self, recherche_s: float = 0.0) -> dict:
        """
        Essaie chaque appareil Bluetooth connu du système ; ceux qui répondent
        par un salut NKUL deviennent des voisins (découverts ou correspondants).
        """
        from ..network.proximite import LienBluetooth, LienSimule, appareils_systeme, ecrire_bt
        lien = next((l for l in self.maillage.liens
                     if l.actif and isinstance(l, (LienBluetooth, LienSimule))), None)
        if lien is None:
            return {"erreur": "Bluetooth inactif : Réglages › Réseau › Bluetooth.", "appareils": 0,
                    "nkul": []}
        if isinstance(lien, LienSimule):
            appareils = LienSimule.appareils(lien.nom)
        else:
            lister = getattr(self, "_appareils_bluetooth", None) or appareils_systeme
            appareils = await asyncio.get_running_loop().run_in_executor(
                None, lister, recherche_s)
            for appareil in appareils:
                appareil["adresse"] = ecrire_bt(appareil["mac"], getattr(lien, "canal", 5))
        avant = {pid for pid, _a in self.maillage.voisins.items()}
        semaphore = asyncio.Semaphore(3)            # quelques connexions à la fois

        async def essayer(appareil):
            async with semaphore:
                with contextlib.suppress(Exception):
                    await lien.connecter(appareil["adresse"])
        await asyncio.gather(*(essayer(a) for a in appareils))
        await asyncio.sleep(0.5)                     # le temps des saluts en retour
        trouves = []
        for pid, adresse in self.maillage.voisins.items():
            if any(a["adresse"] == adresse for a in appareils):
                peer = self.registry.get(pid)
                trouves.append({"pair": peer.label if peer else pid[:12], "adresse": adresse,
                                "nouveau": pid not in avant})
        return {"appareils": len(appareils), "nkul": trouves}

    async def _veiller_bluetooth(self) -> None:
        """Toutes les deux minutes, les appareils appairés sont essayés (si demandé)."""
        while True:
            await asyncio.sleep(float(self.config.get("proximite.intervalle_decouverte_s", 120)))
            if self.config.get("proximite.bluetooth", False) and \
                    self.config.get("proximite.decouverte_auto", True):
                with contextlib.suppress(Exception):
                    await self.decouvrir_bluetooth()

    async def _veiller_passerelles(self) -> None:
        """Poste sans radio : réinscription auprès des passerelles LoRa du réseau (5 min)."""
        while True:
            await asyncio.sleep(float(self.config.get("lora.inscription_s", 300)))
            with contextlib.suppress(Exception):
                await self.maillage.inscrire_partout()

    async def _saluer_voisin(self, pair_id: str) -> None:
        with contextlib.suppress(Exception):
            await self.ping(pair_id)

    async def _sur_maille(self, emetteur: str, msg, origin: str, retour: str | None = None) -> None:
        maillage = getattr(self, "maillage", None)
        if maillage is not None:
            await maillage.recevoir(emetteur, msg.payload, origin, retour)


def est_adresse_cachee(adresse: str | None) -> bool:
    return est_cachee(adresse)


__all__ = ["ReseauMixin", "est_adresse_cachee", "lire_adresse"]
