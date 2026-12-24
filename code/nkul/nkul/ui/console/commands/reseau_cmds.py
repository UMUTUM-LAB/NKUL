"""
nkul/ui/console/commands/reseau_cmds.py — Adresse cachée, proximité,
liste blanche, journal des accès, statistiques (lot 6, 17.7).
"""

from __future__ import annotations

import time

from ..registry import Command, CommandError


def _enregistrer(ctx) -> None:
    try:
        ctx.kernel.config.save()
    except Exception:
        pass


class RelaisCommand(Command):
    name, aliases = "/relais", ("/adresse-cachee",)
    usage = ("/relais [etat | oui | non | serveur <id@hôte:port> | retirer <id> | tester [carte] | "
             "maison oui|non [nom fixe] | proches oui|non | servir off|contacts|approuves|tous]")
    summary = "Adresse cachée : messages et appels par un relais ; votre IP n'est plus donnée"
    category = "réseau"
    example = "/relais serveur 2f…a9@198.51.100.7:9468"

    async def execute(self, ctx, args):
        k = ctx.kernel
        action = args[0].lower() if args else "etat"
        if action in ("oui", "on"):
            k.config.set("relais.adresse_cachee", True)
            _enregistrer(ctx)
            await k.activer_relais()
        elif action in ("non", "off"):
            k.config.set("relais.adresse_cachee", False)
            _enregistrer(ctx)
            await k.activer_relais()
            k._appliquer_adresse()
        elif action == "serveur":
            if len(args) < 2 or "@" not in args[1]:
                raise CommandError("Syntaxe : /relais serveur <identifiant>@<hôte:port> (ou la carte nkul-relais:…)")
            try:
                k.ajouter_relais(args[1])
            except ValueError as erreur:
                raise CommandError(str(erreur)) from None
            _enregistrer(ctx)
            await k.activer_relais()
        elif action == "tester":
            rapport = await k.tester_relais(args[1] if len(args) > 1 else None)
            return ("✓ " if rapport.get("ok") else "✗ ") + rapport.get("raison", "")
        elif action == "maison":
            choix = args[1].lower() if len(args) > 1 else ""
            actif = True if choix in ("oui", "on") else False if choix in ("non", "off") else None
            nom = args[2] if len(args) > 2 else None
            etat = await k.relais_maison(actif=actif, nom_public=nom)
            lignes = [f"  Relais de la maison : {'actif' if etat['actif'] else 'inactif'} — {etat['verdict']}",
                      f"    {etat['explication']}"]
            if etat.get("carte"):
                lignes.append(f"    carte relais : nkul-relais:{etat['carte']}")
            return "\n".join(lignes)
        elif action == "retirer":
            if len(args) < 2:
                raise CommandError("Syntaxe : /relais retirer <identifiant>")
            k.config.set("relais.serveurs", [s for s in (k.config.get("relais.serveurs", []) or [])
                                             if not s.startswith(args[1])])
            _enregistrer(ctx)
        elif action == "proches":
            k.config.set("relais.proches", len(args) > 1 and args[1].lower() in ("oui", "on"))
            _enregistrer(ctx)
        elif action == "servir":
            if len(args) < 2 or args[1] not in ("off", "contacts", "approuves", "tous"):
                raise CommandError("Syntaxe : /relais servir off|contacts|approuves|tous")
            k.config.set("relais.servir", args[1])
            _enregistrer(ctx)
        elif action != "etat":
            raise CommandError(self.usage)
        e = k.etat_relais()
        serveur = e["serveur"]
        lignes = [
            "  Adresse cachée",
            f"    demandée ............ {'oui' if e['demande'] else 'non'}",
            f"    effective ........... "
            + (f"oui — par {e['relais']}" if e["cachee"] else "non — votre adresse IP est donnée à vos correspondants"),
            f"    adresse annoncée .... {e['adresse_annoncee']}",
            f"    relais choisis ...... {', '.join(k.config.get('relais.serveurs', []) or []) or 'aucun (un proche de confiance sera essayé)'}",
            "",
            "  Ce nœud comme relais",
            f"    politique ........... {serveur['politique']}",
            f"    inscrits ............ {len(serveur['inscrits'])}",
            f"    trames relayées ..... {serveur['trames']} ({serveur['octets']} octets)",
            f"    passages d'appel .... {serveur['passages']} ouverts",
            f"    refus ............... {serveur['refus']}",
        ]
        if not e["cachee"] and e["demande"]:
            lignes += ["", "  Aucun relais n'a accepté. Ajoutez votre serveur : /relais serveur <id@hôte:port>",
                       "  (sur le serveur : python relais.py --hote-public <son IP>)."]
        return "\n".join(lignes)


class ListeBlancheCommand(Command):
    name, aliases = "/listeblanche", ("/liste-blanche", "/whitelist")
    usage = "/listeblanche [off | contacts | approuves]"
    summary = "Liste blanche : seuls vos contacts (ou vos contacts vérifiés) peuvent vous joindre"
    category = "sécurité"

    async def execute(self, ctx, args):
        k = ctx.kernel
        if args:
            if args[0] not in ("off", "contacts", "approuves"):
                raise CommandError(self.usage)
            k.config.set("securite.liste_blanche", args[0])
            _enregistrer(ctx)
        mode = k.config.get("securite.liste_blanche", "off")
        textes = {"off": "désactivée — tout correspondant authentifiable peut vous écrire",
                  "contacts": "vos contacts seulement (nommés, ajoutés, ou reçus par carte)",
                  "approuves": "vos contacts VÉRIFIÉS seulement (les autres peuvent juste s'authentifier)"}
        return f"  Liste blanche : {textes[mode]}."


class JournalCommand(Command):
    name, aliases = "/journal", ("/acces-journal", "/accès")
    usage = "/journal [nombre] [--alertes]"
    summary = "Journal des accès : authentifications, refus, déverrouillages, relais (30 jours)"
    category = "sécurité"

    async def execute(self, ctx, args):
        k = ctx.kernel
        alertes = "--alertes" in args
        nombre = next((int(a) for a in args if a.isdigit()), 30)
        lignes = k.journal_acces(nombre * (3 if alertes else 1))
        if alertes:
            lignes = [l for l in lignes if l["gravite"] != "info"][:nombre]
        if not lignes:
            return "  Journal vide."
        marque = {"info": " ", "avert": "!", "alerte": "‼"}
        sortie = ["  Journal des accès (le plus récent d'abord) :"]
        for l in lignes:
            sortie.append(f"  {marque.get(l['gravite'], ' ')} {time.strftime('%d/%m %H:%M:%S', time.localtime(l['ts']))}  "
                          f"{l['evenement']}" + (f" — {l['nom']}" if l["nom"] else "")
                          + (f"  [{l['adresse']}]" if l["adresse"] else ""))
        return "\n".join(sortie)


class StatistiquesCommand(Command):
    name, aliases = "/statistiques", ("/activite", "/activité")
    usage = "/statistiques [jours]"
    summary = "Activité : messages, appels, fichiers, correspondants, sécurité, relais"
    category = "général"

    async def execute(self, ctx, args):
        jours = int(args[0]) if args and args[0].isdigit() else 30
        s = ctx.kernel.statistiques(jours)
        a = s["appels"]
        lignes = [
            f"  Activité des {jours} derniers jours",
            f"    messages ...... {s['messages']['envoyes']} envoyés, {s['messages']['recus']} reçus",
            f"    appels ........ {a['nombre']} ({a['video']} vidéo), {a['duree_s'] // 60} min au total, "
            f"{a['manques']} manqués",
            f"    fichiers ...... {s['fichiers']['envoyes']} envoyés, {s['fichiers']['recus']} reçus "
            f"({s['fichiers']['octets'] / 1e6:.1f} Mo)",
            f"    correspondants  {s['reseau']['correspondants']} ({s['reseau']['en_ligne']} en ligne)",
            f"    sécurité ...... {s['securite']['rejets']} trames rejetées, "
            f"{s['acces']['alertes']} alertes au journal",
            f"    adresse ....... {'cachée par ' + str(s['relais']['relais']) if s['relais']['cachee'] else 'visible'}",
        ]
        if s["principaux"]:
            lignes.append("    les plus actifs : " + ", ".join(f"{p['nom']} ({p['messages']})" for p in s["principaux"]))
        if s["messages_par_jour"]:
            maximum = max(j["envoyes"] + j["recus"] for j in s["messages_par_jour"].values()) or 1
            lignes.append("")
            for jour, j in list(s["messages_par_jour"].items())[-14:]:
                total = j["envoyes"] + j["recus"]
                lignes.append(f"    {jour[5:]}  {'█' * max(1, round(total / maximum * 30))} {total}")
        return "\n".join(lignes)


class ProximiteCommand(Command):
    name, aliases = "/bluetooth", ("/proximite", "/maille")
    usage = ("/bluetooth [etat | oui | non | chercher [secondes] | appairer | auto oui|non | "
             "voisin <pair> <adresse MAC> | relayer oui|non]")
    summary = "Sans Internet : Bluetooth et relais de proche en proche (maillage)"
    category = "réseau"
    example = "/bluetooth voisin bob AA:BB:CC:DD:EE:FF"

    async def execute(self, ctx, args):
        from ....core.network.proximite import bluetooth_disponible, ecrire_bt
        k = ctx.kernel
        action = args[0].lower() if args else "etat"
        if action in ("oui", "on"):
            k.config.set("proximite.bluetooth", True)
            _enregistrer(ctx)
            rapport = await k.demarrer_proximite()
            if "bluetooth" in rapport:
                return f"  Bluetooth : {rapport['bluetooth']}."
        elif action in ("non", "off"):
            k.config.set("proximite.bluetooth", False)
            _enregistrer(ctx)
            for lien in list(k.maillage.liens):
                if type(lien).__name__ == "LienBluetooth":
                    await lien.stop()
        elif action in ("chercher", "rechercher", "scan"):
            secondes = float(args[1]) if len(args) > 1 and args[1].replace(".", "").isdigit() else 0.0
            rapport = await k.decouvrir_bluetooth(secondes)
            if rapport.get("erreur"):
                raise CommandError(rapport["erreur"])
            lignes = [f"  {rapport['appareils']} appareil(s) connu(s) du système essayé(s) ; "
                      f"{len(rapport['nkul'])} avec NKUL :"]
            for t in rapport["nkul"]:
                lignes.append(f"    {t['pair']:<20} {t['adresse']}" + ("   (nouveau)" if t["nouveau"] else ""))
            if not rapport["nkul"]:
                lignes.append("    aucun. Appairez d'abord l'appareil dans le système : /bluetooth appairer")
            return "\n".join(lignes)
        elif action in ("appairer", "apparier"):
            from ....core.network.proximite import ouvrir_reglages_bluetooth
            return ("  Réglages Bluetooth du système ouverts : appairez l'appareil, puis "
                    "« /bluetooth chercher »." if ouvrir_reglages_bluetooth() else
                    "  Ouvrez les réglages Bluetooth du système pour appairer l'appareil.")
        elif action == "auto":
            k.config.set("proximite.decouverte_auto", len(args) > 1 and args[1].lower() in ("oui", "on"))
            _enregistrer(ctx)
        elif action == "voisin":
            if len(args) < 3:
                raise CommandError("Syntaxe : /bluetooth voisin <pair> <adresse MAC>")
            pair = k.registry.resolve(args[1])
            if pair is None:
                raise CommandError(f"Pair introuvable : {args[1]}")
            adresse = ecrire_bt(args[2])
            pair.endpoint = adresse
            k._persist_peer(pair)
            await k._saluer_voisin(pair.peer_id)
            return f"  {pair.label} joignable par Bluetooth ({adresse})."
        elif action == "relayer":
            k.config.set("proximite.relayer", len(args) > 1 and args[1].lower() in ("oui", "on"))
            _enregistrer(ctx)
        elif action != "etat":
            raise CommandError(self.usage)
        e = k.maillage.etat()
        return "\n".join([
            f"  Bluetooth ........... {'disponible' if bluetooth_disponible() else 'indisponible sur ce système'}"
            f"{' · actif' if 'LienBluetooth' in e['liens'] else ''}",
            f"  voisins à portée .... {e['voisins']} ({e['voisins_identifies']} identifiés)",
            f"  relais de proche en proche : {'oui' if k.config.get('proximite.relayer', True) else 'non'}",
            f"  découverte automatique des appareils appairés : "
            f"{'oui' if k.config.get('proximite.decouverte_auto', True) else 'non'}",
            f"  trames émises {e['emises']} · relayées {e['relayees']} · reçues {e['recues']} · "
            f"en attente d'un voisin {e['en_attente']}"])


class LoRaCommand(Command):
    name, aliases = "/lora", ("/radio", "/meshtastic")
    usage = "/lora [etat | oui | non | port <COM3 | /dev/ttyUSB0 | auto> | annonce oui|non | annoncer]"
    summary = "Radio LoRa Meshtastic en USB : textes courts à plusieurs kilomètres, sans réseau"
    category = "réseau"
    example = "/lora port COM5"

    async def execute(self, ctx, args):
        from ....core.network.lora import TAILLE_MAX_LORA, meshtastic_disponible, ports_meshtastic
        k = ctx.kernel
        action = args[0].lower() if args else "etat"
        if action in ("oui", "on"):
            k.config.set("lora.actif", True)
            _enregistrer(ctx)
            rapport = await k.demarrer_proximite()
            if "lora" in rapport:
                return f"  LoRa : {rapport['lora']}."
        elif action in ("non", "off"):
            k.config.set("lora.actif", False)
            _enregistrer(ctx)
            await k.arreter_lora()
        elif action == "port":
            if len(args) < 2:
                raise CommandError("Syntaxe : /lora port <COM3 | /dev/ttyUSB0 | auto>")
            port = "" if args[1].lower() == "auto" else args[1]
            if port and not all(c.isalnum() or c in "/._-" for c in port):
                raise CommandError(f"Port refusé : {port}")
            k.config.set("lora.port", port)
            _enregistrer(ctx)
            if k.lien_lora() is not None:                 # on rouvre sur le nouveau port
                await k.arreter_lora()
                rapport = await k.demarrer_proximite()
                return f"  LoRa : {rapport.get('lora', 'arrêtée')}."
        elif action == "annonce":
            k.config.set("lora.annonce", len(args) > 1 and args[1].lower() in ("oui", "on"))
            _enregistrer(ctx)
        elif action in ("annoncer", "saluer"):
            lien = k.lien_lora()
            if lien is None:
                raise CommandError("Radio inactive : /lora oui")
            await lien.annoncer_maintenant()
            return "  Salut diffusé : les NKUL à portée de radio vont répondre."
        elif action != "etat":
            raise CommandError(self.usage)
        lien = k.lien_lora()
        lignes = [f"  bibliothèque meshtastic : {'présente' if meshtastic_disponible() else 'absente (pip install meshtastic)'}",
                  f"  radio ................. " + (
                      f"{lien.noeud} sur {lien.etat()['port'] or 'radio simulée'}" if lien else
                      ("demandée, non ouverte" if k.config.get("lora.actif", False) else "désactivée"))]
        if lien is None:
            ports = ports_meshtastic() if meshtastic_disponible() else []
            lignes.append(f"  ports détectés ........ {', '.join(ports) if ports else 'aucun'}")
        else:
            e = lien.etat()
            lignes += [f"  radios NKUL entendues . {e['voisins']}",
                       f"  trames émises {e['trames_emises']} · reçues {e['trames_recues']} · "
                       f"fragments en file {e['en_file']}",
                       f"  refusées : trop longues {e['refusees_trop_longues']} · "
                       f"file pleine {e['refusees_file_pleine']}"]
        m = k.maillage.etat()
        if m.get("passerelle"):
            lignes.append(f"  passerelle ............ oui — {m['clients']} poste(s) du réseau local servis ; "
                          f"vers la radio {m['vers_radio']} · vers les postes {m['vers_clients']}")
        elif m.get("passerelles"):
            lignes.append(f"  passerelle du réseau .. {m['passerelles']} trouvée(s) : vos messages "
                          "passent par elle quand le destinataire est hors d'atteinte")
        elif lien is not None:
            lignes.append("  passerelle ............ non (Réglages › Réseau › Radio LoRa)")
        lignes.append(f"  textes courts seulement : {TAILLE_MAX_LORA} octets par trame au plus "
                      "(fichiers et appels passent par le Bluetooth, le Wi-Fi ou Internet)")
        return "\n".join(lignes)


class WifiCommand(Command):
    name, aliases = "/wifi", ("/sansrouteur",)
    usage = "/wifi [etat | creer | fermer | reseaux | rejoindre <nom> <clé>]"
    summary = "Wi-Fi sans routeur : ce poste ouvre un réseau, les autres le rejoignent"
    category = "réseau"
    example = "/wifi rejoindre NKUL-7KQ2 abcdefgh2345"

    async def execute(self, ctx, args):
        from ....core.network.wifi_local import ErreurWifi, reseaux_visibles
        k = ctx.kernel
        action = args[0].lower() if args else "etat"
        try:
            if action in ("creer", "créer", "ouvrir"):
                e = await k.creer_wifi()
                essais = "".join(f"\n  · {m} : {r}" for m, r in e.get("tentatives", [])[:-1])
                return (f"  Réseau ouvert : « {e['ssid']} »   clé : {e['cle']}"
                        + (f"   ({e['methode_libelle']})" if e.get("methode_libelle") else "")
                        + (f"\n  Méthodes écartées avant :{essais}" if essais else "") + "\n"
                        "  Sur les autres postes : /wifi rejoindre "
                        f"{e['ssid']} {e['cle']}  (ou les réglages Wi-Fi du système).")
            if action in ("fermer", "arreter", "arrêter"):
                return "  Réseau fermé." if await k.fermer_wifi() else "  Aucun réseau ouvert par ce poste."
            if action in ("reseaux", "réseaux", "chercher"):
                import asyncio
                liste = await asyncio.get_running_loop().run_in_executor(None, reseaux_visibles)
                if not liste:
                    return "  Aucun réseau NKUL alentour (« /wifi creer » sur un autre poste)."
                return "\n".join(f"  {r['ssid']:<20} signal {r['signal']} %" for r in liste)
            if action == "rejoindre":
                if len(args) < 3:
                    raise CommandError("Syntaxe : /wifi rejoindre <nom> <clé>")
                return "  " + await k.rejoindre_wifi(args[1], args[2])
        except ErreurWifi as erreur:
            raise CommandError(str(erreur)) from None
        if action != "etat":
            raise CommandError(self.usage)
        e = k.point_acces().etat()
        if not e["actif"]:
            return ("  Aucun réseau ouvert par ce poste.\n"
                    "  « /wifi creer » pour en ouvrir un ; « /wifi reseaux » pour voir ceux d'à côté.")
        return (f"  Réseau ouvert : « {e['ssid']} »   clé : {e['cle']}\n"
                f"  depuis {e['depuis_s'] // 60} min · appareils connectés : {e['clients']}")


COMMANDS = [RelaisCommand(), ListeBlancheCommand(), JournalCommand(), StatistiquesCommand(),
            ProximiteCommand(), LoRaCommand(), WifiCommand()]


class LangueCommand(Command):
    name = "/langue"
    usage = "/langue modele <code> <nom de la langue>"
    summary = "Produit le fichier à traduire pour ajouter une langue à l'interface (ewondo, duala…)"
    category = "général"
    min_args = 1
    example = "/langue modele ewo Ewondo"

    async def execute(self, ctx, args):
        if args[0] != "modele" or len(args) < 3:
            raise CommandError(self.usage)
        code = args[1].lower()[:12]
        if not code.isalnum() or code == "fr":
            raise CommandError("Code de langue : quelques lettres (ewo, dua, bas, ful, pcm…).")
        try:
            from ...qt.langue import exporter_modele
        except ImportError:
            raise CommandError("Le modèle exige l'interface graphique (PyQt5).")
        chemin = ctx.kernel.data_dir / "langues" / f"{code}.json"
        if chemin.exists():
            raise CommandError(f"Le fichier existe déjà : {chemin}")
        nombre = exporter_modele(chemin, code, " ".join(args[2:]))
        return (f"  Modèle écrit : {chemin}\n"
                f"  {nombre} textes à traduire (l'anglais est donné en regard).\n"
                "  Remplissez les valeurs, puis relancez NKUL : la langue apparaîtra dans "
                "Réglages › Affichage. Les textes non traduits restent en français.")


COMMANDS.append(LangueCommand())
