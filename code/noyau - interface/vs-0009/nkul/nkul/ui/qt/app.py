"""
ui/qt/app.py — Démarrage de l'interface graphique.

Qt et asyncio ont chacun leur boucle d'événements. qasync les fusionne : Qt
délègue son traitement à la boucle asyncio, si bien que le noyau réseau et
l'interface partagent un unique fil d'exécution. Sans cela, il faudrait une file
inter-fils entre le nœud et les widgets, et chaque rappel deviendrait un risque
de course.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

try:
    import qasync
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication, QMessageBox
    HAS_QT = True
except ImportError:  # pragma: no cover - l'interface graphique reste optionnelle
    HAS_QT = False


MISSING = (
    "L'interface graphique exige PyQt5 et qasync :\n\n"
    "    pip install PyQt5 qasync\n\n"
    "L'interface console reste disponible sans ces dépendances."
)


def _apply_theme(app) -> None:
    from .logo import logo_icon
    from .theme import STYLESHEET, UI_STACK

    app.setWindowIcon(logo_icon())
    font = QFont()
    font.setFamilies(UI_STACK)
    font.setPointSize(10)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)
    app.setApplicationName("NKUL")
    app.setApplicationDisplayName("NKUL")


async def _boot(kernel, passphrase: str, dialog) -> dict | None:
    """Démarre le noyau, en rendant la main au dialogue si la phrase est refusée."""
    from ...core.kernel.kernel import KernelError
    try:
        return await kernel.boot(passphrase)
    except KernelError as error:
        dialog.show_error(str(error))
        return None


def run_gui(config, data_dir: Path) -> int:
    """
    Lance l'interface graphique. Retourne un code de sortie de processus.

    La phrase secrète est demandée avant tout démarrage : sans elle, ni
    l'identité ni la base ne peuvent être déchiffrées.
    """
    if not HAS_QT:
        print(MISSING)
        return 7

    from ...core.kernel.kernel import Kernel
    from .dialogs import PassphraseDialog
    from .main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    _apply_theme(app)

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    keyfile = data_dir / config.get("node.identity_file", "identity.key")

    from .logo import logo_icon
    dialog = PassphraseDialog(not keyfile.exists(), str(data_dir))
    dialog.setWindowIcon(logo_icon())
    kernel = Kernel(config, data_dir)
    report: dict | None = None

    with loop:
        while report is None:
            if dialog.exec_() != PassphraseDialog.Accepted:
                return 0
            report = loop.run_until_complete(_boot(kernel, dialog.passphrase, dialog))

        window = MainWindow(kernel, dialog.passphrase, report)
        window.show()

        stopping = asyncio.Event()
        app.aboutToQuit.connect(stopping.set)

        async def _serve() -> None:
            await stopping.wait()
            await kernel.shutdown()

        try:
            loop.run_until_complete(_serve())
        except (KeyboardInterrupt, RuntimeError):
            pass
    return 0
