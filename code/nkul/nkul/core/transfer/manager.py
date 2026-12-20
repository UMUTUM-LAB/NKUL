"""
core/transfer/manager.py — Suivi des transferts en cours.

Corrige un défaut majeur de la version initiale : les clés de déchiffrement des
fichiers reçus n'étaient conservées que dans un dictionnaire en mémoire. Après
un redémarrage, un fichier reçu la veille devenait irrécupérable — l'utilisateur
voyait la référence dans son historique sans pouvoir en faire quoi que ce soit.

L'état d'un transfert est désormais persisté dans la base chiffrée : manifeste,
clé, fragments déjà reçus. Un transfert interrompu peut reprendre, et un fichier
reste récupérable indéfiniment.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .manifest import FileManifest, TransferError, decrypt_chunk, safe_name, verify

# États d'un transfert
OFFERT = "offert"          # manifeste reçu, en attente de décision
ACCEPTE = "accepté"        # fragments en cours d'échange
COMPLET = "complet"        # reconstitué et vérifié
REFUSE = "refusé"
ECHOUE = "échoué"

# Au-delà, une acceptation explicite est requise même d'un pair approuvé.
AUTO_ACCEPT_LIMIT = 4 * 1024 * 1024


@dataclass
class Transfer:
    """Transfert en cours, entrant ou sortant."""

    manifest: FileManifest
    peer_id: str
    direction: str                    # "in" ou "out"
    state: str = OFFERT
    received: set[int] = field(default_factory=set)
    path: Path | None = None
    started_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    lu_a: int = 0                     # fichier reçu ouvert : vocal écouté, photo vue… (17.11, 20/12)

    @property
    def transfer_id(self) -> str:
        return self.manifest.transfer_id

    @property
    def progress(self) -> float:
        if self.manifest.chunk_count == 0:
            return 0.0
        return len(self.received) / self.manifest.chunk_count

    @property
    def bytes_done(self) -> int:
        return min(self.manifest.size,
                   len(self.received) * self.manifest.chunk_size)

    def rate(self) -> float:
        """Débit moyen observé, en octets par seconde."""
        ecoule = max(0.001, self.last_activity - self.started_at)
        return self.bytes_done / ecoule

    def eta(self) -> float | None:
        """Durée restante estimée, en secondes."""
        debit = self.rate()
        if debit <= 0 or self.state != ACCEPTE:
            return None
        return max(0.0, (self.manifest.size - self.bytes_done) / debit)

    def missing(self) -> list[int]:
        return [i for i in range(self.manifest.chunk_count) if i not in self.received]

    def summary(self) -> str:
        from .media import human_size
        sens = "↓" if self.direction == "in" else "↑"
        return (f"{sens} {self.manifest.name} — {human_size(self.manifest.size)} — "
                f"{self.state} {self.progress * 100:.0f} %")


class TransferManager:
    """
    Tient les transferts en cours et les persiste.

    Le dépôt est optionnel : sans base, le gestionnaire fonctionne en mémoire,
    ce qui permet de l'employer dans les tests sans monter un nœud complet.
    """

    def __init__(self, repo=None, files_dir: Path | None = None) -> None:
        self.repo = repo
        self.files_dir = Path(files_dir) if files_dir else Path("files")
        self._transfers: dict[str, Transfer] = {}

    # ------------------------------------------------------------- ouverture

    def offer(self, manifest: FileManifest, peer_id: str, direction: str) -> Transfer:
        """Enregistre un transfert proposé, dans un sens ou dans l'autre."""
        transfer = Transfer(manifest=manifest, peer_id=peer_id, direction=direction)
        if direction == "out":
            transfer.state = ACCEPTE
        self._transfers[transfer.transfer_id] = transfer
        self._persist(transfer)
        return transfer

    def should_auto_accept(self, transfer: Transfer, peer) -> bool:
        """
        Décide si un transfert entrant peut être accepté sans intervention.

        Un fichier modeste envoyé par un correspondant dont l'empreinte a été
        vérifiée n'a pas à interrompre l'utilisateur. Tout le reste — pair non
        approuvé, fichier volumineux, contenu exécutable — exige une décision
        explicite. Un exécutable venu d'un correspondant non vérifié est
        exactement ce qu'il ne faut pas accepter machinalement.
        """
        if transfer.manifest.dangerous:
            return False
        if transfer.manifest.size > AUTO_ACCEPT_LIMIT:
            return False
        return bool(peer is not None and peer.trusted)

    def accept(self, transfer_id: str) -> Transfer:
        transfer = self.get(transfer_id)
        if transfer is None:
            raise TransferError(f"Transfert inconnu : {transfer_id}")
        if transfer.state not in (OFFERT, ECHOUE):
            raise TransferError(f"Transfert déjà {transfer.state}.")
        transfer.state = ACCEPTE
        self.files_dir.mkdir(parents=True, exist_ok=True)
        transfer.path = self._reserve(transfer.manifest.name)
        # Fichier pré-alloué : les fragments arrivent dans le désordre et sont
        # écrits à leur position définitive, sans réassemblage en mémoire.
        with open(transfer.path, "wb") as handle:
            handle.truncate(transfer.manifest.size)
        self._persist(transfer)
        return transfer

    def reject(self, transfer_id: str) -> Transfer:
        transfer = self.get(transfer_id)
        if transfer is None:
            raise TransferError(f"Transfert inconnu : {transfer_id}")
        transfer.state = REFUSE
        self._persist(transfer)
        return transfer

    def _reserve(self, nom: str) -> Path:
        """Nom de destination libre, sans jamais écraser un fichier existant."""
        base = safe_name(nom)
        cible = self.files_dir / base
        if not cible.exists():
            return cible
        tronc, _, extension = base.rpartition(".")
        tronc = tronc or base
        extension = f".{extension}" if tronc != base else ""
        index = 1
        while True:
            candidat = self.files_dir / f"{tronc} ({index}){extension}"
            if not candidat.exists():
                return candidat
            index += 1

    # -------------------------------------------------------------- réception

    def write_chunk(self, transfer_id: str, index: int, blob: bytes) -> Transfer:
        """
        Déchiffre un fragment et l'écrit à sa position.

        Retourne le transfert mis à jour ; l'appelant consulte son état pour
        savoir si la réception est achevée.
        """
        transfer = self.get(transfer_id)
        if transfer is None:
            raise TransferError("Fragment reçu pour un transfert inconnu.")
        if transfer.state != ACCEPTE:
            raise TransferError(f"Transfert {transfer.state} : fragment ignoré.")
        if not (0 <= index < transfer.manifest.chunk_count):
            raise TransferError(f"Indice de fragment hors limites : {index}")
        if index in transfer.received:
            return transfer              # doublon : sans effet, sans erreur

        clair = decrypt_chunk(blob, transfer.manifest.key, index)
        attendu = min(transfer.manifest.chunk_size,
                      transfer.manifest.size - index * transfer.manifest.chunk_size)
        if len(clair) != attendu:
            raise TransferError(f"Fragment {index} de taille inattendue.")

        with open(transfer.path, "r+b") as handle:
            handle.seek(index * transfer.manifest.chunk_size)
            handle.write(clair)

        transfer.received.add(index)
        transfer.last_activity = time.time()

        if len(transfer.received) == transfer.manifest.chunk_count:
            if verify(transfer.path, transfer.manifest.sha256):
                transfer.state = COMPLET
            else:
                # Intégrité rompue : le fichier est écarté plutôt que livré.
                transfer.state = ECHOUE
                transfer.path.unlink(missing_ok=True)
        self._persist(transfer)
        return transfer

    # ---------------------------------------------------------------- lecture

    def get(self, transfer_id: str) -> Transfer | None:
        if transfer_id in self._transfers:
            return self._transfers[transfer_id]
        for identifiant, transfer in self._transfers.items():
            if identifiant.startswith(transfer_id):
                return transfer
        return None

    def all(self) -> list[Transfer]:
        return sorted(self._transfers.values(), key=lambda t: t.started_at, reverse=True)

    def supprimer(self, transfer_id: str) -> bool:
        """
        Retire un fichier de CE téléphone (le correspondant garde le sien) :
        l'entrée du transfert, et la copie reçue si elle est dans le dossier des
        fichiers de NKUL. Un fichier envoyé reste où l'utilisateur l'avait pris.
        """
        transfer = self._transfers.pop(transfer_id, None)
        if transfer is None:
            return False
        if self.repo is not None:
            try:
                self.repo.delete(transfer_id)
            except Exception:  # noqa: BLE001
                pass
        if transfer.direction == "in" and transfer.path is not None:
            try:
                racine = self.files_dir.resolve()
                for chemin in (Path(transfer.path), Path(str(transfer.path) + ".part")):
                    vrai = chemin.resolve()
                    if vrai.is_relative_to(racine) and vrai.is_file():
                        vrai.unlink()
            except OSError:
                pass
        return True

    def active(self) -> list[Transfer]:
        return [t for t in self.all() if t.state in (OFFERT, ACCEPTE)]

    def pending_offers(self) -> list[Transfer]:
        return [t for t in self.all() if t.state == OFFERT and t.direction == "in"]

    def purge_stale(self, age_s: int = 86_400) -> int:
        """Abandonne les transferts sans activité depuis longtemps."""
        limite = time.time() - age_s
        perimes = [t.transfer_id for t in self._transfers.values()
                   if t.state in (OFFERT, ACCEPTE) and t.last_activity < limite]
        for identifiant in perimes:
            self._transfers[identifiant].state = ECHOUE
            self._persist(self._transfers[identifiant])
        return len(perimes)

    # ------------------------------------------------------------ persistance

    def _persist(self, transfer: Transfer) -> None:
        if self.repo is not None:
            try:
                self.repo.save(transfer)
            except Exception:
                pass   # la persistance ne doit jamais faire échouer un transfert

    def restore(self) -> int:
        """Recharge les transferts depuis la base au démarrage du nœud."""
        if self.repo is None:
            return 0
        for transfer in self.repo.all():
            self._transfers[transfer.transfer_id] = transfer
        return len(self._transfers)
