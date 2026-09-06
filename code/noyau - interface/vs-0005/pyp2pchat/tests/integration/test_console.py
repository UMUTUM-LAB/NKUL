"""
tests/integration/test_console.py — Vérification de l'interface console.

Contrôle que chaque commande est routée, que l'aide et un exemple existent
partout (BNF-12), que les codes de sortie sont conformes au dossier §39, et que
la lecture d'entrée ne bloque pas la boucle asyncio (V-05).

Exécution directe :  python tests/integration/test_console.py
"""

from __future__ import annotations

import asyncio
import io
import shutil
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pyp2pchat.core.kernel import ConfigManager, Kernel  # noqa: E402
from pyp2pchat.ui.console import ConsoleInterface  # noqa: E402
from pyp2pchat.ui.console.registry import (  # noqa: E402
    EXIT_BAD_ARGS, EXIT_NO_PEER, EXIT_OK, EXIT_REFUSED, EXIT_UNKNOWN,
)

PASS = "phrase-secrete-de-test"
_results: list[tuple[bool, str]] = []


def check(condition: bool, label: str) -> bool:
    _results.append((bool(condition), label))
    print(f"  {'✓' if condition else '✗'}  {label}")
    return bool(condition)


async def run_command(console: ConsoleInterface, line: str) -> tuple[int, str]:
    """Exécute une commande en capturant sa sortie."""
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = await console.dispatch(line)
    return code, buffer.getvalue()


async def scenario(workdir: Path) -> None:
    config = ConfigManager({
        "network": {"dht_port": 18480, "transport_port": 19480,
                    "transport_host": "127.0.0.1", "enable_dht": False,
                    "enable_lan_discovery": False, "enable_ipfs_discovery": False,
                    "keepalive_interval": 3600, "stun_servers": []},
        "ipfs": {"enabled": False},
        "security": {"pow_difficulty": 2},
        "ui": {"color": False},
    })
    kernel = Kernel(config, workdir / "node")
    report = await kernel.boot(PASS)
    console = ConsoleInterface(kernel, PASS)

    print("\n▸ Registre des commandes")
    total = len(console.registry)
    check(total >= 50, f"{total} commandes enregistrées")
    check(len(console.registry.by_category()) == 10, "les 10 catégories sont présentes")

    missing_help = [c.name for c in console.registry.all() if not c.summary or not c.usage]
    check(not missing_help, f"toutes les commandes ont une aide ({len(missing_help)} manquante(s))")

    print("\n▸ Résolution et tolérance aux fautes")
    check(console.registry.resolve("/m") is console.registry.resolve("/msg"),
          "les alias résolvent vers la même commande")
    check(console.registry.suggest("/mgs") == "/msg", "une faute de frappe est corrigée")
    check(console.registry.suggest("/peerz") in ("/peers", "/p"), "suggestion sur /peerz")
    check(len(console.registry.complete("/gr")) >= 2, "complétion par préfixe")

    print("\n▸ Exécution des commandes de lecture")
    lectures = ["/help", "/version", "/status", "/stats", "/id", "/fingerprint",
                "/sessions", "/peers", "/contacts", "/reputation", "/unread",
                "/queue", "/security", "/audit", "/pow", "/ratelimit",
                "/group list", "/db stats", "/ipfs status", "/tor status",
                "/dht info", "/log", "/config list", "/nat", "/onion"]
    failures = []
    for line in lectures:
        code, output = await run_command(console, line)
        if code != EXIT_OK:
            failures.append(f"{line} → {code}")
    check(not failures, f"{len(lectures)} commandes de lecture aboutissent"
                        + (f" — échecs : {failures}" if failures else ""))

    print("\n▸ Codes de sortie")
    code, output = await run_command(console, "/commande-inexistante")
    check(code == EXIT_UNKNOWN, "commande inconnue → code 1")
    check("Vouliez-vous dire" in output or "inconnue" in output, "message d'erreur explicite")

    code, _ = await run_command(console, "/msg")
    check(code == EXIT_BAD_ARGS, "arguments manquants → code 2")

    code, _ = await run_command(console, "/msg inconnu-total bonjour")
    check(code == EXIT_NO_PEER, "pair introuvable → code 3")

    code, output = await run_command(console, "/db purge 30")
    check(code == EXIT_REFUSED, "commande destructive sans --confirm → code 6")
    check("--confirm" in output, "la confirmation attendue est indiquée")

    code, output = await run_command(console, "/panic")
    check(code == EXIT_REFUSED, "/panic exige une confirmation explicite")
    check(kernel.running, "le nœud n'a pas été arrêté par la demande refusée")

    print("\n▸ Contacts et mode conversation")
    from pyp2pchat.core.crypto.identity import Identity
    contact = Identity.generate()
    code, _ = await run_command(console, f"/add bob {contact.peer_id}")
    check(code == EXIT_OK, "ajout d'un contact")
    check(kernel.registry.resolve("bob") is not None, "l'alias résout vers le pair")

    code, output = await run_command(console, "/fingerprint bob")
    check(code == EXIT_OK and "Empreinte" in output, "empreinte d'un contact affichée")

    code, _ = await run_command(console, "/trust bob")
    check(kernel.registry.resolve("bob").trusted, "approbation enregistrée")

    code, output = await run_command(console, f"/verify bob {contact.peer_id[:8]}")
    check("ne concordent pas" in output, "une empreinte erronée est rejetée")

    code, _ = await run_command(console, "/block bob")
    check(kernel.registry.resolve("bob").blocked, "blocage enregistré")
    code, _ = await run_command(console, "/unblock bob")
    check(not kernel.registry.resolve("bob").blocked, "blocage levé")

    code, _ = await run_command(console, "/open bob")
    check(console.active_peer == kernel.registry.resolve("bob").peer_id,
          "mode conversation ouvert")
    code, _ = await run_command(console, "/close")
    check(console.active_peer is None, "mode conversation fermé")

    print("\n▸ Groupes et configuration")
    code, output = await run_command(console, "/group create baobab TotemPartageOralement")
    check(code == EXIT_OK and "créé" in output, "création d'un groupe tribal")
    code, output = await run_command(console, "/group members baobab")
    check(code == EXIT_OK and "fondateur" in output, "composition du groupe affichée")
    code, _ = await run_command(console, "/group leave baobab")
    check(kernel.groups.get("baobab") is None, "groupe quitté et clé effacée")

    code, _ = await run_command(console, "/config set security.pow_difficulty 3")
    check(kernel.config.get("security.pow_difficulty") == 3, "paramètre modifié")
    code, _ = await run_command(console, "/pow 2")
    check(kernel.security.pow.difficulty == 2, "difficulté de preuve de travail ajustée")

    print("\n▸ Non-blocage de la boucle asyncio")
    # La saisie est simulée par un appel synchrone lent. Si elle bloquait la
    # boucle, le battement ci-dessous serait figé — c'est le défaut V-05.
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    import builtins
    original_input = builtins.input

    def slow_input(prompt=""):
        time.sleep(0.4)
        return "/status"

    builtins.input = slow_input
    beat = asyncio.create_task(heartbeat())
    start = time.monotonic()
    line = await console._read_line()
    saisie = time.monotonic() - start
    beat.cancel()
    builtins.input = original_input

    check(line == "/status", "la ligne saisie est bien restituée")
    check(saisie >= 0.35, f"la saisie a duré {saisie * 1000:.0f} ms")
    check(ticks >= 20, f"la boucle a continué pendant la saisie ({ticks} battements)")

    start = time.monotonic()
    for _ in range(30):
        await run_command(console, "/status")
    check(time.monotonic() - start < 2.0, "30 commandes traitées sans latence notable")

    print("\n▸ Robustesse de la saisie")
    for line in ["", "   ", "texte sans barre oblique", '/msg "guillemets non fermés',
                 "/" + "x" * 500, "/help /help", "/config"]:
        try:
            await run_command(console, line)
            ok = True
        except Exception:
            ok = False
        if not ok:
            break
    check(ok, "aucune saisie malformée ne fait tomber la console")
    check(kernel.running, "le nœud reste opérationnel")

    await kernel.shutdown()


# ------------------------------------------------------------------ pytest

try:
    import pytest

    @pytest.mark.asyncio
    async def test_scenario_console(tmp_path):
        """Expose le scénario ci-dessus à pytest (BNF-11 : couverture)."""
        _results.clear()
        await scenario(tmp_path)
        echecs = [libelle for ok, libelle in _results if not ok]
        assert not echecs, "vérifications en échec : " + " ; ".join(echecs)
except ImportError:  # pytest absent : le fichier reste exécutable directement
    pass


async def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="pyp2pchat-console-"))
    print("═" * 68)
    print("  PyP2PChat — test de l'interface console")
    print("═" * 68)
    try:
        await scenario(workdir)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    passed = sum(1 for ok, _ in _results if ok)
    total = len(_results)
    print("\n" + "═" * 68)
    print(f"  {passed} / {total} vérifications réussies")
    for ok, label in _results:
        if not ok:
            print(f"    ✗ {label}")
    print("═" * 68)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
