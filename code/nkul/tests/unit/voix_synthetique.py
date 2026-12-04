"""Signaux d'essai pour le traitement de la voix : parole synthétique, bruit, écho."""
import numpy as np

F = 16_000


def parole(duree_s: float, graine: int = 1, f0=(110, 190), niveau=0.25,
           pauses=(0.05, 0.25)) -> np.ndarray:
    """
    Parole synthétique : voyelles harmoniques à fondamentale glissante, filtrées
    par deux formants, découpées en syllabes de 120 à 320 ms séparées de pauses.
    """
    rng = np.random.default_rng(graine)
    n = int(duree_s * F)
    t = np.arange(n) / F
    sortie = np.zeros(n)
    pos = int(0.2 * F)
    while pos < n:
        longueur = int(rng.uniform(0.12, 0.32) * F)
        fin = min(n, pos + longueur)
        tt = t[pos:fin] - t[pos]
        base = rng.uniform(*f0) * (1 + 0.1 * np.sin(2 * np.pi * 3 * tt))
        phase = 2 * np.pi * np.cumsum(base) / F
        formants = (rng.uniform(300, 900), rng.uniform(900, 2500))
        voyelle = np.zeros(fin - pos)
        for h in range(1, 30):
            fh = base * h
            poids = sum(np.exp(-((fh - fo) / 180.0) ** 2) for fo in formants) + 0.05
            voyelle += poids / h ** 0.6 * np.sin(h * phase)
        enveloppe = np.sin(np.pi * np.linspace(0, 1, fin - pos)) ** 0.7
        sortie[pos:fin] = voyelle * enveloppe
        # Consonne d'attaque : un souffle large bande de 30 à 70 ms.
        souffle = int(rng.uniform(0.03, 0.07) * F)
        debut = max(0, pos - souffle)
        bruit = rng.standard_normal(pos - debut)
        bruit = np.diff(np.concatenate([[0.0], bruit]))          # aigus : « s », « ch », « t »
        sortie[debut:pos] += 0.25 * bruit * np.hanning(pos - debut)
        pos = fin + int(rng.uniform(*pauses) * F)
    sortie /= np.max(np.abs(sortie)) + 1e-9
    return (sortie * niveau).astype(np.float32)


def bruit_rose(duree_s: float, niveau: float, graine: int = 2) -> np.ndarray:
    rng = np.random.default_rng(graine)
    n = int(duree_s * F)
    blanc = rng.standard_normal(n)
    spectre = np.fft.rfft(blanc)
    spectre /= np.sqrt(np.maximum(np.arange(len(spectre)), 1))
    rose = np.fft.irfft(spectre, n)
    return (rose / np.std(rose) * niveau).astype(np.float32)


def reponse_piece(retard_ms: float = 120, duree_ms: float = 120, attenuation=0.4, graine=3):
    """Trajet haut-parleur → micro : un retard, puis une queue réverbérée décroissante."""
    rng = np.random.default_rng(graine)
    r = int(retard_ms * F / 1000)
    queue = int(duree_ms * F / 1000)
    h = np.zeros(r + queue)
    h[r:] = rng.standard_normal(queue) * np.exp(-np.arange(queue) / (queue / 5))
    h[r] += 3.0
    return (h / np.sqrt(np.sum(h ** 2)) * attenuation).astype(np.float32)


def en_trames(signal: np.ndarray, taille: int = 320):
    for i in range(0, len(signal) - taille + 1, taille):
        yield (np.clip(signal[i:i + taille], -1, 1) * 32767).astype("<i2").tobytes()


def de_trames(trames) -> np.ndarray:
    return np.concatenate([np.frombuffer(t, dtype="<i2").astype(np.float32) / 32768 for t in trames])


def energie_db(x: np.ndarray) -> float:
    return 10 * np.log10(np.mean(np.asarray(x, np.float64) ** 2) + 1e-12)
