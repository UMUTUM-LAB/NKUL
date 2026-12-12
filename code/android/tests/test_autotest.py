"""L'épreuve embarquée dans l'APK, jouée sur PC : deux nœuds réels par la passerelle."""
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
sys.path[:0] = [str(ICI.parent / "app" / "src" / "main" / "python"), str(ICI.parents[1] / "nkul")]


def test_autotest_complet(tmp_path):
    from nkul_android import autotest
    releve = autotest.lancer(str(tmp_path / "epreuve"), 19350)
    lignes = releve.splitlines()
    assert "AUTOTEST bilan = ok" in lignes, releve
    assert lignes[-1] == "AUTOTEST fin = terminé"
