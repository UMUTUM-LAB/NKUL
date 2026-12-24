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
    from PyQt5.QtCore import Qt, QTimer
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


def _apply_theme(app, config=None, data_dir=None) -> None:
    from . import theme
    from .logo import logo_icon

    app.setWindowIcon(logo_icon())
    font = QFont()
    font.setFamilies(theme.UI_STACK)
    font.setPointSize(10)
    app.setFont(font)
    choix = config.get("ui.theme", theme.THEME_PAR_DEFAUT) if config is not None else "clair"
    theme.appliquer_theme(choix, app)
    if config is not None:
        theme.appliquer_echelle(float(config.get("ui.echelle_texte", 1.0) or 1.0), app)
        from . import langue, widgets
        widgets.ANIMATIONS[0] = bool(config.get("ui.animations", True))
        if data_dir is not None:
            langue.charger_catalogues(Path(__file__).resolve().parent / "langues",
                                      Path(data_dir) / "langues")
        if config.get("ui.langue", "fr") != "fr":
            langue.definir_langue(config.get("ui.langue"), app)
    app.setApplicationName("NKUL")
    app.setApplicationDisplayName("NKUL")


async def _boot(kernel, passphrase: str, dialog, splash=None) -> dict | None:
    """
    Démarre le noyau, en rendant la main au dialogue si la phrase est refusée.

    L'écran de démarrage est alimenté au fil des étapes : sans lui, plusieurs
    secondes s'écoulaient sans le moindre signe, et l'utilisateur pouvait croire
    l'application bloquée.
    """
    from ...core.kernel.kernel import KernelError

    def avancer(texte: str, part: int) -> None:
        if splash is not None:
            splash.etape(texte, part)

    try:
        return await kernel.boot(passphrase, progression=avancer)
    except KernelError as error:
        if splash is not None:
            splash.hide()
        dialog.show_error(str(error))
        return None


def _nom_instance(data_dir: Path) -> str:
    """Nom du canal local propre à un dossier de données."""
    import hashlib
    empreinte = hashlib.sha256(str(Path(data_dir).resolve()).encode("utf-8"))
    return "nkul-" + empreinte.hexdigest()[:16]


def reveiller_instance_existante(data_dir: Path) -> bool:
    """
    Si NKUL tourne déjà sur ce dossier de données, lui demande de se montrer.

    Retourne True si une instance a répondu : la nouvelle doit alors se retirer.
    Relancer NKUL quand sa fenêtre a disparu (réduite, masquée, écran de
    verrouillage perdu) démarrait auparavant une SECONDE instance sur les mêmes
    données — base, clés et port réseau en conflit — au lieu de ramener la
    première.
    """
    from PyQt5.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(_nom_instance(data_dir))
    if not socket.waitForConnected(400):
        return False
    socket.write(b"reveler\n")
    socket.flush()
    socket.waitForBytesWritten(400)
    socket.disconnectFromServer()
    return True


def attendre_fermeture_instance(data_dir: Path, delai_s: float = 20.0) -> bool:
    """Après une restauration : attend que l'ancienne instance ait fini de se fermer."""
    import time as _time
    from PyQt5.QtNetwork import QLocalSocket
    fin = _time.monotonic() + delai_s
    while _time.monotonic() < fin:
        socket = QLocalSocket()
        socket.connectToServer(_nom_instance(data_dir))
        if not socket.waitForConnected(200):
            return True
        socket.abort()
        _time.sleep(0.4)
    return False


def ecouter_reveils(data_dir: Path, reveler) -> object:
    """
    Ouvre le canal local par lequel une instance relancée nous réveille.

    `reveler` est appelé dans le fil principal de Qt, à chaque demande.
    """
    from PyQt5.QtNetwork import QLocalServer

    serveur = QLocalServer()
    nom = _nom_instance(data_dir)
    if not serveur.listen(nom):
        # Canal laissé par une instance qui s'est mal terminée : on le libère.
        QLocalServer.removeServer(nom)
        serveur.listen(nom)

    def _connexion() -> None:
        while serveur.hasPendingConnections():
            client = serveur.nextPendingConnection()
            client.readyRead.connect(lambda c=client: (c.readAll(), reveler()))
            client.disconnected.connect(client.deleteLater)

    serveur.newConnection.connect(_connexion)
    return serveur


def _annoncer_restauration(fenetre, bilan: dict, data_dir) -> None:
    from PyQt5.QtWidgets import QMessageBox
    if bilan.get("erreur"):
        QMessageBox.warning(fenetre, "Restauration non appliquée", bilan["erreur"])
        return
    (Path(data_dir) / "restauration-appliquee.json").unlink(missing_ok=True)
    QMessageBox.information(
        fenetre, "Restauration appliquée",
        "La sauvegarde a remplacé les données de ce nœud.\n\nL'état précédent est "
        f"conservé ici :\n{bilan.get('ancien_dossier') or '(aucun)'}")


def _annoncer_interruption(fenetre, infos: dict) -> None:
    """La session précédente s'est arrêtée brutalement : on le dit, avec le journal."""
    from PyQt5.QtWidgets import QMessageBox
    boite = QMessageBox(fenetre)
    boite.setIcon(QMessageBox.Warning)
    boite.setWindowTitle("NKUL s'est fermé brutalement")
    boite.setText("La dernière session de NKUL (ouverte le "
                  f"{infos.get('depuis', '?').split(' pid')[0]}) ne s'est pas terminée normalement.")
    boite.setInformativeText(
        "Vos données ne sont pas touchées. Pour aider à corriger la cause, transmettez "
        "les deux fichiers suivants :\n"
        f"• {infos.get('plantages')}\n• {infos.get('erreurs')}")
    if infos.get("derniere_pile"):
        boite.setDetailedText(infos["derniere_pile"])
    ouvrir = boite.addButton("Ouvrir le dossier", QMessageBox.ActionRole)
    boite.addButton(QMessageBox.Close)
    boite.exec_()
    if boite.clickedButton() is ouvrir:
        from PyQt5.QtCore import QUrl
        from PyQt5.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(infos["plantages"]).parent)))


def _boucle_selecteur():
    """
    La classe de boucle Qt par sélecteur. qasync 0.29 ne la définit plus sous
    Windows (seul le proactor IOCP y reste) : l'exécutable publié s'arrêtait
    alors au démarrage, sans rien afficher (24/12). On la recompose à partir
    des mêmes briques, qui, elles, n'ont rien de propre à Unix.
    """
    classe = getattr(qasync, "QSelectorEventLoop", None)
    if classe is not None:
        return classe
    from qasync._unix import _SelectorEventLoop
    return type("QSelectorEventLoop", (qasync._QEventLoop, _SelectorEventLoop), {})


def run_gui(config, data_dir: Path, attendre_fermeture: bool = False) -> int:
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

    # Filets de sécurité AVANT tout (17.8) : une exception de l'interface ne
    # ferme plus l'application, un plantage natif laisse sa pile dans
    # nkul-plantages.log, et une session interrompue est signalée au prochain
    # démarrage.
    from ...core import erreurs as _erreurs
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    # Restauration préparée lors de la session précédente : appliquée ICI,
    # avant que base et journaux ne soient ouverts (17.11).
    restauration = None
    from ...core.storage import sauvegarde as _sauvegarde
    if _sauvegarde.restauration_en_attente(Path(data_dir).resolve()):
        if attendre_fermeture:
            _app_tmp = QApplication.instance() or QApplication(sys.argv)  # noqa: F841
            attendre_fermeture_instance(Path(data_dir).resolve())
        restauration = _sauvegarde.appliquer_restauration_en_attente(Path(data_dir).resolve())
    session_interrompue = _erreurs.poser_filets(Path(data_dir).resolve())

    app = QApplication.instance() or QApplication(sys.argv)
    # Le ramasse-miettes cyclique ne tourne plus que dans le fil de l'interface :
    # un objet Qt libéré depuis le fil du micro ou du décodage faisait planter
    # l'application (violation d'accès, instruction illégale) — 17.11.
    from .ramasse_miettes import installer as _ramasse_miettes
    _ramasse_miettes(app)
    try:
        from PyQt5.QtCore import qInstallMessageHandler
        qInstallMessageHandler(_erreurs.message_qt)
    except Exception:
        pass
    _apply_theme(app, config, data_dir)

    # La version s'affiche dans le terminal : une trace d'erreur recopiée
    # indique ainsi d'elle-même de quelle version elle provient.
    import nkul as _nkul
    print(f"  NKUL {_nkul.__version__} — interface graphique — {data_dir}")

    # Instance unique par dossier de données : relancer NKUL ramène celle qui
    # tourne déjà, au lieu d'en démarrer une seconde sur les mêmes données.
    if reveiller_instance_existante(data_dir):
        # Dit à l'écran — et pas seulement dans un terminal que l'on n'a pas
        # forcément — pourquoi aucune nouvelle fenêtre ne s'ouvre, et comment
        # créer un second nœud si c'était l'intention.
        message = (
            "NKUL est déjà ouvert avec ce dossier de données :\n"
            f"{Path(data_dir).resolve()}\n\n"
            "Sa fenêtre a été ramenée au premier plan.\n\n"
            "Pour faire tourner un SECOND nœud sur cette machine, donnez-lui son "
            "propre dossier de données, par exemple :\n"
            "    python gui.py --data alice")
        print("  " + message.replace("\n", "\n  "))
        from PyQt5.QtWidgets import QMessageBox
        QMessageBox.information(None, "NKUL est déjà ouvert", message)
        return 0
    _fenetre = {"w": None}
    _serveur_reveil = ecouter_reveils(
        data_dir, lambda: _fenetre["w"]._reveler() if _fenetre["w"] else None)

    # Choix explicite de la boucle par sélecteur, sur toutes les plateformes.
    #
    # Sous Windows, `qasync.QEventLoop` n'est PAS une boucle neutre : qasync la
    # définit, en dur, comme `QIOCPEventLoop` — le proactor IOCP. Fixer une
    # politique asyncio n'y change rien, qasync ne la consulte pas. Or le
    # proactor exécute chaque attente d'`accept` réseau comme une tâche ; ouverte
    # pendant le `run_until_complete(boot)`, cette tâche entre en collision avec
    # celle du démarrage : « Cannot enter into task … IocpProactor.accept …
    # while another task is being executed ».
    #
    # `QSelectorEventLoop` traite les sockets par rappels, sans tâche
    # intermédiaire : la collision devient impossible. C'est aussi, sur les
    # autres systèmes, la boucle que qasync emploie déjà par défaut.
    loop = _boucle_selecteur()(app)
    asyncio.set_event_loop(loop)

    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    keyfile = data_dir / config.get("node.identity_file", "identity.key")

    from .logo import logo_icon
    dialog = PassphraseDialog(not keyfile.exists(), str(data_dir))
    dialog.setWindowIcon(logo_icon())
    kernel = Kernel(config, data_dir)
    report: dict | None = None

    from .splash import SplashScreen

    with loop:
        while report is None:
            if dialog.exec_() != PassphraseDialog.Accepted:
                return 0
            splash = SplashScreen()
            splash.show()
            splash.etape("Démarrage…", 5)
            report = loop.run_until_complete(
                _boot(kernel, dialog.passphrase, dialog, splash))
            if report is None:
                splash.close()

        splash.etape("Ouverture de l'interface", 100)
        window = MainWindow(kernel, dialog.passphrase, report)
        _fenetre["w"] = window
        # Le dialogue de saisie ne conserve plus la phrase une fois le nœud
        # démarré : on vide les champs qui la contiennent.
        dialog.effacer_phrase()
        window.show()
        splash.finish(window)
        if session_interrompue and not restauration:
            QTimer.singleShot(800, lambda: _annoncer_interruption(window, session_interrompue))
        if restauration:
            QTimer.singleShot(600, lambda: _annoncer_restauration(window, restauration, data_dir))

        stopping = asyncio.Event()
        app.aboutToQuit.connect(stopping.set)

        async def _serve() -> None:
            # Les tâches de fond (découverte, brassage, sondage) démarrent ici,
            # sous la boucle qasync à son régime normal — jamais pendant le
            # run_until_complete de boot, sous peine de ré-entrance fatale sous
            # Windows.
            try:
                await kernel.start_background()
            except Exception as erreur:  # noqa: BLE001 - démarrage best-effort
                kernel.log.log("warn", "BACKGROUND_START_FAIL", None,
                               detail=str(erreur))
            await stopping.wait()
            await kernel.shutdown()

        try:
            loop.run_until_complete(_serve())
        except (KeyboardInterrupt, RuntimeError):
            pass
        _sortie_sans_destructeurs(0)
    return 0


def _sortie_sans_destructeurs(code: int) -> None:
    """
    Fin du programme sans la destruction des objets Qt par Python (17.12).

    Journal de l'auteur, 30/10 : « access violation » APRÈS la fermeture — la
    seule pile Python est la ligne de gui.py qui reçoit le retour de run_gui.
    Le nœud était arrêté, la base fermée ; c'est la destruction des fenêtres et
    de QApplication, dans un ordre que Python ne garantit pas, pendant que des
    fils natifs (son, caméra) s'éteignent, qui faisait tomber le processus — et
    la session suivante s'ouvrait sur « NKUL s'est fermé brutalement ».
    Tout ce qui compte est déjà écrit : on consigne la fin normale, on vide les
    tampons, et l'on quitte sans laisser Python démolir Qt objet par objet.
    """
    import os
    if os.environ.get("NKUL_SORTIE_CLASSIQUE"):        # tests, débogage
        return
    from ...core import erreurs as _erreurs
    _erreurs.fin_de_session()
    import logging
    logging.shutdown()
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.flush()
        except Exception:
            pass
    os._exit(code)
