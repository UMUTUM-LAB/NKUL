"""Intercepte toute boucle Qt imbriquée lancée pendant qu'une tâche asyncio s'exécute."""
import asyncio, traceback
from PyQt5.QtCore import QCoreApplication, QEventLoop
from PyQt5.QtWidgets import QDialog, QMessageBox, QInputDialog, QFileDialog
FAUTES = []
def _dans_une_tache():
    try:
        return asyncio.current_task() is not None
    except RuntimeError:
        return False
def surveiller(classe, nom, statique=False):
    orig = getattr(classe, nom)
    def garde(*a, **k):
        if _dans_une_tache():
            pile = [l.strip() for l in traceback.format_stack()[:-1] if '/nkul/' in l]
            FAUTES.append((f"{classe.__name__}.{nom}", pile[-3:]))
        return orig(*a, **k)
    setattr(classe, nom, staticmethod(garde) if statique else garde)
for c, n, st in ((QDialog, "exec_", False), (QDialog, "exec", False), (QEventLoop, "exec_", False),
                 (QCoreApplication, "processEvents", True),
                 (QMessageBox, "question", True), (QMessageBox, "information", True),
                 (QMessageBox, "warning", True), (QMessageBox, "critical", True),
                 (QInputDialog, "getText", True), (QInputDialog, "getItem", True),
                 (QFileDialog, "getOpenFileName", True), (QFileDialog, "getSaveFileName", True)):
    surveiller(c, n, st)
