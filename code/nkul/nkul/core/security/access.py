"""
core/security/access.py — Contrôle d'accès au nœud.

La phrase secrète protégeait l'identité et la base au démarrage, mais une fois
le nœud lancé l'application restait ouverte : quiconque s'asseyait devant la
machine lisait les conversations. Ce module ajoute le verrouillage en cours de
session, la temporisation des tentatives et un second facteur optionnel.

Ce que cela protège : quelqu'un qui accède physiquement à une machine déverrouillée
mais ne connaît pas la phrase secrète.

Ce que cela ne protège pas, et il faut le dire : un adversaire disposant d'un
accès privilégié à la machine. Les clés de session sont en mémoire, le
verrouillage est une décision applicative, et Python n'offre aucune garantie
d'effacement mémoire. Contre cette menace, la seule réponse est le chiffrement
du disque et une machine de confiance.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..crypto.keystore import KeyStore, derive_key, new_salt

VERIFIER_CONTEXT = b"nkul-access-verifier-v1"
DEFAULT_AUTOLOCK = 900          # 15 minutes d'inactivité
MAX_ATTEMPTS_BEFORE_WIPE = 0    # 0 : effacement automatique désactivé par défaut


class AccessError(Exception):
    """Déverrouillage refusé."""


# ------------------------------------------------------------------ second facteur

def totp_secret() -> str:
    """Nouveau secret TOTP, au format base32 attendu par les applications."""
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def totp_code(secret: str, at: float | None = None, step: int = 30,
              digits: int = 6) -> str:
    """
    Code TOTP (RFC 6238), compatible avec toute application d'authentification.

    Implémenté ici plutôt qu'importé : la fonction tient en dix lignes, et une
    dépendance supplémentaire pour si peu ne se justifierait pas dans un projet
    dont l'un des objectifs est de rester auditable.
    """
    rembourrage = "=" * (-len(secret) % 8)
    cle = base64.b32decode(secret.upper() + rembourrage)
    compteur = int((at if at is not None else time.time()) // step)
    condensat = hmac.new(cle, struct.pack(">Q", compteur), hashlib.sha1).digest()
    decalage = condensat[-1] & 0x0F
    valeur = struct.unpack(">I", condensat[decalage:decalage + 4])[0] & 0x7FFFFFFF
    return str(valeur % (10 ** digits)).zfill(digits)


def totp_verify(secret: str, code: str, window: int = 1) -> bool:
    """
    Vérifie un code TOTP, avec tolérance sur les intervalles voisins.

    La fenêtre absorbe la dérive d'horloge entre le téléphone et le poste. La
    comparaison est faite en temps constant.
    """
    code = (code or "").strip()
    if not code.isdigit():
        return False
    maintenant = time.time()
    for decalage in range(-window, window + 1):
        if hmac.compare_digest(code, totp_code(secret, maintenant + decalage * 30)):
            return True
    return False


def totp_uri(secret: str, label: str = "NKUL") -> str:
    """URI de provisionnement, à convertir en code-barres pour le téléphone."""
    return (f"otpauth://totp/{label}?secret={secret}&issuer=NKUL"
            "&algorithm=SHA1&digits=6&period=30")


# --------------------------------------------------------------------- garde

@dataclass
class AccessState:
    """État persistant du contrôle d'accès."""

    salt: bytes
    verifier: bytes
    totp_secret: str | None = None
    autolock_s: int = DEFAULT_AUTOLOCK
    failures: int = 0
    locked_until: float = 0.0
    wipe_after: int = MAX_ATTEMPTS_BEFORE_WIPE

    def to_json(self) -> str:
        return json.dumps({
            "salt": base64.b64encode(self.salt).decode(),
            "verifier": base64.b64encode(self.verifier).decode(),
            "totp": self.totp_secret,
            "autolock": self.autolock_s,
            "failures": self.failures,
            "locked_until": self.locked_until,
            "wipe_after": self.wipe_after,
        }, indent=2)

    @classmethod
    def from_json(cls, texte: str) -> "AccessState":
        data = json.loads(texte)
        return cls(
            salt=base64.b64decode(data["salt"]),
            verifier=base64.b64decode(data["verifier"]),
            totp_secret=data.get("totp"),
            autolock_s=int(data.get("autolock", DEFAULT_AUTOLOCK)),
            failures=int(data.get("failures", 0)),
            locked_until=float(data.get("locked_until", 0.0)),
            wipe_after=int(data.get("wipe_after", MAX_ATTEMPTS_BEFORE_WIPE)),
        )


class AccessGuard:
    """
    Verrouillage du nœud en cours de session.

    Le contrôle porte sur la même phrase secrète que celle du démarrage, mais
    n'en conserve qu'un vérificateur dérivé : la phrase elle-même n'est jamais
    écrite, et le vérificateur ne permet pas de la retrouver autrement que par
    une recherche exhaustive au coût d'Argon2id.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.state: AccessState | None = None
        self.locked = False
        self.last_activity = time.time()
        self._on_wipe = None

    # ------------------------------------------------------------ installation

    @staticmethod
    def _verifier(passphrase: str, salt: bytes) -> bytes:
        """
        Vérificateur dérivé de la phrase secrète.

        Toute erreur de dérivation — phrase vide au premier rang — est convertie
        en AccessError. Elle remontait auparavant telle quelle jusqu'à
        l'interface, qui n'attrapait qu'AccessError : une simple validation sur
        un champ vide arrêtait l'application.
        """
        try:
            cle = derive_key(passphrase, salt)
        except Exception as exc:
            raise AccessError("Identifiants refusés.") from exc
        return hmac.new(cle, VERIFIER_CONTEXT, hashlib.sha256).digest()

    def configure(self, passphrase: str, *, autolock_s: int = DEFAULT_AUTOLOCK,
                  wipe_after: int = MAX_ATTEMPTS_BEFORE_WIPE) -> None:
        """Installe ou réinstalle le contrôle d'accès."""
        salt = new_salt()
        self.state = AccessState(salt=salt,
                                 verifier=self._verifier(passphrase, salt),
                                 autolock_s=autolock_s, wipe_after=wipe_after)
        self.save()

    def load(self) -> bool:
        """Charge l'état. Retourne False si le contrôle n'est pas encore installé."""
        if not self.path.exists():
            return False
        try:
            self.state = AccessState.from_json(
                self.path.read_text(encoding="utf-8"))
            return True
        except Exception:
            return False

    def save(self) -> None:
        if self.state is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.state.to_json(), encoding="utf-8")
        try:
            os.chmod(self.path, 0o600)
        except (OSError, NotImplementedError):  # pragma: no cover - Windows
            pass

    @property
    def configured(self) -> bool:
        return self.state is not None

    @property
    def has_totp(self) -> bool:
        return bool(self.state and self.state.totp_secret)

    # ------------------------------------------------------------ verrouillage

    def lock(self) -> None:
        self.locked = True

    def touch(self) -> None:
        """Signale une activité de l'utilisateur, repoussant le verrouillage."""
        self.last_activity = time.time()

    def should_autolock(self) -> bool:
        if self.locked or self.state is None or self.state.autolock_s <= 0:
            return False
        return (time.time() - self.last_activity) >= self.state.autolock_s

    def penalty(self) -> float:
        """
        Temps d'attente restant avant une nouvelle tentative.

        La temporisation croît exponentiellement : trois secondes après la
        troisième erreur, puis six, douze… Une recherche exhaustive devient
        impraticable sans qu'un utilisateur légitime, qui se trompe une ou deux
        fois, soit gêné.
        """
        if self.state is None:
            return 0.0
        return max(0.0, self.state.locked_until - time.time())

    def verifier(self, passphrase: str) -> bool:
        """
        Contrôle une phrase secrète sans changer l'état du verrou.

        Permet aux opérations sensibles — export d'identité, rotation — de
        redemander la phrase plutôt que de la conserver toute la session.
        """
        if not passphrase or not self.state.verifier:
            return False
        try:
            attendu = self._verifier(passphrase, self.state.salt)
        except AccessError:
            return False
        return hmac.compare_digest(attendu, self.state.verifier)

    def unlock(self, passphrase: str, code: str | None = None) -> None:
        """
        Déverrouille le nœud. Lève AccessError en cas de refus.

        Le second facteur est vérifié **après** la phrase secrète mais les deux
        échecs sont indistinguables du dehors : préciser lequel des deux est
        faux renseignerait un attaquant.
        """
        if self.state is None:
            raise AccessError("Contrôle d'accès non installé.")

        if not passphrase:
            # Champ laissé vide : ce n'est pas une tentative, aucune pénalité.
            raise AccessError("Saisissez votre phrase secrète.")

        attente = self.penalty()
        if attente > 0:
            raise AccessError(
                f"Trop de tentatives : réessayez dans {attente:.0f} seconde(s).")

        attendu = self._verifier(passphrase, self.state.salt)
        phrase_ok = hmac.compare_digest(attendu, self.state.verifier)
        facteur_ok = (not self.state.totp_secret
                      or totp_verify(self.state.totp_secret, code or ""))

        if not (phrase_ok and facteur_ok):
            self.state.failures += 1
            if self.state.failures >= 3:
                delai = min(300, 3 * (2 ** (self.state.failures - 3)))
                self.state.locked_until = time.time() + delai
            if (self.state.wipe_after > 0
                    and self.state.failures >= self.state.wipe_after):
                self.save()
                if self._on_wipe:
                    self._on_wipe()
                raise AccessError(
                    "Nombre de tentatives dépassé : effacement de sécurité déclenché.")
            self.save()
            raise AccessError("Identifiants refusés.")

        self.state.failures = 0
        self.state.locked_until = 0.0
        self.locked = False
        self.touch()
        self.save()

    # ------------------------------------------------------------ second facteur

    def enable_totp(self) -> str:
        """Active le second facteur et retourne le secret à provisionner."""
        if self.state is None:
            raise AccessError("Contrôle d'accès non installé.")
        self.state.totp_secret = totp_secret()
        self.save()
        return self.state.totp_secret

    def disable_totp(self) -> bool:
        if self.state is None or not self.state.totp_secret:
            return False
        self.state.totp_secret = None
        self.save()
        return True

    def set_autolock(self, seconds: int) -> None:
        if self.state is None:
            raise AccessError("Contrôle d'accès non installé.")
        self.state.autolock_s = max(0, seconds)
        self.save()

    def set_wipe_after(self, attempts: int) -> None:
        """Active l'effacement de sécurité après N échecs. Zéro le désactive."""
        if self.state is None:
            raise AccessError("Contrôle d'accès non installé.")
        self.state.wipe_after = max(0, attempts)
        self.save()

    def on_wipe(self, callback) -> None:
        self._on_wipe = callback

    def snapshot(self) -> dict:
        if self.state is None:
            return {"installé": False}
        reste = (self.state.autolock_s - (time.time() - self.last_activity)
                 if self.state.autolock_s else None)
        return {
            "installé": True,
            "verrouillé": self.locked,
            "second_facteur": bool(self.state.totp_secret),
            "verrouillage_auto_s": self.state.autolock_s,
            "inactivité_restante_s": max(0, int(reste)) if reste is not None else None,
            "échecs": self.state.failures,
            "attente_s": int(self.penalty()),
            "effacement_après": self.state.wipe_after or None,
        }
