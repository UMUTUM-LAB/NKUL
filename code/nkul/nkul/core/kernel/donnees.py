"""
nkul/core/kernel/donnees.py — Cycle de vie des données d'un correspondant.

Trois manières de faire disparaître un correspondant de la liste :

  • ARCHIVER — masqué, rien n'est effacé ; il réapparaît s'il écrit.
  • CORBEILLE — masqué et réduit au silence ; tout est conservé pendant N
    jours (5 par défaut), restaurable d'un clic, puis effacé définitivement.
  • EFFACER DÉFINITIVEMENT — tout ce qui le concerne disparaît, sans retour.

Ce qu'« effacer » veut dire ici. Un fichier ou une ligne de base supprimés
restent d'ordinaire lisibles sur le disque jusqu'à ce que la place soit
réutilisée ; des outils de récupération les retrouvent. NKUL procède en trois
couches :

  1. Effacement CRYPTOGRAPHIQUE. Depuis la 17.4, les messages et les clés de
     fichiers d'un correspondant sont chiffrés avec une clé qui lui est propre.
     Cette clé est détruite en premier : tout reste de ces données, où qu'il
     traîne (page libre, copie, ancien secteur), n'est plus que du bruit.
  2. Réécriture. La base efface ses lignes en les recouvrant de zéros
     (secure_delete), vide son journal (WAL) et se réécrit (VACUUM). Les
     fichiers reçus sont recouverts de données aléatoires avant suppression,
     et renommés pour que leur nom ne reste pas dans le répertoire.
  3. Empreinte d'effacement. Une empreinte à clé du correspondant est gardée :
     restaurer une sauvegarde plus ancienne ne le fait pas revenir.

Limite à connaître : sur un SSD, le contrôleur peut garder d'anciennes copies
de blocs hors de portée de tout logiciel. C'est précisément pourquoi la couche
1 existe : ce qui en subsiste est chiffré par une clé qui n'existe plus. Les
messages antérieurs à la 17.4 étaient chiffrés par la clé de la base ; leurs
lignes sont recouvertes, mais ne bénéficient pas de cette première couche.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

JOURS_CORBEILLE = 5


def effacer_fichier(chemin: Path) -> bool:
    """
    Recouvre un fichier de données aléatoires, le tronque, le renomme, le supprime.

    Retourne False si le fichier n'existait pas ou n'a pu être effacé.
    """
    chemin = Path(chemin)
    if not chemin.is_file():
        return False
    try:
        taille = chemin.stat().st_size
        with open(chemin, "r+b") as flux:
            reste = taille
            while reste > 0:
                morceau = min(reste, 1 << 20)
                flux.write(os.urandom(morceau))
                reste -= morceau
            flux.flush()
            os.fsync(flux.fileno())
            flux.truncate(0)
            flux.flush()
            os.fsync(flux.fileno())
        anonyme = chemin.with_name("." + os.urandom(8).hex())
        os.replace(chemin, anonyme)
        anonyme.unlink()
        return True
    except OSError:
        try:
            chemin.unlink()
            return True
        except OSError:
            return False


class GestionDonnees:
    """Archive, corbeille, effacement définitif, nettoyage des orphelins."""

    def __init__(self, kernel) -> None:
        self.k = kernel

    @property
    def db(self):
        return self.k.db

    @property
    def jours_corbeille(self) -> int:
        return max(1, int(self.k.config.get("donnees.corbeille_jours", JOURS_CORBEILLE)))

    # ------------------------------------------------------------ inventaire

    def _fichiers_recus(self, peer_id: str) -> list[Path]:
        """Fichiers reçus de ce correspondant, rangés dans le dossier de NKUL."""
        dossier = Path(self.k.transfers.files_dir).resolve()
        chemins = []
        for ligne in self.db.query(
                "SELECT path FROM transfers WHERE peer_id = ? AND direction = 'in' "
                "AND path IS NOT NULL", (peer_id,)):
            chemin = Path(ligne["path"])
            try:
                # Jamais en dehors du dossier de NKUL : un fichier ENVOYÉ est
                # l'original de l'utilisateur, il ne nous appartient pas.
                chemin.resolve().relative_to(dossier)
            except ValueError:
                continue
            chemins.append(chemin)
        return chemins

    def inventaire(self, peer_id: str) -> dict:
        """Ce que l'effacement de ce correspondant emporterait."""
        def compte(sql: str) -> int:
            return self.db.query_one(sql, (peer_id,))["n"]
        fichiers = [c for c in self._fichiers_recus(peer_id) if c.is_file()]
        return {
            "messages": compte("SELECT COUNT(*) AS n FROM messages WHERE peer_id = ? AND group_id IS NULL"),
            "messages_de_groupe": compte("SELECT COUNT(*) AS n FROM messages WHERE peer_id = ? AND group_id IS NOT NULL"),
            "transferts": compte("SELECT COUNT(*) AS n FROM transfers WHERE peer_id = ?"),
            "fichiers": len(fichiers),
            "octets": sum(c.stat().st_size for c in fichiers),
            "appels": compte("SELECT COUNT(*) AS n FROM appels WHERE peer_id = ?"),
            "journal": compte("SELECT COUNT(*) AS n FROM security_log WHERE peer_id = ?"),
            "en_attente": compte("SELECT COUNT(*) AS n FROM offline_queue WHERE recipient = ?"),
            "session": compte("SELECT COUNT(*) AS n FROM ratchet_sessions WHERE peer_id = ?"),
        }

    # ---------------------------------------------------- archive et corbeille

    def _etat(self, peer_id: str, etat: str) -> None:
        peer = self.k.registry.get(peer_id)
        if peer is not None:
            peer.etat = etat
            self.k._persist_peer(peer)
        self.k.peers_repo.set_etat(peer_id, etat)

    def archiver(self, peer_id: str) -> None:
        """Masque le correspondant ; tout est conservé, il revient s'il écrit."""
        self._etat(peer_id, "archive")
        self.k.bus.emit("peer.etat", peer_id=peer_id, etat="archive")

    def desarchiver(self, peer_id: str) -> None:
        self._etat(peer_id, "")
        self.k.bus.emit("peer.etat", peer_id=peer_id, etat="")

    def mettre_a_la_corbeille(self, peer_id: str) -> None:
        """Masqué et muet ; effacé définitivement après le délai de la corbeille."""
        self._terminer_activite(peer_id)
        self._etat(peer_id, "corbeille")
        self.k.security.block(peer_id)
        self.k.bus.emit("peer.etat", peer_id=peer_id, etat="corbeille")

    def restaurer(self, peer_id: str) -> bool:
        ligne = self.k.peers_repo.find(peer_id)
        if ligne is None or ligne["etat"] != "corbeille":
            return False
        self._etat(peer_id, "")
        if not ligne["blocked"]:
            self.k.security.unblock(peer_id)
        self.k.bus.emit("peer.etat", peer_id=peer_id, etat="")
        return True

    def corbeille(self) -> list[dict]:
        """Correspondants à la corbeille, avec le temps qui leur reste."""
        delai = self.jours_corbeille * 86400
        maintenant = int(time.time())
        return [{"peer_id": l["peer_id"], "alias": l["alias"], "depuis": l["etat_depuis"],
                 "reste_s": max(0, l["etat_depuis"] + delai - maintenant)}
                for l in self.k.peers_repo.par_etat("corbeille")]

    def archives(self) -> list[dict]:
        return [{"peer_id": l["peer_id"], "alias": l["alias"], "depuis": l["etat_depuis"]}
                for l in self.k.peers_repo.par_etat("archive")]

    def purger_corbeille(self, tout: bool = False) -> int:
        """Efface ce dont le délai est écoulé (ou toute la corbeille)."""
        effaces = 0
        for entree in self.corbeille():
            if tout or entree["reste_s"] == 0:
                self.effacer_definitivement(entree["peer_id"], compacter=False)
                effaces += 1
        if effaces:
            self.db.compacter()
        return effaces

    # ------------------------------------------------- effacement définitif

    def _terminer_activite(self, peer_id: str) -> None:
        """Raccroche, abandonne les transferts en cours, ferme la session."""
        import asyncio

        for session in [s for s in self.k.calls.values() if s.peer_id == peer_id]:
            try:
                asyncio.get_running_loop()
                asyncio.ensure_future(self.k.end_call(session.call_id, "correspondant supprimé"))
            except RuntimeError:
                pass
        for transfert in list(self.k.transfers.all()):
            if transfert.peer_id == peer_id:
                self.k.transfers._transfers.pop(transfert.transfer_id, None)
        self.k.sessions.drop(peer_id)

    def effacer_definitivement(self, peer_id: str, compacter: bool = True) -> dict:
        """Efface tout ce qui concerne ce correspondant. Sans retour."""
        rapport = self.inventaire(peer_id)
        self._terminer_activite(peer_id)

        # 1. La clé d'abord : à partir d'ici, ses contenus sont illisibles,
        #    même si la suite était interrompue.
        rapport["cle_detruite"] = self.db.detruire_cle(peer_id)

        # 2. Les fichiers reçus, recouverts puis supprimés.
        rapport["fichiers_effaces"] = sum(effacer_fichier(c) for c in self._fichiers_recus(peer_id))

        # 3. Les lignes, recouvertes de zéros par secure_delete.
        for sql in (
                "DELETE FROM messages WHERE peer_id = ? AND group_id IS NULL",
                "DELETE FROM transfers WHERE peer_id = ?",
                "DELETE FROM appels WHERE peer_id = ?",
                "DELETE FROM ratchet_sessions WHERE peer_id = ?",
                "DELETE FROM offline_queue WHERE recipient = ?",
                "DELETE FROM security_log WHERE peer_id = ?",
                "DELETE FROM acces WHERE peer_id = ?",
                "DELETE FROM peers WHERE peer_id = ?"):
            self.db.execute(sql, (peer_id,))
        self.db.execute("INSERT OR REPLACE INTO effaces (empreinte, quand) VALUES (?, ?)",
                        (self.db.empreinte(peer_id), int(time.time())))

        # 4. La mémoire du nœud.
        if self.k.ratchets is not None:
            try:
                self.k.ratchets.oublier(peer_id)
            except Exception:
                pass
        self.k.registry.remove(peer_id)
        self.k.security.unblock(peer_id)
        reputation = getattr(self.k.security, "reputation", None)
        if reputation is not None:
            reputation.reset(peer_id)

        if compacter:
            self.db.compacter()
        self.k.log.log("info", "PEER_ERASED", messages=rapport["messages"],
                       fichiers=rapport["fichiers_effaces"])
        self.k.bus.emit("peer.efface", peer_id=peer_id, rapport=rapport)
        return rapport

    def appliquer_empreintes(self, empreintes: list[bytes]) -> int:
        """
        Après la restauration d'une sauvegarde : efface à nouveau ceux qui
        l'avaient été depuis — sans quoi la sauvegarde les ressusciterait.
        """
        voulues = set(empreintes)
        effaces = 0
        for ligne in self.k.peers_repo.all():
            if self.db.empreinte(ligne["peer_id"]) in voulues:
                self.effacer_definitivement(ligne["peer_id"], compacter=False)
                effaces += 1
        # Ses messages peuvent subsister sans fiche (version antérieure).
        for ligne in self.db.query("SELECT DISTINCT peer_id FROM messages WHERE group_id IS NULL"):
            if self.db.empreinte(ligne["peer_id"]) in voulues:
                self.effacer_definitivement(ligne["peer_id"], compacter=False)
                effaces += 1
        for empreinte in voulues:
            self.db.execute("INSERT OR IGNORE INTO effaces (empreinte, quand) VALUES (?, ?)",
                            (empreinte, int(time.time())))
        if effaces:
            self.db.compacter()
        return effaces

    def empreintes(self) -> list[bytes]:
        return [l["empreinte"] for l in self.db.query("SELECT empreinte FROM effaces")]

    # ------------------------------------------------------------- orphelins

    def nettoyer_orphelins(self, simulation: bool = False) -> dict:
        """
        Données dont le correspondant ou le groupe n'existe plus.

        Typiquement, l'historique des correspondants « retirés de la liste »
        avant la 17.4, qui conservait leurs messages. Les fiches en mémoire sont
        d'abord écrites en base : un correspondant tout juste rencontré n'est
        pas un orphelin.
        """
        self.k.persist_all()
        connus = "(SELECT peer_id FROM peers)"
        rapport = {
            "messages": self.db.query_one(
                f"SELECT COUNT(*) AS n FROM messages WHERE group_id IS NULL AND peer_id NOT IN {connus}")["n"],
            "messages_de_groupe": self.db.query_one(
                "SELECT COUNT(*) AS n FROM messages WHERE group_id IS NOT NULL "
                "AND group_id NOT IN (SELECT group_id FROM groups)")["n"],
            "transferts": self.db.query_one(
                f"SELECT COUNT(*) AS n FROM transfers WHERE peer_id NOT IN {connus}")["n"],
            "appels": self.db.query_one(
                f"SELECT COUNT(*) AS n FROM appels WHERE peer_id NOT IN {connus}")["n"],
            "sessions": self.db.query_one(
                f"SELECT COUNT(*) AS n FROM ratchet_sessions WHERE peer_id NOT IN {connus}")["n"],
            "cles": self.db.query_one(
                f"SELECT COUNT(*) AS n FROM cles_contenu WHERE peer_id NOT IN {connus}")["n"],
            "fichiers": 0,
        }
        if simulation or not any(rapport.values()):
            return rapport
        orphelins = {l["peer_id"] for l in self.db.query(
            f"SELECT peer_id FROM messages WHERE group_id IS NULL AND peer_id NOT IN {connus} "
            f"UNION SELECT peer_id FROM transfers WHERE peer_id NOT IN {connus} "
            f"UNION SELECT peer_id FROM appels WHERE peer_id NOT IN {connus} "
            f"UNION SELECT peer_id FROM ratchet_sessions WHERE peer_id NOT IN {connus} "
            f"UNION SELECT peer_id FROM cles_contenu WHERE peer_id NOT IN {connus}")}
        for peer_id in orphelins:
            if self.k.registry.get(peer_id) is not None:
                continue                                   # par prudence
            rapport["fichiers"] += self.effacer_definitivement(peer_id, compacter=False)["fichiers_effaces"]
        self.db.execute("DELETE FROM messages WHERE group_id IS NOT NULL "
                        "AND group_id NOT IN (SELECT group_id FROM groups)")
        self.db.compacter()
        self.k.bus.emit("donnees.nettoyees", rapport=rapport)
        return rapport

    # -------------------------------------------------------------- entretien

    def entretien(self) -> dict:
        """Tâche périodique : corbeille échue, orphelins (si activé)."""
        rapport = {"corbeille": self.purger_corbeille()}
        if self.k.config.get("donnees.nettoyage_auto", True):
            rapport["orphelins"] = self.nettoyer_orphelins()
        return rapport
