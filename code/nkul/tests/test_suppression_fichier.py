"""Supprimer un fichier de ce téléphone (sélection de messages sur Android)."""
from pathlib import Path

from nkul.core.transfer.manager import TransferManager
from nkul.core.transfer.manifest import FileManifest


def _manifeste(dossier: Path, nom: str) -> FileManifest:
    source = dossier / nom
    source.write_bytes(b"x" * 5000)
    return FileManifest.from_file(source)


def test_fichier_recu_efface_du_dossier_de_nkul(tmp_path):
    recus = tmp_path / "files"
    recus.mkdir()
    g = TransferManager(files_dir=recus)
    m = _manifeste(tmp_path, "photo.jpg")
    t = g.offer(m, "pair", "in")
    t.path = recus / "photo.jpg"
    t.path.write_bytes(b"y" * 5000)
    assert g.supprimer(t.transfer_id)
    assert not t.path.exists()
    assert g.get(t.transfer_id) is None
    assert not g.supprimer(t.transfer_id)


def test_fichier_envoye_garde_l_original(tmp_path):
    g = TransferManager(files_dir=tmp_path / "files")
    m = _manifeste(tmp_path, "rapport.pdf")
    t = g.offer(m, "pair", "out")
    t.path = tmp_path / "rapport.pdf"
    assert g.supprimer(t.transfer_id)
    assert (tmp_path / "rapport.pdf").exists()      # l'original de l'utilisateur reste
    assert t not in g.all()


def test_fichier_hors_dossier_jamais_efface(tmp_path):
    recus = tmp_path / "files"
    recus.mkdir()
    g = TransferManager(files_dir=recus)
    m = _manifeste(tmp_path, "ailleurs.txt")
    t = g.offer(m, "pair", "in")
    t.path = tmp_path / "ailleurs.txt"               # chemin hors du dossier de NKUL
    assert g.supprimer(t.transfer_id)
    assert (tmp_path / "ailleurs.txt").exists()
