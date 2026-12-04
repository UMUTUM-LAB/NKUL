"""
nkul/core/network/wifi_local.py — Wi-Fi sans routeur (17.15).

Un ordinateur crée lui-même un petit réseau Wi-Fi (≈ 100 m à découvert) ; les
autres le rejoignent. Une fois dessus, NKUL s'y comporte comme sur n'importe
quel réseau local : découverte automatique, messages, fichiers ET appels — rien
d'autre à régler. Aucun routeur, aucun forfait, aucun Internet.

  * Windows 10/11 — trois méthodes, essayées dans l'ordre jusqu'à ce que la
    carte en accepte une (17.17) : Wi-Fi Direct en mode « point d'accès »,
    Point d'accès mobile de Windows, ancien réseau hébergé. Celle qui marche
    est retenue pour la fois suivante ; chaque essai est consigné dans
    nkul-wifi.log.
  * Linux — NetworkManager (`nmcli device wifi hotspot`).
  * Un téléphone — son « point d'accès » fait la même chose, données mobiles
    coupées : c'est la solution de secours partout.

Rejoindre : `netsh wlan` (profil WPA2 temporaire) sous Windows, `nmcli` sous Linux.

Sécurité des commandes : aucun appel ne passe par un interpréteur. Le nom et la
clé du réseau sont contrôlés (jeu de caractères restreint) ; ils parviennent au
script PowerShell par variables d'environnement, jamais par le texte du script,
et sont échappés dans le profil XML de Windows.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

PREFIXE_SSID = "NKUL-"
ALPHABET_CLE = "abcdefghjkmnpqrstuvwxyz23456789"        # sans 0/o, 1/l/i : se dicte sans erreur
_SSID = re.compile(r"^[A-Za-z0-9 _.\-]{1,32}$")
_CLE = re.compile(r"^[\x21-\x7e]{8,63}$")                  # ASCII imprimable, sans espace
CARACTERES_REFUSES_CLE = set("\"'`<>&%^$\\")
CONNEXION_LINUX = "NKUL-sans-routeur"


class ErreurWifi(Exception):
    """Opération Wi-Fi impossible ; le message s'adresse à l'utilisateur."""


# ================================================================ contrôles

def ssid_valide(ssid) -> bool:
    return isinstance(ssid, str) and bool(_SSID.match(ssid)) and ssid == ssid.strip()


def cle_valide(cle) -> bool:
    return isinstance(cle, str) and bool(_CLE.match(cle)) \
        and not (set(cle) & CARACTERES_REFUSES_CLE)


def controler(ssid, cle) -> None:
    if not ssid_valide(ssid):
        raise ErreurWifi("Nom de réseau refusé : lettres, chiffres, espace, « - », « _ » "
                         "ou « . », 32 caractères au plus.")
    if not cle_valide(cle):
        raise ErreurWifi("Clé refusée : 8 à 63 caractères, sans espace ni guillemets, "
                         "ni < > & % ^ $ \\ `.")


def generer_reseau() -> tuple[str, str]:
    """Nom « NKUL-XXXX » et clé de 12 caractères faciles à dicter."""
    suffixe = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(4))
    cle = "".join(secrets.choice(ALPHABET_CLE) for _ in range(12))
    return PREFIXE_SSID + suffixe, cle


def _plateforme() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return "autre"


def _executer(commande: list[str], delai: float = 20, **options) -> subprocess.CompletedProcess:
    """Commande SANS interpréteur (liste d'arguments), fenêtre cachée sous Windows."""
    if os.name == "nt":                                   # pragma: no cover - Windows
        options.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return subprocess.run(commande, capture_output=True, timeout=delai, **options)


def _texte(octets: bytes) -> str:
    """Sortie de netsh : UTF-8 si possible, sinon la page de code de la console."""
    for codage in ("utf-8", "cp850", "cp1252"):
        try:
            return octets.decode(codage)
        except UnicodeDecodeError:
            continue
    return octets.decode("utf-8", "replace")


# ============================================================ réseaux visibles

def analyser_netsh_reseaux(sortie: str) -> list[dict]:
    """`netsh wlan show networks mode=bssid` (français ou anglais) → [{ssid, signal, securise}]."""
    reseaux, courant = [], None
    for ligne in sortie.splitlines():
        m = re.match(r"^\s*SSID\s+\d+\s*:\s?(.*)$", ligne)
        if m:
            courant = {"ssid": m.group(1).strip(), "signal": 0, "securise": True}
            reseaux.append(courant)
            continue
        if courant is None:
            continue
        m = re.match(r"^\s*Signal\s*:\s*(\d+)\s*%", ligne)
        if m:
            courant["signal"] = max(courant["signal"], int(m.group(1)))
            continue
        m = re.match(r"^\s*(Authentification|Authentication)\s*:\s*(.+)$", ligne)
        if m:
            courant["securise"] = m.group(2).strip().lower() not in ("ouvrir", "ouverte", "open")
    return [r for r in reseaux if r["ssid"]]


def _decouper_terse(ligne: str) -> list[str]:
    """Une ligne `nmcli -t` : champs séparés par « : », « \\: » échappé."""
    champs, courant, i = [], "", 0
    while i < len(ligne):
        c = ligne[i]
        if c == "\\" and i + 1 < len(ligne):
            courant += ligne[i + 1]
            i += 2
            continue
        if c == ":":
            champs.append(courant)
            courant = ""
        else:
            courant += c
        i += 1
    champs.append(courant)
    return champs


def analyser_nmcli_reseaux(sortie: str) -> list[dict]:
    """`nmcli -t -f SSID,SIGNAL,SECURITY device wifi list` → [{ssid, signal, securise}]."""
    vus: dict[str, dict] = {}
    for ligne in sortie.splitlines():
        champs = _decouper_terse(ligne)
        if len(champs) < 3 or not champs[0]:
            continue
        signal = int(champs[1]) if champs[1].isdigit() else 0
        reseau = {"ssid": champs[0], "signal": signal,
                  "securise": champs[2].strip() not in ("", "--")}
        if champs[0] not in vus or vus[champs[0]]["signal"] < signal:
            vus[champs[0]] = reseau
    return list(vus.values())


def reseaux_visibles(tous: bool = False) -> list[dict]:
    """Réseaux Wi-Fi alentour — ceux de NKUL d'abord (ou seulement) ; jamais d'exception."""
    try:
        plateforme = _plateforme()
        if plateforme == "windows":
            sortie = _texte(_executer(["netsh", "wlan", "show", "networks", "mode=bssid"]).stdout)
            reseaux = analyser_netsh_reseaux(sortie)
        elif plateforme == "linux" and shutil.which("nmcli"):
            sortie = _executer(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi",
                                "list", "--rescan", "yes"]).stdout.decode("utf-8", "replace")
            reseaux = analyser_nmcli_reseaux(sortie)
        else:
            return []
    except Exception:
        return []
    if not tous:
        reseaux = [r for r in reseaux if r["ssid"].startswith(PREFIXE_SSID)]
    return sorted(reseaux, key=lambda r: (not r["ssid"].startswith(PREFIXE_SSID), -r["signal"]))


# ================================================================== rejoindre

def profil_windows(ssid: str, cle: str) -> str:
    """Profil WLAN (WPA2-Personnel) ; nom et clé échappés pour le XML."""
    from xml.sax.saxutils import escape
    controler(ssid, cle)
    s, k = escape(ssid), escape(cle)
    return ('<?xml version="1.0"?>\n'
            '<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">\n'
            f"  <name>{s}</name>\n"
            f"  <SSIDConfig><SSID><name>{s}</name></SSID></SSIDConfig>\n"
            "  <connectionType>ESS</connectionType>\n"
            "  <connectionMode>manual</connectionMode>\n"
            "  <MSM><security>\n"
            "    <authEncryption><authentication>WPA2PSK</authentication>"
            "<encryption>AES</encryption><useOneX>false</useOneX></authEncryption>\n"
            "    <sharedKey><keyType>passPhrase</keyType><protected>false</protected>"
            f"<keyMaterial>{k}</keyMaterial></sharedKey>\n"
            "  </security></MSM>\n"
            "</WLANProfile>\n")


def commandes_rejoindre(ssid: str, cle: str, plateforme: str | None = None) -> list[list[str]]:
    """Les commandes (listes d'arguments) qui rejoignent le réseau."""
    controler(ssid, cle)
    plateforme = plateforme or _plateforme()
    if plateforme == "windows":
        # Le profil est écrit dans un dossier temporaire désigné par un nom
        # RELATIF (cwd) : netsh comprend mal un chemin avec des espaces.
        return [["netsh", "wlan", "add", "profile", "filename=nkul-profil.xml", "user=current"],
                ["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}"]]
    if plateforme == "linux":
        return [["nmcli", "device", "wifi", "connect", ssid, "password", cle]]
    raise ErreurWifi("Rejoindre un réseau depuis NKUL n'est prévu que sous Windows et Linux : "
                     "passez par les réglages Wi-Fi du système.")


def rejoindre(ssid: str, cle: str) -> str:
    """Rejoint le réseau ; renvoie un texte pour l'utilisateur, lève ErreurWifi sinon."""
    commandes = commandes_rejoindre(ssid, cle)
    if _plateforme() == "windows":                          # pragma: no cover - Windows
        with tempfile.TemporaryDirectory(prefix="nkul-wifi-") as dossier:
            chemin = os.path.join(dossier, "nkul-profil.xml")
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(profil_windows(ssid, cle))
            for commande in commandes:
                r = _executer(commande, cwd=dossier)
                if r.returncode != 0:
                    raise ErreurWifi(f"Windows a refusé ({' '.join(commande[:3])}) : "
                                     f"{_texte(r.stdout + r.stderr).strip()[:200]}")
    else:
        for commande in commandes:
            r = _executer(commande, delai=45)
            if r.returncode != 0:
                raise ErreurWifi("NetworkManager a refusé : "
                                 f"{(r.stdout + r.stderr).decode('utf-8', 'replace').strip()[:200]}")
    return f"Connecté au réseau « {ssid} ». Les NKUL qui s'y trouvent vont apparaître."


# ======================================================== créer le réseau

# Trois façons, sous Windows, d'ouvrir un réseau — chaque carte Wi-Fi en sait
# au moins une, rarement les trois (rapport du 27/11 : « Windows n'a pas pu
# ouvrir le réseau Wi-Fi Direct » alors que le Wi-Fi était allumé). NKUL les
# essaie dans l'ordre, retient celle qui marche sur CE poste, et consigne tout
# dans nkul-wifi.log.
#
#   wifi_direct        — Wi-Fi Direct « hérité » : un point d'accès ordinaire,
#                        sans Internet requis. La plupart des cartes récentes.
#   point_acces_mobile — le « Point d'accès mobile » des réglages de Windows,
#                        piloté par NKUL. Partage une connexion existante (même
#                        sans Internet derrière) : il faut être relié à quelque
#                        chose — câble, autre Wi-Fi.
#   reseau_heberge     — l'ancien « réseau hébergé » (netsh), que seules
#                        certaines cartes anciennes acceptent ; droits
#                        d'administrateur requis.
METHODES_WINDOWS = ("wifi_direct", "point_acces_mobile", "reseau_heberge")
LIBELLES_METHODES = {"wifi_direct": "Wi-Fi Direct", "point_acces_mobile": "Point d'accès mobile de Windows",
                     "reseau_heberge": "Réseau hébergé (netsh)", "nmcli": "NetworkManager"}

_COMMUN_PS = r"""
$ErrorActionPreference = 'Stop'
function Dire($t) { [Console]::Out.WriteLine($t); [Console]::Out.Flush() }
function Arret-Demande { return ($env:NKUL_WIFI_STOP -and (Test-Path -LiteralPath $env:NKUL_WIFI_STOP)) }
function Preparer {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $m = [System.WindowsRuntimeSystemExtensions].GetMethods()
  $script:asTaskOp = ($m | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
      $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  $script:asTaskAct = ($m | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
      $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
}
function Attendre($op, $type) { $t = $script:asTaskOp.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(30000); return $t.Result }
function AttendreAction($op) { $t = $script:asTaskAct.Invoke($null, @($op)); [void]$t.Wait(30000) }
"""

# Wi-Fi Direct hérité. En 17.15, l'écoute des « demandes de connexion »
# (Register-ObjectEvent sur un objet WinRT) était posée AVANT l'ouverture et
# dans le même bloc : si PowerShell la refusait, tout le réseau échouait. Elle
# est désormais facultative — posée après l'ouverture, son échec est seulement
# consigné (AVERT) : les clients ordinaires se connectent sans elle.
SCRIPT_WINDOWS = _COMMUN_PS + r"""
try {
  Preparer
  $null = [Windows.Devices.WiFiDirect.WiFiDirectAdvertisementPublisher, Windows.Devices.WiFiDirect, ContentType = WindowsRuntime]
  $null = [Windows.Security.Credentials.PasswordCredential, Windows.Security.Credentials, ContentType = WindowsRuntime]
  $pub = New-Object Windows.Devices.WiFiDirect.WiFiDirectAdvertisementPublisher
  $pub.Advertisement.IsAutonomousGroupOwnerEnabled = $true
  $pub.Advertisement.LegacySettings.IsEnabled = $true
  $pub.Advertisement.LegacySettings.Ssid = $env:NKUL_WIFI_SSID
  $cred = New-Object Windows.Security.Credentials.PasswordCredential
  $cred.Password = $env:NKUL_WIFI_CLE
  $pub.Advertisement.LegacySettings.Passphrase = $cred
  $pub.Start()
  $attente = 0
  while ($pub.Status -eq 'Created' -and $attente -lt 60) { Start-Sleep -Milliseconds 250; $attente++ }
  if ($pub.Status -ne 'Started') { Dire ("ERREUR statut=" + $pub.Status + " erreur=" + $pub.Error); exit 2 }
  Dire "PRET"
  $ecoute = $null
  try {
    $null = [Windows.Devices.WiFiDirect.WiFiDirectConnectionListener, Windows.Devices.WiFiDirect, ContentType = WindowsRuntime]
    $null = [Windows.Devices.WiFiDirect.WiFiDirectDevice, Windows.Devices.WiFiDirect, ContentType = WindowsRuntime]
    $ecoute = New-Object Windows.Devices.WiFiDirect.WiFiDirectConnectionListener
    Register-ObjectEvent -InputObject $ecoute -EventName ConnectionRequested -SourceIdentifier NkulDemande | Out-Null
  } catch { $ecoute = $null; Dire ("AVERT ecoute indisponible : " + $_.Exception.Message) }
  $appareils = New-Object System.Collections.ArrayList
  while ($true) {
    if ($ecoute) {
      $ev = Wait-Event -SourceIdentifier NkulDemande -Timeout 2
      if ($ev) {
        Remove-Event -EventIdentifier $ev.EventIdentifier
        try {
          $demande = $ev.SourceEventArgs.GetConnectionRequest()
          $op = [Windows.Devices.WiFiDirect.WiFiDirectDevice]::FromIdAsync($demande.DeviceInformation.Id)
          $appareil = Attendre $op ([Windows.Devices.WiFiDirect.WiFiDirectDevice])
          if ($appareil) { [void]$appareils.Add($appareil); Dire "CLIENT" }
        } catch { Dire ("AVERT " + $_.Exception.Message) }
      }
    } else { Start-Sleep -Seconds 2 }
    if (Arret-Demande) { $pub.Stop(); Dire "FERME"; exit 0 }
    if ($pub.Status -ne 'Started') { Dire ("ARRET statut=" + $pub.Status + " erreur=" + $pub.Error); exit 3 }
  }
} catch { Dire ("ERREUR " + $_.Exception.Message); exit 1 }
"""

# Point d'accès mobile (TetheringManager). Il partage un « profil de
# connexion » : celui d'Internet s'il existe, sinon n'importe lequel.
SCRIPT_POINT_ACCES_MOBILE = _COMMUN_PS + r"""
try {
  Preparer
  $null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
  $null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
  $null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
  $profil = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
  if (-not $profil) { $profil = [Windows.Networking.Connectivity.NetworkInformation]::GetConnectionProfiles() | Select-Object -First 1 }
  if (-not $profil) { Dire "ERREUR aucun-profil"; exit 4 }
  $tm = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($profil)
  $cfg = $tm.GetCurrentAccessPointConfiguration()
  $cfg.Ssid = $env:NKUL_WIFI_SSID
  $cfg.Passphrase = $env:NKUL_WIFI_CLE
  AttendreAction ($tm.ConfigureAccessPointAsync($cfg))
  $r = Attendre ($tm.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
  if (-not $r -or $r.Status -ne 'Success') { Dire ("ERREUR statut=" + $r.Status + " " + $r.AdditionalErrorMessage); exit 2 }
  Dire ("PRET profil=" + $profil.ProfileName)
  $vus = -1
  while ($true) {
    Start-Sleep -Seconds 2
    if (Arret-Demande) { $null = Attendre ($tm.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); Dire "FERME"; exit 0 }
    if ($tm.TetheringOperationalState -ne 'On') { Dire ("ARRET etat=" + $tm.TetheringOperationalState); exit 3 }
    if ($tm.ClientCount -ne $vus) { $vus = $tm.ClientCount; Dire ("CLIENTS " + $vus) }
  }
} catch { Dire ("ERREUR " + $_.Exception.Message); exit 1 }
"""

SCRIPTS_WINDOWS = {"wifi_direct": SCRIPT_WINDOWS, "point_acces_mobile": SCRIPT_POINT_ACCES_MOBILE}


def commande_windows(script: str = SCRIPT_WINDOWS) -> list[str]:
    """PowerShell caché ; le script voyage encodé, sans aucune valeur de l'utilisateur."""
    code = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-EncodedCommand", code]


# ------------------------------------------------------------- diagnostic

def analyser_netsh_pilotes(sortie: str) -> dict:
    """`netsh wlan show drivers` (français ou anglais) → ce qui compte pour ouvrir un réseau."""
    info = {"cartes": 0, "pilote": "", "fabricant": "", "version": "", "heberge": None,
            "types_radio": "", "wifi_direct": None}
    for ligne in sortie.splitlines():
        if ":" not in ligne:
            continue
        cle, _, valeur = ligne.partition(":")
        cle, valeur = cle.strip().lower(), valeur.strip()
        if cle in ("interface name", "nom de l'interface", "nom de l’interface"):
            info["cartes"] += 1
        elif cle in ("driver", "pilote") and not info["pilote"]:
            info["pilote"] = valeur
        elif cle in ("vendor", "fournisseur", "fabricant") and not info["fabricant"]:
            info["fabricant"] = valeur
        elif cle == "version" and not info["version"]:
            info["version"] = valeur
        elif cle.startswith(("hosted network supported", "réseau hébergé pris en charge",
                             "reseau heberge pris en charge")):
            info["heberge"] = valeur.lower().startswith(("yes", "oui"))
        elif cle.startswith(("radio types supported", "types de radios pris en charge",
                             "types de radio pris en charge")):
            info["types_radio"] = valeur
        elif "wi-fi direct" in cle and ("support" in cle or "prise en charge" in cle or "pris en charge" in cle):
            info["wifi_direct"] = valeur.lower().startswith(("yes", "oui"))
    return info


def analyser_netsh_interfaces(sortie: str) -> dict:
    """`netsh wlan show interfaces` → carte présente, état, radio coupée."""
    info = {"cartes": 0, "etat": "", "radio_coupee": False, "ssid": ""}
    for ligne in sortie.splitlines():
        if ":" not in ligne:
            continue
        cle, _, valeur = ligne.partition(":")
        cle, valeur = cle.strip().lower(), valeur.strip()
        if cle in ("name", "nom"):
            info["cartes"] += 1
        elif cle in ("state", "état", "etat"):
            info["etat"] = valeur
        elif cle == "ssid" and not info["ssid"]:
            info["ssid"] = valeur
    # « Radio status : Hardware On / Software Off » tient sur deux lignes.
    if re.search(r"\b(software|logiciel|hardware|mat[ée]riel)\s+(off|d[ée]sactiv[ée])", sortie, re.I):
        info["radio_coupee"] = True
    return info


def diagnostic_windows() -> dict:
    """Ce que la carte dit d'elle-même ; jamais d'exception."""
    diag = {"pilotes": {}, "interfaces": {}, "brut": ""}
    for nom, commande, analyse in (("pilotes", ["netsh", "wlan", "show", "drivers"], analyser_netsh_pilotes),
                                   ("interfaces", ["netsh", "wlan", "show", "interfaces"],
                                    analyser_netsh_interfaces)):
        try:
            sortie = _texte(_executer(commande).stdout)
        except Exception as exc:                          # netsh absent, service WLAN arrêté…
            sortie = f"(échec : {exc})"
        diag[nom] = analyse(sortie)
        diag["brut"] += f"--- {' '.join(commande)}\n{sortie.strip()[:3000]}\n"
    return diag


def ordre_methodes(diag: dict, preferee: str | None = None) -> list[str]:
    """La méthode qui a déjà marché sur ce poste d'abord ; le réseau hébergé seulement s'il est pris en charge."""
    ordre = [m for m in METHODES_WINDOWS
             if m != "reseau_heberge" or diag.get("pilotes", {}).get("heberge") is not False]
    if preferee in ordre:
        ordre.remove(preferee)
        ordre.insert(0, preferee)
    return ordre


def expliquer(methode: str, detail: str) -> str:
    """Un échec de Windows, en mots compréhensibles."""
    bas = detail.lower()
    if "radionotavailable" in bas:
        return "la radio Wi-Fi est coupée (mode avion, interrupteur, ou Wi-Fi désactivé)"
    if "resourceinuse" in bas:
        return "la carte est déjà occupée par un autre réseau partagé (Point d'accès mobile allumé ?)"
    if "aucun-profil" in bas:
        return "il faut être relié à un réseau (câble ou autre Wi-Fi) pour que Windows accepte de le partager"
    if "wifinotavailable" in bas or "notavailable" in bas or "operationinprogress" in bas:
        return "Windows refuse le partage sur cette carte pour l'instant"
    if "requires elevation" in bas or "administrat" in bas or "accès refusé" in bas or "access is denied" in bas:
        return "il faut lancer NKUL en tant qu'administrateur pour cette méthode"
    if "délai" in bas:
        return "Windows n'a pas répondu à temps"
    if "class not registered" in bas or "classe non enregistrée" in bas or "unable to find type" in bas \
            or "type introuvable" in bas:
        return "cette version de Windows ne propose pas cette fonction"
    return detail.strip()[:160] or "échec sans explication de Windows"


def _journal(texte: str) -> None:
    """nkul-wifi.log, à côté des autres journaux (dossier de données)."""
    try:
        from .. import erreurs
        dossier = getattr(erreurs, "_dossier", None)
        if dossier is None:
            return
        chemin = dossier / "nkul-wifi.log"
        if chemin.exists() and chemin.stat().st_size > 512_000:
            chemin.replace(chemin.with_suffix(".log.ancien"))
        with open(chemin, "a", encoding="utf-8") as f:
            for ligne in texte.rstrip().splitlines():
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {ligne}\n")
    except Exception:
        pass


def commandes_linux(ssid: str, cle: str) -> tuple[list[str], list[str]]:
    """(créer, arrêter) avec NetworkManager."""
    controler(ssid, cle)
    return (["nmcli", "device", "wifi", "hotspot", "con-name", CONNEXION_LINUX,
             "ssid", ssid, "password", cle],
            ["nmcli", "connection", "down", CONNEXION_LINUX])


class PointAcces:
    """Le réseau sans routeur que CE poste a créé (un seul à la fois)."""

    def __init__(self, preferee: str | None = None) -> None:
        self.preferee = preferee                 # méthode qui a marché la dernière fois
        self.methode: str | None = None
        self.tentatives: list[tuple[str, str]] = []
        self._fichier_arret: str | None = None
        self.ssid: str | None = None
        self.cle: str | None = None
        self.depuis: float | None = None
        self.clients = 0
        self._processus: subprocess.Popen | None = None
        self._arret: list[str] | None = None
        self.dernier_message = ""

    @property
    def actif(self) -> bool:
        if self._processus is not None and self._processus.poll() is not None:
            self._processus = None                 # PowerShell terminé : réseau fermé
            self.ssid = None
        return self.ssid is not None

    def etat(self) -> dict:
        return {"actif": self.actif, "ssid": self.ssid, "cle": self.cle, "clients": self.clients,
                "depuis_s": int(time.time() - self.depuis) if self.depuis and self.actif else 0,
                "message": self.dernier_message, "methode": self.methode,
                "methode_libelle": LIBELLES_METHODES.get(self.methode or "", ""),
                "tentatives": list(self.tentatives)}

    def creer(self, ssid: str | None = None, cle: str | None = None) -> dict:
        """Ouvre le réseau (bloquant : quelques secondes). Lève ErreurWifi en cas d'échec."""
        if self.actif:
            return self.etat()
        if ssid is None or cle is None:
            ssid, cle = generer_reseau()
        controler(ssid, cle)
        plateforme = _plateforme()
        self.tentatives = []
        if plateforme == "windows":
            self._creer_windows(ssid, cle)
        elif plateforme == "linux":
            if not shutil.which("nmcli"):
                raise ErreurWifi("NetworkManager (nmcli) est introuvable : créez le point "
                                 "d'accès depuis les réglages du système, ou d'un téléphone.")
            creer, arreter = commandes_linux(ssid, cle)
            r = _executer(creer, delai=45)
            if r.returncode != 0:
                raise ErreurWifi("NetworkManager a refusé de créer le réseau : "
                                 f"{(r.stdout + r.stderr).decode('utf-8', 'replace').strip()[:200]}")
            self._arret = arreter
            self.methode = "nmcli"
        else:
            raise ErreurWifi("Créer un réseau depuis NKUL n'est prévu que sous Windows et Linux. "
                             "Le point d'accès d'un téléphone (données coupées) fait l'affaire.")
        self.ssid, self.cle, self.depuis, self.clients = ssid, cle, time.time(), 0
        self.dernier_message = "réseau ouvert"
        return self.etat()

    def _creer_windows(self, ssid: str, cle: str) -> None:
        """Essaie chaque méthode que la carte peut connaître ; garde la première qui marche."""
        diag = diagnostic_windows()
        pilotes, interfaces = diag["pilotes"], diag["interfaces"]
        _journal(f"=== ouverture de « {ssid} » — carte : {pilotes.get('pilote') or '?'} "
                 f"({pilotes.get('fabricant') or '?'}, version {pilotes.get('version') or '?'}) ; "
                 f"réseau hébergé : {pilotes.get('heberge')} ; radios : {pilotes.get('types_radio') or '?'} ; "
                 f"état : {interfaces.get('etat') or '?'}\n{diag['brut']}")
        if not pilotes.get("cartes") and not interfaces.get("cartes"):
            raise ErreurWifi("Aucune carte Wi-Fi n'est visible pour Windows (ou le service « Configuration "
                             "automatique WLAN » est arrêté). Branchez une clé Wi-Fi, ou utilisez le point "
                             "d'accès d'un téléphone.")
        if interfaces.get("radio_coupee"):
            raise ErreurWifi("La radio Wi-Fi est coupée (mode avion ou interrupteur) : rallumez-la, puis "
                             "recommencez.")
        for methode in ordre_methodes(diag, self.preferee):
            try:
                if methode == "reseau_heberge":
                    self._essayer_reseau_heberge(ssid, cle)
                else:
                    self._essayer_powershell(methode, ssid, cle)
            except ErreurWifi as erreur:
                raison = expliquer(methode, str(erreur))
                self.tentatives.append((methode, raison))
                _journal(f"[{methode}] échec : {erreur}")
                continue
            self.methode = methode
            self.tentatives.append((methode, "ouvert"))
            _journal(f"[{methode}] réseau ouvert")
            return
        _journal("aucune méthode n'a fonctionné")
        detail = " ; ".join(f"{LIBELLES_METHODES[m]} : {r}" for m, r in self.tentatives)
        if pilotes.get("heberge") is False:
            detail += " ; Réseau hébergé : non pris en charge par cette carte"
        raise ErreurWifi(
            "Ce poste n'a pas pu ouvrir de réseau Wi-Fi — " + detail + ". Ce n'est pas bloquant : "
            "faites ouvrir le réseau par un autre ordinateur (ou par un téléphone, données coupées) "
            "et faites « Rejoindre » ici — rejoindre marche avec toutes les cartes. Détails : "
            "nkul-wifi.log.")

    def _essayer_powershell(self, methode: str, ssid: str, cle: str) -> None:
        arret = os.path.join(tempfile.gettempdir(), f"nkul-wifi-arret-{os.getpid()}-{secrets.token_hex(4)}")
        env = {**os.environ, "NKUL_WIFI_SSID": ssid, "NKUL_WIFI_CLE": cle, "NKUL_WIFI_STOP": arret}
        try:
            processus = subprocess.Popen(
                commande_windows(SCRIPTS_WINDOWS[methode]), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise ErreurWifi(f"PowerShell introuvable : {exc}") from None
        premiere = _lire_ligne(processus, 40)
        if not premiere.startswith("PRET"):
            with contextlib.suppress(Exception):
                processus.kill()
            raise ErreurWifi(premiere[len("ERREUR "):] if premiere.startswith("ERREUR") else
                             (premiere or "PowerShell s'est arrêté sans rien dire"))
        if " " in premiere:
            self.dernier_message = premiere
        self._processus, self._fichier_arret = processus, arret
        threading.Thread(target=self._suivre, args=(processus,), name="nkul-wifi",
                         daemon=True).start()

    def _essayer_reseau_heberge(self, ssid: str, cle: str) -> None:
        for commande in (["netsh", "wlan", "set", "hostednetwork", "mode=allow", f"ssid={ssid}",
                          f"key={cle}", "keyUsage=temporary"],
                         ["netsh", "wlan", "start", "hostednetwork"]):
            r = _executer(commande)
            if r.returncode != 0:
                raise ErreurWifi(_texte(r.stdout + r.stderr).strip()[:200] or "refus de netsh")
        self._arret = ["netsh", "wlan", "stop", "hostednetwork"]

    def _suivre(self, processus) -> None:
        for brut in iter(processus.stdout.readline, b""):
            ligne = _texte(brut).strip()
            if ligne == "CLIENT":
                self.clients += 1
            elif ligne.startswith("CLIENTS "):
                with contextlib.suppress(ValueError):
                    self.clients = int(ligne.split()[1])
            elif ligne:
                self.dernier_message = ligne[:200]
                _journal(f"[{self.methode}] {ligne[:200]}")

    def arreter(self) -> bool:
        if self.ssid is None and self._processus is None:
            return False
        processus, self._processus = self._processus, None
        if processus is not None:
            # On demande d'abord au script de refermer proprement : tué net, le
            # Point d'accès mobile de Windows resterait allumé.
            if self._fichier_arret:
                with contextlib.suppress(Exception):
                    open(self._fichier_arret, "w").close()
                with contextlib.suppress(Exception):
                    processus.wait(8)
            with contextlib.suppress(Exception):
                if processus.poll() is None:
                    processus.terminate()
                    processus.wait(5)
            if self._fichier_arret:
                with contextlib.suppress(Exception):
                    os.remove(self._fichier_arret)
                self._fichier_arret = None
        if self._arret:
            with contextlib.suppress(Exception):
                _executer(self._arret)
            self._arret = None
        self.ssid = self.cle = self.depuis = None
        self.dernier_message = "réseau fermé"
        return True


def _lire_ligne(processus, delai: float) -> str:
    """Première ligne du PowerShell, ou « ERREUR délai » au bout de `delai` secondes."""
    resultat: list[str] = []
    fil = threading.Thread(target=lambda: resultat.append(_texte(processus.stdout.readline())),
                           daemon=True)
    fil.start()
    fil.join(delai)
    if not resultat:
        return "ERREUR délai dépassé"
    return resultat[0].strip()
