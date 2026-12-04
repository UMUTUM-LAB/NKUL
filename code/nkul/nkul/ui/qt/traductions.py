"""
nkul/ui/qt/traductions.py — Catalogue de l'interface en anglais.

Clé : le texte français exact de l'interface. « {0} », « {1} »… marquent les
parties variables (nom d'un correspondant, nombre…) : elles sont reprises telles
quelles dans la traduction, à la place indiquée.
"""

EN: dict[str, str] = {
    # ------------------------------------------------------------ menus
    "&Aide": "&Help", "&Correspondants": "&Contacts", "&Fichier": "&File",
    "&Outils": "&Tools", "Config&uration": "Config&uration", "&Affichage": "&View",
    "Affichage": "Display", "Aide de NKUL": "NKUL help", "Aide de NKUL…": "NKUL help…",
    "À propos de NKUL": "About NKUL", "À propos de NKUL…": "About NKUL…",
    "À propos de Qt…": "About Qt…", "Réglages": "Settings", "Réglages…": "Settings…",
    "Réglages de NKUL": "NKUL settings", "Réglages enregistrés.": "Settings saved.",
    "Catalogue des commandes": "Command catalogue", "Catalogue des commandes…": "Command catalogue…",
    "Tableau de bord": "Dashboard", "Tableau de bord…": "Dashboard…",
    "Journal de sécurité…": "Security log…", "Base de données…": "Database…",
    "Messages en attente…": "Pending messages…", "Transferts en cours…": "Transfers in progress…",
    "État du stockage distribué…": "Distributed storage status…", "Vérifier Tor…": "Check Tor…",
    "Vérifier que Tor est prêt": "Check that Tor is ready",
    "Fermer NKUL": "Quit NKUL", "Ouvrir NKUL": "Open NKUL",
    "Sauvegarder…": "Back up…", "Sauvegarder": "Back up", "Sauvegarder NKUL": "Back up NKUL",
    "Restaurer une sauvegarde…": "Restore a backup…", "Restaurer une sauvegarde": "Restore a backup",
    "Restaurer": "Restore", "Corbeille…": "Recycle bin…", "Corbeille": "Recycle bin",
    "Archives…": "Archives…", "Archives": "Archives", "Archiver": "Archive",
    "Supprimer…": "Delete…", "Supprimer": "Delete", "Supprimer {0}": "Delete {0}",
    "Historique des appels": "Call history", "Historique des appels…": "Call history…",
    "Rechercher dans les messages": "Search messages", "Rechercher dans les messages…": "Search messages…",
    "Rechercher dans la conversation…": "Search this conversation…",
    "Rechercher dans cette conversation (Ctrl+F)": "Search this conversation (Ctrl+F)",
    "Ne pas déranger": "Do not disturb",
    "Ne pas déranger : activé — ni son ni alerte.": "Do not disturb: on — no sound, no alerts.",
    "Ne pas déranger : désactivé.": "Do not disturb: off.",
    "Ni son ni fenêtre surgissante ; les appels sonnent en silence":
        "No sound and no pop-ups; calls ring silently",
    "Nettoyer les données orphelines": "Clean up orphaned data",
    "Efface messages, fichiers et appels dont le correspondant n'existe plus":
        "Erases messages, files and calls whose contact no longer exists",
    "Partager un fichier par lien…": "Share a file by link…",
    "Ouvrir un lien de partage…": "Open a share link…",
    "Ouvrir un fichier…": "Open a file…",
    "Thème": "Theme",
    "Copie chiffrée de votre identité, de vos correspondants et messages":
        "Encrypted copy of your identity, contacts and messages",

    # ------------------------------------------------------------ fenêtre principale
    "Conversation": "Conversation", "Console": "Console", "Correspondants": "Contacts",
    "Groupes": "Groups", "Aucune conversation": "No conversation",
    "Choisissez un correspondant à gauche": "Choose a contact on the left",
    "Choisissez un correspondant pour écrire": "Choose a contact to write to",
    "Écrire un message — Entrée pour envoyer": "Write a message — Enter to send",
    "Message à envoyer": "Message to send", "Envoyer": "Send", "Joindre": "Attach",
    "Joindre un fichier": "Attach a file",
    "Joindre un fichier ou une image — le glisser-déposer fonctionne aussi":
        "Attach a file or picture — drag and drop works too",
    "Enregistrer un message vocal": "Record a voice message",
    "Enregistrer un message vidéo": "Record a video message",
    "Enregistrer un message vidéo (une minute au plus)": "Record a video message (one minute at most)",
    "Insérer un emoji": "Insert an emoji", "Emojis (Ctrl+E)": "Emojis (Ctrl+E)",
    "Copier mon identifiant": "Copy my ID", "Ma carte": "My card", "Verrouiller": "Lock",
    "Votre empreinte. Communiquez-la de vive voix pour que vos correspondants puissent vous vérifier.":
        "Your fingerprint. Read it out loud so your contacts can verify you.",
    "Sans nom — cliquez sur Configuration › Réglages": "No name — click Configuration › Settings",
    "Cliquez sur Réglages pour choisir votre nom": "Click Settings to choose your name",
    "Rechercher un correspondant…": "Find a contact…",
    "Chercher sur le réseau": "Search the network",
    "Chercher des correspondants sur le réseau local et dans l'annuaire distribué  (Ctrl+R)":
        "Look for contacts on the local network and in the distributed directory  (Ctrl+R)",
    "Chercher des correspondants sur Internet": "Look for contacts on the Internet",
    "Ajouter": "Add", "Ajouter manuellement": "Add manually", "Ajouter manuellement…": "Add manually…",
    "Ajouter un correspondant": "Add a contact",
    "Ajouter un correspondant par son identifiant": "Add a contact by their ID",
    "Toutes les catégories": "All categories", "Aucune catégorie": "No category",
    "N'afficher qu'une catégorie de correspondants": "Show only one category of contacts",
    "Ranger dans": "File under", "Nouvelle catégorie": "New category",
    "Nouvelle catégorie…": "New category…", "Ranger {0} dans la catégorie :": "File {0} under category:",
    "{0} rangé dans « {1} ».": "{0} filed under “{1}”.",
    "{0} n'a plus de catégorie.": "{0} no longer has a category.",
    "Appeler": "Call", "Appeler…": "Call…", "Appeler {0}": "Call {0}",
    "Appel audio": "Voice call", "Appel vidéo": "Video call", "Appel vidéo…": "Video call…",
    "Vérifier": "Verify", "Vérifier l'empreinte": "Verify fingerprint",
    "Vérifier l'empreinte…": "Verify fingerprint…", "Vérifier {0}": "Verify {0}",
    "Vérifier un correspondant": "Verify a contact",
    "Bloquer": "Block", "Bloquer ce pair": "Block this peer", "Débloquer": "Unblock",
    "Retirer l'approbation": "Remove approval", "Approbation retirée pour {0}.": "Approval removed for {0}.",
    "Renommer…": "Rename…", "Nommer": "Name", "Copier son identifiant": "Copy their ID",
    "Se connecter": "Connect", "Se déconnecter": "Disconnect",
    "Ferme la session avec ce correspondant sans l'oublier":
        "Closes the session with this contact without forgetting them",
    "Tester la présence": "Ping", "Test de présence vers {0}…": "Pinging {0}…",
    "{0} répond en {1} ms.": "{0} answers in {1} ms.",
    "{0} ne répond pas — probablement hors ligne.": "{0} does not answer — probably offline.",
    "Adresse inconnue : impossible de tester la présence.": "Unknown address: cannot ping.",
    "Authentifier": "Authenticate", "Authentification…": "Authenticating…",
    "Échanger une preuve de possession de clé avec ce correspondant":
        "Exchange a proof of key possession with this contact",
    "Renouveler mes clés de session": "Renew my session keys",
    "Corbeille, archive ou effacement définitif de tout ce qui le concerne":
        "Recycle bin, archive or permanent erasure of everything about them",
    "Masque ce correspondant sans rien effacer ; il revient s'il écrit":
        "Hides this contact without erasing anything; they come back if they write",
    "Remettre dans la liste": "Put back in the list",
    "Messages éphémères : effacés des deux côtés après un délai":
        "Disappearing messages: erased on both sides after a delay",
    "Désactivés — messages permanents": "Off — permanent messages",
    "5 minutes": "5 minutes", "1 heure": "1 hour", "1 jour": "1 day", "1 semaine": "1 week",
    "Conversation avec {0} : {1}.": "Conversation with {0}: {1}.",
    "{0} a réglé votre conversation : {1}.": "{0} set your conversation to: {1}.",
    "{0} utilise une version antérieure : vos messages restent permanents chez lui.":
        "{0} uses an older version: your messages stay permanent on their side.",
    "Correspondant injoignable — le message part dès qu'il revient.":
        "Contact unreachable — the message leaves as soon as they are back.",
    "Correspondant injoignable — message déposé hors-ligne.":
        "Contact unreachable — message left in the offline box.",
    "Message remis à {0}.": "Message delivered to {0}.",
    "{0} est hors ligne : le message partira à son retour.":
        "{0} is offline: the message will leave when they are back.",
    "Ouvrez d'abord la conversation du destinataire.": "Open the recipient's conversation first.",
    "Ouvrez une conversation — avec un correspondant ou un groupe — avant de joindre un fichier.":
        "Open a conversation — with a contact or a group — before attaching a file.",
    "Copier": "Copy", "Copier la sélection": "Copy selection", "Copier le message": "Copy message",
    "Copier le lien": "Copy link", "Copié ✓": "Copied ✓",
    "L'empreinte de ce correspondant n'a pas été vérifiée. Le contenu est chiffré, mais rien ne garantit encore à qui.":
        "This contact's fingerprint has not been verified. The content is encrypted, but nothing yet guarantees to whom.",
    "{0} correspondant(s)": "{0} contact(s)", "{0} correspondants affichés.": "{0} contacts shown.",
    "{0} sur {1} — faites défiler pour la suite": "{0} of {1} — scroll for more",
    "Identifiant copié. Collez-le dans un courriel ou un message pour que votre correspondant vous ajoute.":
        "ID copied. Paste it into an e-mail or a message so your contact can add you.",
    "Identifiant de {0} copié.": "{0}'s ID copied.",
    "Recherche en cours sur le réseau local et l'annuaire…": "Searching the local network and the directory…",
    "{0} nouveau(x) correspondant(s) trouvé(s).": "{0} new contact(s) found.",
    "Aucun nouveau correspondant. Recherche effectuée via : {0}.": "No new contact. Searched via: {0}.",
    "Aucun moyen de recherche disponible : ni réseau local, ni annuaire. Ajoutez un correspondant par son identifiant.":
        "No search method available: no local network, no directory. Add a contact by their ID.",
    "Le service de recherche n'est pas actif.": "The search service is not running.",
    "Connexion impossible : {0}": "Cannot connect: {0}", "Envoi impossible : {0}": "Cannot send: {0}",
    "Authentification engagée avec {0} ({1}).": "Authentication started with {0} ({1}).",
    "{0} est authentifié.": "{0} is authenticated.",
    "{0} est authentifié. Vérifiez son empreinte avant d'échanger quoi que ce soit de sensible.":
        "{0} is authenticated. Verify their fingerprint before exchanging anything sensitive.",
    "{0} authentifié — donnez-lui un nom": "{0} authenticated — give them a name",
    "{0} est approuvé.": "{0} is approved.", "{0} est approuvé — son identité est vérifiée.":
        "{0} is approved — their identity is verified.",
    "{0} est bloqué.": "{0} is blocked.", "{0} est bloqué : ses messages seront rejetés.":
        "{0} is blocked: their messages will be rejected.",
    "Session fermée avec {0}. Il reste dans votre liste.": "Session closed with {0}. They stay in your list.",
    "{0} archivé — Correspondants › Archives pour le retrouver.":
        "{0} archived — Contacts › Archives to find them again.",
    "Nom annoncé : {0}": "Announced name: {0}", "le vôtre": "yours",
    "« {0} » désigne déjà un autre correspondant (empreinte {1}).\n\nContinuer le lui retirera : il n'apparaîtra plus que sous son identifiant.":
        "“{0}” already designates another contact (fingerprint {1}).\n\nContinuing will take it from them: they will only appear under their ID.",
    "Ce nom est déjà pris": "This name is already taken",
    "{0} message(s) en attente d'envoi": "{0} message(s) waiting to be sent",
    "{0} transfert(s)": "{0} transfer(s)", "{0} appel(s) dans l'historique": "{0} call(s) in the history",
    "Pendant votre absence : {0}": "While you were away: {0}",
    "Déverrouillé — pendant votre absence : {0}": "Unlocked — while you were away: {0}",
    "{0} message{1} reçu{2}": "{0} message{1} received", "{0} appel{1} manqué{2}": "{0} missed call{1}",
    "{0} message(s) — {1}": "{0} message(s) — {1}", "{0} fichier(s) reçu(s) — {1}": "{0} file(s) received — {1}",
    "{0} appel(s) manqué(s) — {1}": "{0} missed call(s) — {1}",
    "{0} pairs · file {1} · rejets {2}": "{0} peers · queue {1} · rejected {2}",
    "NKUL — connecté": "NKUL — connected", "NKUL — verrouillé": "NKUL — locked",
    "NKUL — {0} message(s) non lu(s)": "NKUL — {0} unread message(s)",
    "NKUL — le tambour qui parle": "NKUL — the talking drum",
    "NKUL est déjà ouvert": "NKUL is already open", "Nœud déverrouillé.": "Node unlocked.",
    "Démarrage…": "Starting…", "Ouverture de l'interface": "Opening the interface",
    "Diagnostiquer": "Diagnose", "Plus tard": "Later",
    "En arrière-plan, le nœud continue de recevoir messages et appels, et reste accessible par l'icône près de l'horloge. Ce choix sera conservé ; vous pourrez le changer dans Configuration › Réglages.":
        "In the background, the node keeps receiving messages and calls, and stays reachable from the icon near the clock. This choice will be kept; you can change it in Configuration › Settings.",
    "Tor est demandé mais n'a pas pu être activé. Vos messages restent chiffrés, sans anonymat réseau.":
        "Tor is requested but could not be enabled. Your messages remain encrypted, without network anonymity.",
    "Acheminement indirect activé : vos messages passeront par {0} correspondants.":
        "Indirect routing on: your messages will go through {0} contacts.",
    "Acheminement indirect désactivé.": "Indirect routing off.",
    "Il faut au moins {0} correspondants vérifiés et joignables ; vous en avez {1}.":
        "At least {0} verified and reachable contacts are needed; you have {1}.",
    "Nettoyage : {0} message(s), {1} transfert(s), {2} appel(s), {3} fichier(s) sans correspondant effacés.":
        "Clean-up: {0} message(s), {1} transfer(s), {2} call(s), {3} file(s) without a contact erased.",
    "Aucune donnée orpheline : la base est propre.": "No orphaned data: the database is clean.",
    "Sauvegarde écrite : {0} ({1} Mo).": "Backup written: {0} ({1} MB).",
    "Sauvegarde impossible : {0}": "Backup failed: {0}", "Restauration impossible : {0}": "Restore failed: {0}",
    "Restauration terminée": "Restore complete",
    "La sauvegarde a été restaurée. NKUL va se fermer : relancez-le et ouvrez-le avec la phrase secrète du nœud restauré.\n\nL'état précédent est conservé ici :\n{0}":
        "The backup has been restored. NKUL will close: start it again and open it with the passphrase of the restored node.\n\nThe previous state is kept here:\n{0}",

    # ------------------------------------------------------------ appels
    "Appel avec {0}": "Call with {0}", "Appel avec {0}  ·  {1}:{2}": "Call with {0}  ·  {1}:{2}",
    "Appel de {0} refusé.": "Call from {0} declined.", "Appel en cours vers {0}…": "Calling {0}…",
    "Appel en cours.": "Call in progress.", "Appel entrant": "Incoming call",
    "Appel impossible : {0}": "Cannot call: {0}", "Appel indisponible": "Calling unavailable",
    "Appel terminé": "Call ended", "Appel terminé avec {0}": "Call with {0} ended",
    "Appel terminé avec {0}.": "Call with {0} ended.", "vous appelle": "is calling you",
    "vous appelle en vidéo": "is video-calling you", "Répondre": "Answer", "Refuser": "Decline",
    "Raccrocher": "Hang up", "Micro": "Mic", "Micro coupé": "Mic off", "Caméra": "Camera",
    "Caméra coupée": "Camera off", "Caméra\nindisponible": "Camera\nunavailable", "Vidéo": "Video",
    "Votre caméra": "Your camera", "En attente de l'image…": "Waiting for video…",
    "Rappeler": "Call back", "Laisser un message": "Leave a message", "Laisser un message ?": "Leave a message?",
    "Non merci": "No thanks",
    "{0} n'a pas répondu ({1}).\n\nVoulez-vous lui laisser un message vocal ?":
        "{0} did not answer ({1}).\n\nWould you like to leave a voice message?",
    "{0} n'a pas pris l'appel — {1}.": "{0} did not take the call — {1}.",
    "Cette machine ne peut pas encore appeler": "This computer cannot make calls yet",
    "Il manque de quoi capter et restituer le son. La messagerie, les fichiers et les groupes fonctionnent normalement.":
        "Something is missing to capture and play sound. Messaging, files and groups work normally.",
    "Un appel établit une liaison directe avec votre correspondant : il verra votre adresse réseau, et vous verrez la sienne.":
        "A call sets up a direct link with your contact: they will see your network address, and you will see theirs.",
    "Appel audio — liaison directe, votre adresse sera visible":
        "Voice call — direct link, your address will be visible",
    "Accepter établit une liaison directe : votre correspondant verra votre adresse réseau.":
        "Accepting sets up a direct link: your contact will see your network address.",
    "⚠ L'empreinte de ce correspondant n'a pas été vérifiée. Vous vous apprêtez à lui livrer votre adresse réseau.":
        "⚠ This contact's fingerprint has not been verified. You are about to give them your network address.",
    "La voix ne supporte pas l'acheminement indirect : les relais y ajouteraient plus d'une demi-seconde et multiplieraient la consommation par cent. La conversation deviendrait impraticable.":
        "Voice does not tolerate indirect routing: relays would add more than half a second and multiply data use a hundredfold. Conversation would become impossible.",
    "Vos messages écrits restent protégés comme d'habitude.": "Your written messages stay protected as usual.",
    "{0} · {1}{2} · {3} kbit/s · tampon {4} ms · aller-retour {5} ms{6}":
        "{0} · {1}{2} · {3} kbit/s · buffer {4} ms · round trip {5} ms{6}",

    # ------------------------------------------------------------ messages vocaux, recherche
    "Message vocal pour {0}": "Voice message for {0}", "Message vidéo pour {0}": "Video message for {0}",
    "Ouverture de la caméra…": "Opening the camera…", "Annuler": "Cancel",
    "Enregistrement impossible : {0}": "Cannot record: {0}",
    "Trop court : maintenez l'enregistrement au moins une demi-seconde.":
        "Too short: keep recording for at least half a second.",
    "Mot ou expression — sans tenir compte des majuscules ni des accents":
        "Word or phrase — case and accents ignored",
    "Toutes les conversations": "All conversations", "Avec {0}": "With {0}", "Chercher": "Search",
    "{0} message(s) trouvé(s).": "{0} message(s) found.", "Aucun message ne contient ce texte.":
        "No message contains this text.", "Aucun appel pour l'instant.": "No calls yet.",
    "Écouter": "Listen", "Écouter ou mettre en pause": "Play or pause", "▶  Regarder": "▶  Watch",
    "Message vidéo": "Video message", "enregistré · {0}": "saved · {0}",
    "🎤  Message vocal": "🎤  Voice message", "🎥  Message vidéo": "🎥  Video message",
    "📞  Message laissé après un appel sans réponse": "📞  Message left after an unanswered call",
    "👁  Voir": "👁  View", "📄  Lire": "📄  Read", "▶  Écouter": "▶  Listen",
    "Ouvrir dans NKUL, sans autre application": "Open in NKUL, without another application",
    "Cliquer pour voir en grand (une fois reçu)": "Click to view full size (once received)",
    "Ouvrir le dossier": "Open folder", "Accepter": "Accept",
    "⚠ Exécutable — n'ouvrez ce fichier que si vous avez vérifié l'empreinte de son expéditeur.":
        "⚠ Executable — only open this file if you have verified its sender's fingerprint.",
    "Proposé : {0} ({1}). L'envoi démarrera dès acceptation.":
        "Offered: {0} ({1}). Sending will start once accepted.",
    "Transfert : {0}": "Transfer: {0}",

    # ------------------------------------------------------------ visionneuse, emojis, orthographe
    "Page précédente (Page préc.)": "Previous page (Page Up)", "Page suivante (Page suiv.)": "Next page (Page Down)",
    "Numéro de page": "Page number", "Réduire (−)": "Zoom out (−)", "Agrandir (+)": "Zoom in (+)",
    "Ajuster": "Fit", "Ajuster à la fenêtre (0)": "Fit to window (0)",
    "Tourner d'un quart de tour (R)": "Rotate a quarter turn (R)", "Dossier": "Folder",
    "Afficher dans le dossier": "Show in folder", "Fermer (Échap)": "Close (Esc)", "Fermer": "Close",
    "Ce type de fichier ne s'affiche pas dans NKUL. « Dossier » permet de l'ouvrir avec une autre application, si vous faites confiance à son expéditeur.":
        "This kind of file cannot be shown in NKUL. “Folder” lets you open it with another application, if you trust its sender.",
    "Ce PDF est protégé par un mot de passe.": "This PDF is password-protected.",
    "Chercher : rire, cœur, merci, Cameroun…": "Search: laugh, heart, thanks, Cameroon…",
    "Chercher un emoji": "Search for an emoji", "Les emojis employés apparaîtront ici.":
        "Emojis you use will appear here.", "Récents": "Recent", "Emoji {0}": "Emoji {0}",
    "Visages": "Faces", "Gestes": "Gestures", "Personnes": "People", "Cœurs et étoiles": "Hearts and stars",
    "Nature": "Nature", "Cuisine": "Food", "Activités": "Activities", "Lieux et transports": "Places and travel",
    "Objets": "Objects", "Symboles": "Symbols", "Drapeaux": "Flags",
    "(aucune suggestion)": "(no suggestions)", "Ajouter « {0} » au dictionnaire": "Add “{0}” to dictionary",
    "Ignorer": "Ignore",

    # ------------------------------------------------------------ groupes
    "Créer un groupe": "Create a group", "Créer un groupe…": "Create a group…",
    "Créer un groupe protégé par un totem": "Create a group protected by a totem",
    "Créer le groupe": "Create group", "Créer": "Create", "Rejoindre": "Join",
    "Rejoindre un groupe": "Join a group", "Rejoindre un groupe…": "Join a group…",
    "Rejoindre un groupe dont on vous a dicté le totem": "Join a group whose totem was read out to you",
    "Inviter": "Invite", "Inviter dans le groupe…": "Invite to the group…", "Inviter dans « {0} »": "Invite to “{0}”",
    "Inviter des correspondants…": "Invite contacts…",
    "Transmettre la clé du groupe à des correspondants": "Send the group key to contacts",
    "Membres": "Members", "Membres de « {0} »": "Members of “{0}”", "Membres du groupe…": "Group members…",
    "Voir les membres…": "View members…", "Invitation": "Invitation", "Engendrer": "Generate",
    "Produire un totem aléatoire, solide et facile à dicter": "Produce a random, strong totem that is easy to read out",
    "Copier le totem pour le conserver le temps de le transmettre": "Copy the totem to keep it until you pass it on",
    "Totem copié — collez-le quelque part de sûr, puis dictez-le.":
        "Totem copied — paste it somewhere safe, then read it out.",
    "Totem engendré — {0} bits, hors de portée d'une recherche exhaustive.":
        "Totem generated — {0} bits, out of reach of an exhaustive search.",
    "Totem choisi à la main : préférez « Engendrer », plus solide et plus facile à dicter.":
        "Hand-picked totem: prefer “Generate”, stronger and easier to read out.",
    "Le totem doit compter au moins huit caractères.": "The totem must have at least eight characters.",
    "le totem qu'on vous a dicté": "the totem that was read out to you",
    "Groupe « {0} » créé — invitez vos correspondants.": "Group “{0}” created — invite your contacts.",
    "Groupe « {0} » créé. Dictez le totem de vive voix aux personnes à inviter, puis transmettez-leur la clé avec « Inviter ».":
        "Group “{0}” created. Read the totem out loud to the people you invite, then send them the key with “Invite”.",
    "Groupe « {0} » quitté.": "Left group “{0}”.", "Vous êtes membre de « {0} ».": "You are a member of “{0}”.",
    "{0} vous invite au groupe « {1} ».\n\nPour le rejoindre, il vous faut le totem, transmis de vive voix.\nLe saisir maintenant ?":
        "{0} invites you to the group “{1}”.\n\nTo join it you need the totem, passed on by voice.\nEnter it now?",
    "{0} correspondant(s) sélectionné(s). N'oubliez pas de leur dicter le totem.":
        "{0} contact(s) selected. Don't forget to read them the totem.",
    "{0} invitation(s) envoyée(s). Chaque destinataire doit maintenant saisir le totem que vous lui aurez dicté.":
        "{0} invitation(s) sent. Each recipient must now enter the totem you read out to them.",
    "{0} membre(s) joint(s), {1} injoignable(s).": "{0} member(s) reached, {1} unreachable.",
    "{0} membre(s) · identifiant {1}": "{0} member(s) · ID {1}", "{0} membres · chiffré par totem":
        "{0} members · totem-encrypted", "{0} membres · {1}": "{0} members · {1}",
    "Choisissez d'abord un groupe dans l'onglet Groupes.": "First choose a group in the Groups tab.",
    "Création impossible": "Cannot create",

    # ------------------------------------------------------------ identité, cartes, vérification
    "Votre identifiant": "Your ID", "Votre empreinte": "Your fingerprint", "Votre nom": "Your name",
    "Votre nom, tel que vos correspondants le verront": "Your name, as your contacts will see it",
    "C'est votre clé publique. Vous pouvez la communiquer sans risque : elle ne permet pas de lire vos messages.":
        "This is your public key. You can share it safely: it cannot be used to read your messages.",
    "Version courte de votre identifiant, à faire vérifier de vive voix par vos correspondants.":
        "Short version of your ID, for your contacts to check by voice.",
    "Il s'affiche en haut de la fenêtre et accompagne votre carte d'identité. Sans nom, l'application n'a que votre identifiant à montrer, ce qui n'aide personne.":
        "It is shown at the top of the window and comes with your identity card. Without a name, the application only has your ID to show, which helps nobody.",
    "Carte d'identité": "Identity card", "Ma carte d'identité…": "My identity card…", "Carte": "Card",
    "Produire l'image à envoyer à vos correspondants": "Produce the picture to send to your contacts",
    "Produire une image à envoyer à vos correspondants": "Produce a picture to send to your contacts",
    "Enregistrer ma carte": "Save my card", "Carte enregistrée": "Card saved",
    "Charger une carte d'identité": "Load an identity card", "Charger une carte reçue…": "Load a received card…",
    "Charger la carte d'identité reçue d'un correspondant": "Load the identity card received from a contact",
    "Analyser la carte": "Read the card", "Enregistrer ce correspondant": "Save this contact",
    "Envoyer plutôt ma carte": "Send my card instead", "Parcourir…": "Browse…",
    "chemin de l'image, ou texte NKUL1:…": "picture path, or NKUL1:… text",
    "⚠ Carte émise il y a {0} jours.": "⚠ Card issued {0} days ago.",
    "{0} enregistré depuis sa carte. Comparez maintenant le code court de vive voix : bouton « Vérifier l'empreinte ».":
        "{0} saved from their card. Now compare the short code by voice: “Verify fingerprint” button.",
    "{0}\n\nVous pouvez l'envoyer par courriel ou messagerie.\n\nRappel : une carte reçue par un canal interceptable ne prouve pas qui vous écrit. Seul le code court, comparé de vive voix, le prouve.":
        "{0}\n\nYou can send it by e-mail or messaging.\n\nReminder: a card received over a channel that can be intercepted does not prove who is writing to you. Only the short code, compared by voice, proves it.",
    "Image PNG (*.png)": "PNG image (*.png)",
    "Images et cartes (*.png *.jpg *.jpeg *.txt *.card);;Tous (*)": "Pictures and cards (*.png *.jpg *.jpeg *.txt *.card);;All (*)",
    "Production impossible : {0}": "Cannot produce: {0}", "64 caractères hexadécimaux": "64 hexadecimal characters",
    "{0} caractères sur 64 attendus.": "{0} of 64 characters expected.",
    "192.168.1.42:9468  (facultatif)": "192.168.1.42:9468  (optional)",
    "Adresse inconnue : cherchez-le sur le réseau ou chargez sa carte":
        "Unknown address: look for them on the network or load their card",
    "Code à comparer de vive voix": "Code to compare by voice", "Les codes concordent": "The codes match",
    "Mon correspondant voit le même code, et je reconnais sa voix":
        "My contact sees the same code, and I recognise their voice",
    "Empreinte de {0} — vérification de repli": "Fingerprint of {0} — fallback check",
    "Voici le sceau de cette clé. Demandez à votre\ncorrespondant s'il voit le même de son côté.":
        "This is the seal of this key. Ask your\ncontact whether they see the same one.",
    "Vérification en cours…": "Verifying…", "Vérification impossible : {0}": "Cannot verify: {0}",
    "Alias   : {0}": "Alias   : {0}", "Adresse     : {0}": "Address     : {0}",

    # ------------------------------------------------------------ phrase secrète
    "Créer l'identité": "Create identity", "Déverrouiller": "Unlock",
    "Huit caractères au minimum.": "Eight characters minimum.", "huit caractères au minimum": "eight characters minimum",
    "répétez-la": "repeat it", "Les deux phrases diffèrent.": "The two passphrases differ.",
    "Les deux saisies diffèrent.": "The two entries differ.",
    "Phrase trop courte : huit caractères au moins.": "Passphrase too short: at least eight characters.",
    "{0} caractères sur 8 au minimum.": "{0} of 8 characters minimum.",
    "Messagerie pair-à-pair — aucun serveur, aucune inscription":
        "Peer-to-peer messaging — no server, no sign-up",
    "Chiffrement de bout en bout X25519 et signature Ed25519": "End-to-end encryption X25519 and Ed25519 signatures",
    "Ce logiciel n'a pas fait l'objet d'un audit de sécurité indépendant. N'engagez pas votre sécurité physique sur lui.":
        "This software has not had an independent security audit. Do not stake your physical safety on it.",

    # ------------------------------------------------------------ partage
    "Fichier partagé": "Shared file", "Fichier à partager par lien": "File to share by link",
    "Lien de partage :": "Share link:", "Télécharger": "Download", "⬇  Télécharger": "⬇  Download",
    "Télécharger un fichier partagé": "Download a shared file",
    "Télécharger « {0} » depuis toutes ses sources": "Download “{0}” from all its sources",
    "Envoyer le lien dans la conversation ouverte": "Send the link in the open conversation",
    "Rester source une fois le fichier reçu": "Keep seeding once the file is received",
    "Être source aide les autres à télécharger plus vite, mais signale au réseau que vous détenez ce fichier (sans en révéler le contenu). C'est pourquoi ce n'est pas activé d'office.":
        "Seeding helps others download faster, but tells the network you hold this file (without revealing its content). That is why it is not on by default.",
    "Préparation du partage…": "Preparing the share…", "Partage impossible : {0}": "Cannot share: {0}",
    "Lien refusé : {0}": "Link refused: {0}",

    # ------------------------------------------------------------ données
    "Archiver": "Archive", "Vider la corbeille": "Empty the recycle bin", "Effacer maintenant": "Erase now",
    "Je comprends que l'effacement définitif est irréversible.":
        "I understand that permanent erasure cannot be undone.",
    "Inclure les fichiers reçus": "Include received files", "Fichier de sauvegarde": "Backup file",
    "Choisissez où écrire la sauvegarde.": "Choose where to write the backup.",
    "Chiffrer avec ma phrase secrète NKUL": "Encrypt with my NKUL passphrase",
    "Chiffrer avec une autre phrase :": "Encrypt with another passphrase:",
    "Sauvegarde NKUL (*.nkulsave)": "NKUL backup (*.nkulsave)",
    "Sauvegarde NKUL (*.nkulsave);;Tous les fichiers (*)": "NKUL backup (*.nkulsave);;All files (*)",
    "Sauvegarde en cours…": "Backing up…", "Sauvegarde à restaurer": "Backup to restore",
    "Vérifier la sauvegarde": "Check the backup", "fichier .nkulsave": ".nkulsave file",
    "phrase de la sauvegarde": "backup passphrase",
    "phrase de la sauvegarde (ou votre phrase secrète NKUL)": "backup passphrase (or your NKUL passphrase)",

    # ------------------------------------------------------------ catalogue, console
    "Toutes les commandes du noyau. Tapez /help pour la liste.": "All kernel commands. Type /help for the list.",
    "Rechercher une commande ou un mot-clé…": "Search for a command or keyword…",
    "Choisissez une commande": "Choose a command", "arguments éventuels": "optional arguments",
    "Exécuter": "Run", "{0} commande(s) affichée(s) sur {1}": "{0} of {1} command(s) shown",
    "Les {0} capacités du nœud. Choisissez-en une pour voir ce qu'elle fait et la lancer.":
        "The node's {0} capabilities. Pick one to see what it does and run it.",
    "Commande destructive : elle exige --confirm dans les arguments, et son effet est irréversible.":
        "Destructive command: it requires --confirm in the arguments, and its effect is irreversible.",
    "Exemple : {0}": "Example: {0}", "Actualiser": "Refresh",
    "Toutes les capacités du nœud, avec leur aide": "All of the node's capabilities, with their help",
    "Messages différés": "Deferred messages",

    # ------------------------------------------------------------ à propos, aide
    "Le tambour qui parle": "The talking drum", "Version {0} · protocole {1}": "Version {0} · protocol {1}",
    "Licence MIT — anciennement PyP2PChat, puis FreeTrade": "MIT licence — formerly PyP2PChat, then FreeTrade",
    "Le nkul est le tambour à fente des Beti et des Ekang, au Cameroun. Taillé dans un tronc évidé, il produit deux tons dont la résonance porte d'un village à l'autre. Il servait de moyen de télécommunication bien avant le téléphone.\n\nUn trait de son usage a donné son nom à ce logiciel : les messages n'étaient émis, décodés et relayés que par les initiés. Relais successifs, déchiffrement réservé aux détenteurs d'une clé — c'est la description de ce que fait cette application.":
        "The nkul is the slit drum of the Beti and Ekang peoples of Cameroon. Carved from a hollowed trunk, it produces two tones whose resonance carries from one village to the next. It was a means of telecommunication long before the telephone.\n\nOne feature of its use gave this software its name: messages were sent, decoded and relayed only by the initiated. Successive relays, decryption reserved for the holders of a key — that is a description of what this application does.",
    "Premiers pas": "Getting started", "Vérifier un correspondant": "Verifying a contact",
    "Fichiers": "Files", "Confidentialité": "Privacy", "Commandes": "Commands",

    # ------------------------------------------------------------ réglages
    "Les modifications prennent effet immédiatement, sauf mention contraire.":
        "Changes take effect immediately unless stated otherwise.",
    "Identité": "Identity", "Réseau": "Network", "Sécurité": "Security", "Appels": "Calls",
    "Notifications": "Notifications", "Données": "Data", "Enregistrer": "Save",
    "Port de communication": "Communication port",
    "Le port par lequel vos correspondants vous joignent. À changer seulement s'il est déjà occupé sur votre machine.":
        "The port your contacts reach you on. Only change it if it is already in use on your computer.",
    "Prend effet au prochain démarrage.": "Takes effect at next start.",
    "Annuaire distribué": "Distributed directory",
    "Permet de retrouver un correspondant hors de votre réseau local, à partir de son identifiant. Sans lui, seuls les correspondants du même réseau sont joignables.":
        "Lets you find a contact outside your local network from their ID. Without it, only contacts on the same network can be reached.",
    "Ralentit la recherche de correspondants.": "Slows down the search for contacts.",
    "Activer le stockage distribué": "Enable distributed storage",
    "Permet de laisser un message à un correspondant hors ligne. Exige un logiciel IPFS installé sur votre machine ; sans lui, les messages sont conservés localement et repartent au retour du correspondant.":
        "Lets you leave a message for an offline contact. Requires IPFS software installed on your computer; without it, messages are kept locally and leave when the contact is back.",
    "Réseau Tor": "Tor network", "Faire passer mes communications par Tor": "Route my communications through Tor",
    "Masque votre adresse réseau à vos correspondants et aux observateurs. Exige le logiciel Tor installé et démarré sur votre machine.":
        "Hides your network address from your contacts and observers. Requires Tor installed and running on your computer.",
    "Tor désactivé : le transport direct est rétabli.": "Tor disabled: direct transport restored.",
    "Visibilité sur le réseau local": "Visibility on the local network",
    "Me signaler et voir les autres": "Announce myself and see others",
    "Voir les autres sans me signaler": "See others without announcing myself",
    "Ne rien chercher sur le réseau local": "Do not search the local network",
    "Me signaler sur le réseau local": "Announce myself on the local network",
    "Sur un réseau de confiance — votre domicile, votre bureau — vous signaler permet aux autres de vous trouver sans rien saisir. Sur un réseau partagé, cela vous rend visible de tous les autres utilisateurs.":
        "On a trusted network — your home, your office — announcing yourself lets others find you without typing anything. On a shared network, it makes you visible to every other user.",
    "Vous vous signalez sur le réseau local.": "You are announcing yourself on the local network.",
    "Vous n'êtes plus visible sur le réseau local ; vous voyez toujours les autres.":
        "You are no longer visible on the local network; you still see others.",
    "Acheminement indirect": "Indirect routing",
    "Acheminement indirect optionnel, et réseau Tor": "Optional indirect routing, and the Tor network",
    "Faire transiter mes messages par d'autres correspondants": "Route my messages through other contacts",
    "Vos messages passent par plusieurs correspondants avant d'arriver. Aucun d'eux ne peut les lire, et le destinataire n'apprend pas votre adresse.":
        "Your messages pass through several contacts before arriving. None of them can read them, and the recipient does not learn your address.",
    "Exige au moins autant de correspondants vérifiés que d'étapes. Ralentit l'envoi et consomme davantage de données.":
        "Requires at least as many verified contacts as hops. Slows sending and uses more data.",
    "Nombre d'étapes": "Number of hops",
    "Plus il y a d'étapes, moins il est possible de remonter jusqu'à vous — et plus l'envoi est lent. Trois est un bon équilibre.":
        "The more hops, the harder it is to trace back to you — and the slower sending is. Three is a good balance.",
    "Une seule étape ne protège que du destinataire : le correspondant intermédiaire voit tout.":
        "A single hop only protects you from the recipient: the intermediate contact sees everything.",
    "Rendre service au réseau": "Help the network", "Ne servir de relais à personne": "Relay for nobody",
    "Servir de relais à mes contacts": "Relay for my contacts", "Servir de relais à tout le monde": "Relay for everyone",
    "Accepter de relayer les messages des autres renforce la protection de tous, y compris la vôtre : plus il y a de relais, plus il est difficile de suivre un message.":
        "Agreeing to relay other people's messages strengthens everyone's protection, yours included: the more relays, the harder a message is to follow.",
    "« Tout le monde » ouvre votre connexion à des inconnus.": "“Everyone” opens your connection to strangers.",
    "Trafic de couverture": "Cover traffic", "Émettre en permanence, même sans rien envoyer":
        "Transmit constantly, even when sending nothing",
    "Sans cela, le simple fait que vous émettiez révèle que vous communiquez. Avec, un observateur ne distingue plus les moments où vous parlez de ceux où vous vous taisez.":
        "Without it, the mere fact that you transmit reveals that you are communicating. With it, an observer can no longer tell when you are talking from when you are silent.",
    "Consomme des données en continu.": "Uses data continuously.",
    "Verrouiller après inactivité": "Lock after inactivity",
    "Au-delà de ce délai sans action de votre part, l'application se verrouille et redemande votre phrase secrète. Le réseau continue de fonctionner pendant ce temps.":
        "After this delay without any action from you, the application locks and asks for your passphrase again. The network keeps working meanwhile.",
    "Effacement après échecs répétés": "Erase after repeated failures",
    "Au-delà de ce nombre de saisies erronées, l'application efface définitivement vos conversations, vos groupes et votre journal.":
        "Beyond this number of wrong entries, the application permanently erases your conversations, your groups and your log.",
    "À n'activer qu'en connaissance de cause : une suite d'erreurs de frappe suffit à tout détruire, sans confirmation.":
        "Only enable this knowingly: a run of typing mistakes is enough to destroy everything, without confirmation.",
    "Effort exigé à l'envoi": "Effort required to send",
    "Chaque message envoyé demande un petit calcul. Cela ne se sent pas à l'usage normal, mais rend l'envoi massif impraticable pour qui voudrait vous inonder.":
        "Every message sent requires a small computation. It is not noticeable in normal use, but makes mass sending impractical for anyone who would flood you.",
    "Zéro supprime cette protection. Au-delà de cinq, l'envoi devient perceptiblement lent.":
        "Zero removes this protection. Above five, sending becomes noticeably slow.",
    "Second facteur": "Second factor", "Demander aussi un code à usage unique": "Also ask for a one-time code",
    "Ajoute un code à six chiffres, fourni par une application d'authentification sur votre téléphone.":
        "Adds a six-digit code provided by an authenticator app on your phone.",
    "Si vous perdez ce téléphone et le secret, il faudra supprimer le fichier access.json à la main.":
        "If you lose this phone and the secret, you will have to delete the access.json file by hand.",
    "Second facteur activé — le secret est affiché ci-dessous, saisissez-le dans votre application d'authentification :\n{0}":
        "Second factor enabled — the secret is shown below, enter it in your authenticator app:\n{0}",
    "Annulation d'écho": "Echo cancellation", "Supprimer l'écho": "Remove echo",
    "Empêche votre correspondant de s'entendre dans votre haut-parleur. Indispensable sans casque ; inutile, mais sans inconvénient, avec un casque.":
        "Stops your contact hearing themselves through your speaker. Essential without a headset; unnecessary, but harmless, with one.",
    "Réduction de bruit": "Noise reduction", "Atténuer les bruits de fond": "Reduce background noise",
    "Ventilateur, climatiseur, circulation : le bruit continu est atténué, la voix est préservée. Désactivez-la pour transmettre de la musique.":
        "Fan, air conditioner, traffic: steady noise is reduced, the voice is preserved. Turn it off to transmit music.",
    "Gain automatique": "Automatic gain", "Régler le volume de ma voix automatiquement": "Adjust my voice level automatically",
    "Vous êtes entendu au même niveau, que vous parliez loin du micro ou que vous haussiez le ton.":
        "You are heard at the same level whether you speak far from the mic or raise your voice.",
    "Résolution maximale": "Maximum resolution", "1080p — Full HD": "1080p — Full HD", "720p — HD": "720p — HD",
    "360p — économe": "360p — data saver",
    "La résolution s'adapte d'elle-même au réseau et à la puissance de l'ordinateur, sans jamais dépasser ce plafond. Un plafond bas économise les données mobiles.":
        "The resolution adapts by itself to the network and the computer's power, never exceeding this ceiling. A low ceiling saves mobile data.",
    "Codec vidéo": "Video codec", "Automatique (VP9 de préférence)": "Automatic (VP9 preferred)",
    "H.264 — le plus léger": "H.264 — the lightest",
    "Employé si votre correspondant le connaît aussi. H.264 ménage un ordinateur ancien.":
        "Used if your contact supports it too. H.264 spares an older computer.",
    "Lumière et netteté": "Light and sharpness", "Éclaircir l'image sombre et l'affiner": "Brighten and sharpen a dark picture",
    "Dans une pièce sombre ou à contre-jour, votre visage est éclairci ; aux petites résolutions, l'image est légèrement affinée.":
        "In a dark room or against the light, your face is brightened; at small resolutions, the picture is slightly sharpened.",
    "Sonnerie d'appel audio": "Voice call ringtone", "Sonnerie d'appel vidéo": "Video call ringtone",
    "Son de message": "Message sound", "Son d'appel manqué": "Missed call sound",
    "Balafon, trois notes montantes, en boucle.": "Balafon, three rising notes, looping.",
    "Balafon plus aigu : on distingue un appel vidéo sans regarder.":
        "Higher balafon: you can tell a video call without looking.",
    "Deux notes brèves.": "Two short notes.", "Trois notes descendantes.": "Three falling notes.",
    "Balafon (par défaut)": "Balafon (default)", "Fichier personnel…": "Own file…", "Aucun son": "No sound",
    "Chemin d'un fichier wav, mp3, ogg…": "Path of a wav, mp3, ogg… file", "Choisir un son": "Choose a sound",
    "Sons (*.wav *.mp3 *.ogg *.opus *.flac *.m4a)": "Sounds (*.wav *.mp3 *.ogg *.opus *.flac *.m4a)",
    "Volume des sons": "Sound volume",
    "Volume des sonneries et des sons de NKUL, indépendant de celui des appels.":
        "Volume of NKUL's ringtones and sounds, independent of call volume.",
    "Silence": "Silence",
    "Ni son ni fenêtre surgissante ; les appels s'affichent sans sonner. Les alertes de sécurité passent toujours.":
        "No sound and no pop-ups; calls show without ringing. Security alerts always come through.",
    "Accusés de lecture": "Read receipts", "Envoyer les accusés de lecture": "Send read receipts",
    "Vos correspondants voient ✓✓ quand vous avez lu leurs messages. Désactivé, ils ne voient que la remise (✓).":
        "Your contacts see ✓✓ when you have read their messages. When off, they only see delivery (✓).",
    "Durée de sonnerie": "Ring duration",
    "Un appel sans réponse cesse de sonner après ce délai et devient un appel manqué.":
        "An unanswered call stops ringing after this delay and becomes a missed call.",
    "Durée de la corbeille": "Recycle bin retention",
    "Un correspondant supprimé reste restaurable pendant ce délai, puis tout ce qui le concerne est effacé définitivement.":
        "A deleted contact can be restored during this delay, then everything about them is permanently erased.",
    "Nettoyage": "Clean-up", "Nettoyer automatiquement les données orphelines": "Automatically clean up orphaned data",
    "Toutes les six heures : messages, fichiers et appels dont le correspondant n'existe plus sont effacés.":
        "Every six hours: messages, files and calls whose contact no longer exists are erased.",
    "Sauvegarde automatique": "Automatic backup",
    "Chiffrée par votre phrase secrète ; les trois plus récentes sont gardées. Dossier : {0}":
        "Encrypted with your passphrase; the three most recent are kept. Folder: {0}",
    "Dossier des sauvegardes": "Backup folder",
    "Un dossier sur une clé USB ou un disque externe protège aussi contre la perte de l'ordinateur.":
        "A folder on a USB stick or an external drive also protects against losing the computer.",
    "Horodatage": "Timestamps", "Afficher l'heure des messages": "Show message times",
    "Affiche l'heure de chaque message dans la conversation.": "Shows the time of each message in the conversation.",
    "Mémoire de la console": "Console memory",
    "Nombre de lignes conservées dans l'onglet Console avant que les plus anciennes ne soient oubliées.":
        "Number of lines kept in the Console tab before the oldest are forgotten.",
    "Thème de couleurs": "Colour theme", "Automatique — suit le système": "Automatic — follows the system",
    "Taille du texte": "Text size", "Langue de l'interface": "Interface language",
    "Correcteur d'orthographe": "Spell checker", "Souligner les fautes pendant la frappe":
        "Underline mistakes while typing", "Langues du correcteur": "Spell checker languages",
    "Clair — pétrole": "Light — petrol", "Sombre — nuit": "Dark — night", "Contraste élevé": "High contrast",
    "La palette d'origine : gris-vert froid, pétrole pour l'action.":
        "The original palette: cool grey-green, petrol for actions.",
    "Le même dessin en sombre, pour le soir et les écrans OLED.": "The same design in dark, for evenings and OLED screens.",
    "Or et noir des pagnes kente ; la barre d'identité est noire, l'empreinte dorée.":
        "Gold and black of kente cloth; the identity bar is black, the fingerprint golden.",
    "Velours noir et broderies orange du toghu des Grassfields camerounais.":
        "Black velvet and orange embroidery of the toghu of the Cameroonian Grassfields.",
    "Indigo profond et motifs blancs du ndop de l'Ouest camerounais.":
        "Deep indigo and white patterns of the ndop of West Cameroon.",
    "Terre, ocre et brun sombre des toiles de boue du Mali.": "Earth, ochre and dark brown of Malian mud cloth.",
    "Noir, blanc et cyan : contraste maximal pour une vue faible ou en plein soleil.":
        "Black, white and cyan: maximum contrast for low vision or bright sunlight.",
    "Votre nom": "Your name",
    "Identité, réseau, confidentialité, sécurité": "Identity, network, privacy, security",
    "Réseau, sécurité, anonymat, transferts": "Network, security, anonymity, transfers",

    # ------------------------------------------------------------ divers
    "NKUL": "NKUL", "Chargement…": "Loading…", "Ouvrir": "Open", "Ouvrir la conversation": "Open conversation",
    "Tout charger": "Load all", "Messages précédents": "Earlier messages",
    "Charger les messages précédents": "Load earlier messages",
    # ------------------------------------------------------------ compléments (relevé de couverture)
    "approuvé": "approved", "authentifié": "authenticated", "découvert": "discovered",
    "hors-ligne": "offline", "bloqué": "blocked", "connecté": "connected",
    "Empreinte vérifiée hors bande": "Fingerprint verified out of band",
    "Clé prouvée, empreinte non vérifiée": "Key proven, fingerprint not verified",
    "Aucune preuve encore échangée": "No proof exchanged yet",
    "Injoignable pour le moment": "Unreachable for now", "Trames rejetées d'emblée": "Frames rejected outright",
    "connecté — session ouverte": "connected — session open",
    "authentifié — prêt à recevoir": "authenticated — ready to receive",
    "pas encore authentifié": "not authenticated yet",
    "adresse inconnue — utilisez Chercher, ou sa carte": "unknown address — use Search, or their card",
    "bloqué — ses messages sont rejetés": "blocked — their messages are rejected",
    "{0} · empreinte vérifiée": "{0} · fingerprint verified",
    "transport {0}": "transport {0}", "dht amorcé": "dht bootstrapped", "dht en écoute": "dht listening",
    "dht inactif": "dht off", "ipfs absent": "ipfs missing", "tor actif": "tor on",
    "tor indisponible": "tor unavailable", "tor inactif": "tor off", "Trafic routé par Tor": "Traffic routed through Tor",
    "Annuaire distribué : résolution des pairs au-delà du réseau local":
        "Distributed directory: finding peers beyond the local network",
    "Stockage distribué : messages différés et transfert de fichiers":
        "Distributed storage: deferred messages and file transfer",
    "Routage anonyme désactivé": "Anonymous routing off",
    "Tor est demandé mais n'a pas pu être activé — voir Configuration › Réglages › Réseau":
        "Tor is requested but could not be enabled — see Configuration › Settings › Network",
    "Quiconque aura le lien pourra le télécharger": "Anyone with the link will be able to download it",
    "L'identifiant est la clé publique de votre correspondant : demandez-la lui directement. Sur un réseau sans annuaire, précisez aussi son adresse pour pouvoir le joindre.":
        "The ID is your contact's public key: ask them for it directly. On a network without a directory, also give their address so you can reach them.",
    "Choisissez l'image reçue, ou collez le texte de la carte. La signature sera vérifiée.":
        "Choose the picture you received, or paste the card's text. The signature will be checked.",
    "Les correspondants supprimés restent ici {0} jour(s), puis sont effacés définitivement.":
        "Deleted contacts stay here {0} day(s), then are permanently erased.",
    "Un groupe NKUL n'a pas d'administrateur. Ce qui décide de l'appartenance est un secret partagé — le totem. Quiconque le détient peut lire les échanges ; le groupe survit à la disparition de celui qui l'a créé.":
        "A NKUL group has no administrator. Membership is decided by a shared secret — the totem. Anyone who holds it can read the exchanges; the group outlives the disappearance of whoever created it.",
    "Transmettez le totem de vive voix — appel, rencontre. Ne l'envoyez jamais par NKUL : le groupe ne protégerait plus rien.":
        "Pass the totem on by voice — a call, a meeting. Never send it through NKUL: the group would no longer protect anything.",
    "Nom du groupe": "Group name", "Nœud verrouillé": "Node locked", "Phrase secrète": "Passphrase",
    "Le réseau reste actif et les messages continuent d'arriver ; ils ne seront affichés qu'après déverrouillage.":
        "The network stays active and messages keep arriving; they will only be shown after unlocking.",
    "Un groupe n'a pas d'administrateur. L'appartenance tient à un secret partagé — le totem — que vous transmettez de vive voix. Ne l'envoyez jamais par NKUL : il perdrait tout intérêt.":
        "A group has no administrator. Membership rests on a shared secret — the totem — that you pass on by voice. Never send it through NKUL: it would become pointless.",
    "« {0} » ({1}) est partagé.": "“{0}” ({1}) is shared.",
    "Quiconque possède ce lien peut télécharger le fichier, depuis votre nœud et depuis tous ceux qui l'ont déjà et ont accepté d'en être source. Le contenu reste chiffré pour qui n'a pas le lien.\n\nVotre nœud en reste la source tant qu'il tourne.":
        "Anyone who has this link can download the file, from your node and from all those who already have it and agreed to seed it. The content stays encrypted for anyone without the link.\n\nYour node remains its source as long as it runs.",
    "Créer une identité": "Create an identity", "Ouvrir le nœud": "Open the node",
    "Une paire de clés va être générée sur cette machine. Cette phrase protège la clé privée et l'historique des conversations. Elle n'est stockée nulle part : si vous l'oubliez, tout est définitivement perdu.":
        "A key pair will be generated on this computer. This passphrase protects the private key and the conversation history. It is stored nowhere: if you forget it, everything is lost for good.",
    "Répertoire de données : {0}": "Data folder: {0}",
    "Saisissez le totem que l'on vous a communiqué de vive voix. Invitations reçues : {0}":
        "Enter the totem that was given to you by voice. Invitations received: {0}",
    "Saisissez le totem que l'on vous a communiqué de vive voix.": "Enter the totem that was given to you by voice.",
    "La sauvegarde remplace l'état actuel de ce nœud. L'état actuel n'est pas perdu : il est mis de côté dans un dossier à part. NKUL se fermera ; relancez-le ensuite.":
        "The backup replaces this node's current state. The current state is not lost: it is set aside in a separate folder. NKUL will close; start it again afterwards.",
    "Durée ............. {0}:{1}": "Duration .......... {0}:{1}",
    "Paquets ........... {0} émis, {1} reçus": "Packets ........... {0} sent, {1} received",
    "Volume ............ {0} Kio émis, {1} Kio reçus": "Volume ............ {0} KiB sent, {1} KiB received",
    "Perte constatée ... {0} %": "Measured loss ..... {0} %",
    "La sauvegarde contient votre identité, vos correspondants, vos messages et vos réglages. Elle est entièrement chiffrée : sans la phrase, elle ne révèle rien.":
        "The backup contains your identity, your contacts, your messages and your settings. It is fully encrypted: without the passphrase, it reveals nothing.",
    "Vérifier l'identité de {0}": "Verify {0}'s identity",
    "Appelez cette personne, ou rencontrez-la. Lisez-lui le code ci-dessous et demandez-lui ce qu'elle voit de son côté. Ce code dépend de vos deux clés : un tiers qui se serait interposé ne peut pas vous en faire afficher un identique.":
        "Call this person, or meet them. Read them the code below and ask what they see on their side. This code depends on both your keys: a third party who got in between cannot make you both display the same one.",
    "Supprimer {0} de vos correspondants": "Remove {0} from your contacts",
    "Données concernées : {0}.": "Data concerned: {0}.",
    "{0} message(s) échangé(s)": "{0} message(s) exchanged",
    "{0} octets": "{0} bytes", "{0} Ko": "{0} KB", "{0} Mo": "{0} MB", "{0} Go": "{0} GB",
    "Ses {0} message(s) dans des groupes restent dans l'historique de ces groupes : ils appartiennent au groupe.":
        "Their {0} message(s) in groups stay in those groups' history: they belong to the group.",
    "Mettre à la corbeille — restaurable pendant {0} jour(s)": "Move to the recycle bin — restorable for {0} day(s)",
    "Il disparaît de la liste et ne peut plus vous écrire. Passé ce délai, tout est effacé définitivement.":
        "They disappear from the list and can no longer write to you. After this delay, everything is permanently erased.",
    "Archiver — masquer sans rien effacer": "Archive — hide without erasing anything",
    "Il disparaît de la liste ; tout est conservé. S'il vous écrit, il revient.":
        "They disappear from the list; everything is kept. If they write to you, they come back.",
    "Effacer définitivement, maintenant": "Erase permanently, now",
    "Messages, fichiers reçus, appels, clés : tout est détruit, sans retour possible, y compris dans vos sauvegardes futures restaurées.":
        "Messages, received files, calls, keys: everything is destroyed, irreversibly, including in your future restored backups.",
    "Mettre à la corbeille": "Move to recycle bin", "Effacer définitivement": "Erase permanently",
    "Joint au groupe : {0} ({1}), proposé à {2}.": "Attached to the group: {0} ({1}), offered to {2}.",
    "NKUL — {0}": "NKUL — {0}",
    "Vous avez réglé la conversation : {0}.": "You set the conversation to: {0}.",
    "{0} a réglé la conversation : {1}.": "{0} set the conversation to: {1}.",
    "messages éphémères : {0}": "disappearing messages: {0}", "désactivés": "off",
    "Appel {0} — {1}": "Call {0} — {1}", "terminé": "ended", "manqué": "missed",
    "sans réponse": "no answer", "refusé": "declined", "occupé": "busy",
    "non authentifié": "not authenticated",
    "vidéo": "video", "audio": "audio", "sortant": "outgoing", "entrant": "incoming",
    "Appel {0} {1} à {2} · {3}": "{1} {0} call at {2} · {3}",
    "Appel {0} manqué de {1} à {2}": "Missed {0} call from {1} at {2}",
    "Appel {0} à {1} · {2}": "{0} call at {1} · {2}",
    "Appel {0} de {1} à {2} · {3}": "{0} call from {1} at {2} · {3}",
    "Couleurs inspirées des étoffes d'Afrique centrale et de l'Ouest, toutes vérifiées pour la lisibilité. L'aperçu est immédiat.":
        "Colours inspired by Central and West African cloth, all checked for readability. The preview is immediate.",
    "Agrandit tous les textes de NKUL, sans redémarrer.": "Enlarges all of NKUL's text, without restarting.",
    "Menus, boutons, réglages et aide. Les réponses de la console restent en français.":
        "Menus, buttons, settings and help. Console replies stay in French.",
    "Hors ligne : rien de ce que vous tapez ne quitte votre machine. Clic droit sur un mot souligné : suggestions.":
        "Offline: nothing you type leaves your computer. Right-click an underlined word for suggestions.",
    "Un mot est accepté s'il figure dans l'une des langues cochées.": "A word is accepted if it is in any of the ticked languages.",
    "Votre système est actuellement en mode {0}.": "Your system is currently in {0} mode.",
    "sombre": "dark", "clair": "light", "Apparence": "Appearance",
    "Automatique": "Automatic", "Agrandir le texte": "Larger text", "Réduire le texte": "Smaller text",
    "Taille normale": "Normal size", "Taille du texte : {0} %": "Text size: {0} %", "Quitter": "Quit",
    "Image, PDF, son, vidéo ou texte, dans le lecteur intégré": "Picture, PDF, sound, video or text, in the built-in viewer",
    "Ouvrir un fichier": "Open a file", "Messages éphémères": "Disappearing messages",
    "Rechercher dans cette conversation": "Search this conversation", "Lecture ou pause": "Play or pause",
    "Charger les messages précédents": "Load earlier messages", "Kente": "Kente", "Toghu": "Toghu", "Ndop": "Ndop", "Bogolan": "Bogolan",
    # ------------------------------------------------------------ lot 6 (17.7)
    "30 derniers jours": "Last 30 days", "7 derniers jours": "Last 7 days", "90 derniers jours": "Last 90 days",
    "Activer le Bluetooth": "Turn on Bluetooth", "Activité": "Activity",
    "Actuellement : aucun relais n'a accepté — votre adresse reste visible.":
        "Currently: no relay has accepted — your address remains visible.",
    "Actuellement : cachée, par {0}.": "Currently: hidden, by {0}.",
    "Adresse Bluetooth de ce correspondant, pour lui écrire sans Internet":
        "This contact's Bluetooth address, to write to them without the Internet",
    "Adresse Bluetooth de {0} (ex. AA:BB:CC:DD:EE:FF) :\nElle figure dans les réglages Bluetooth de son appareil.":
        "Bluetooth address of {0} (e.g. AA:BB:CC:DD:EE:FF):\nIt is shown in their device's Bluetooth settings.",
    "Adresse Bluetooth invalide : six paires de chiffres hexadécimaux.":
        "Invalid Bluetooth address: six pairs of hexadecimal digits.",
    "Adresse cachée": "Hidden address", "Adresse cachée (relais)…": "Hidden address (relay)…",
    "Adresse cachée : l'appel passe par votre relais ({0}). Votre correspondant ne verra pas votre adresse réseau.":
        "Hidden address: the call goes through your relay ({0}). Your contact will not see your network address.",
    "Adresse cachée : l'appel passera par un relais, votre correspondant ne verra pas votre adresse réseau.":
        "Hidden address: the call will go through a relay; your contact will not see your network address.",
    "Adresse enregistrée. Activez le Bluetooth : Réglages › Réseau.":
        "Address saved. Turn on Bluetooth: Settings › Network.",
    "Alertes seulement": "Alerts only",
    "Authentifications, refus, déverrouillages — trente jours": "Authentications, refusals, unlocks — thirty days",
    "Authentifications, refus, déverrouillages, relais, trames rejetées. Les adresses sont chiffrées dans la base ; trente jours sont gardés.":
        "Authentications, refusals, unlocks, relays, rejected frames. Addresses are encrypted in the database; thirty days are kept.",
    "Avertissements et alertes": "Warnings and alerts", "Bluetooth": "Bluetooth",
    "Bluetooth et maillage…": "Bluetooth and mesh…",
    "Radio LoRa (Meshtastic)…": "LoRa radio (Meshtastic)…",
    "Textes courts à plusieurs kilomètres, sans réseau": "Short texts over several kilometres, no network",
    "Wi-Fi sans routeur…": "Wi-Fi without a router…", "Wi-Fi sans routeur": "Wi-Fi without a router",
    "Ouvrir un réseau Wi-Fi depuis ce poste, ou rejoindre celui d'un autre":
        "Open a Wi-Fi network from this computer, or join another one's",
    "Radio LoRa": "LoRa radio", "Port :": "Port:", "Détecter": "Detect",
    "Utiliser une radio Meshtastic branchée en USB": "Use a Meshtastic radio plugged in over USB",
    "Automatique (une seule radio branchée)": "Automatic (a single radio plugged in)",
    "M'annoncer sur la radio (les NKUL alentour me découvrent)":
        "Announce me on the radio (nearby NKUL nodes discover me)",
    "Ouvrir ou rejoindre un réseau…": "Open or join a network…",
    "Ce poste ouvre le réseau": "This computer opens the network",
    "Rejoindre le réseau d'un autre poste": "Join another computer's network",
    "Ouvrir le réseau": "Open the network", "Fermer le réseau": "Close the network",
    "Clé :": "Key:", "Fermer la fenêtre": "Close the window",
    "Aucun réseau ouvert par ce poste.": "No network opened by this computer.",
    "⚠  Votre micro ne capte presque rien : votre correspondant ne vous entend sans doute pas. NKUL cherche un micro qui capte — parlez normalement. Sinon : Réglages › Appels › « Trouver le micro qui capte ».":
        "⚠  Your microphone picks up almost nothing: your contact probably cannot hear you. NKUL is looking for a microphone that works — keep talking. Otherwise: Settings › Calls › “Find the microphone that works”.",
    "Ce système n'offre pas le Bluetooth à Python (macOS, ou Python trop ancien).":
        "This system does not offer Bluetooth to Python (macOS, or Python too old).",
    "Essayés en premier. Un petit serveur loué (VPS) fait un excellent relais : toujours allumé, et vous seul en avez les journaux.":
        "Tried first. A small rented server (VPS) makes an excellent relay: always on, and only you have its logs.",
    "Faire suivre les messages des autres, de proche en proche": "Pass other people's messages along, hop by hop",
    "Joignable par Bluetooth": "Reachable by Bluetooth", "Joignable par Bluetooth…": "Reachable by Bluetooth…",
    "Journal des accès": "Access log", "Journal des accès…": "Access log…",
    "Les autres sont ignorés sans réponse et consignés au journal des accès. En mode « vérifiés », un contact non vérifié peut seulement s'authentifier, le temps que vous compariez vos codes.":
        "Others are ignored without a reply and recorded in the access log. In “verified” mode, an unverified contact can only authenticate, while you compare your codes.",
    "Liste blanche : qui peut me joindre": "Whitelist: who can reach me", "Maillage": "Mesh",
    "Mes contacts seulement": "My contacts only", "Mes contacts vérifiés seulement": "My verified contacts only",
    "Messages et appels passent par un relais : vos correspondants ne voient que l'adresse du relais, jamais la vôtre. Le relais, lui, ne lit rien (tout est chiffré de bout en bout) mais voit qui parle à qui.":
        "Messages and calls go through a relay: your contacts only see the relay's address, never yours. The relay reads nothing (everything is end-to-end encrypted) but sees who talks to whom.",
    "Messages par jour": "Messages per day", "Messages, appels, fichiers, sécurité": "Messages, calls, files, security",
    "Ne servir de relais d'adresse à personne": "Relay addresses for nobody",
    "Pour écrire sans Internet à un voisin à portée (une dizaine de mètres). Ajoutez son adresse Bluetooth : clic droit sur le correspondant, ou « /bluetooth voisin <nom> <adresse> » dans la console.":
        "To write without the Internet to a neighbour within range (about ten metres). Add their Bluetooth address: right-click the contact, or “/bluetooth voisin <name> <address>” in the console.",
    "Relais de secours": "Fallback relay", "Servir de relais d'adresse": "Serve as an address relay",
    "Son et image restent chiffrés de bout en bout : le relais ne peut ni les écouter, ni les modifier.":
        "Sound and picture stay end-to-end encrypted: the relay can neither listen to nor alter them.",
    "Statistiques": "Statistics", "Statistiques…": "Statistics…",
    "Toujours passer par un relais": "Always go through a relay", "Tous les événements": "All events",
    "Tout correspondant authentifié": "Any authenticated contact",
    "Un correspondant vérifié, en ligne, qui accepte de servir de relais. Il connaîtra votre adresse : choisissez des proches.":
        "A verified, online contact who agrees to act as a relay. They will know your address: choose people close to you.",
    "Un message pour quelqu'un hors de portée passe de téléphone en ordinateur jusqu'à lui (cinq sauts au plus). Vous ne pouvez pas le lire : il est scellé pour son destinataire.":
        "A message for someone out of range passes from phone to computer until it reaches them (five hops at most). You cannot read it: it is sealed for its recipient.",
    "Vos messages écrits restent protégés comme d'habitude. Pour cacher votre adresse, configurez un relais (Réglages › Réseau).":
        "Your written messages stay protected as usual. To hide your address, set up a relay (Settings › Network).",
    "Vos proches peuvent cacher leur adresse derrière la vôtre. Leurs appels consomment alors votre connexion (jusqu'à 3 Mbit/s par appel vidéo).":
        "People close to you can hide their address behind yours. Their calls then use your connection (up to 3 Mbit/s per video call).",
    "Vos relais (serveur, VPS)": "Your relays (server, VPS)",
    "identifiant@hôte:port — une ligne par relais (affichée par « python relais.py » sur votre serveur)":
        "id@host:port — one line per relay (shown by “python relais.py” on your server)",
    "{0} joignable par Bluetooth.": "{0} reachable by Bluetooth.",
    "{0} événement(s) · {1} alerte(s)": "{0} event(s) · {1} alert(s)",
    "À défaut, un correspondant de confiance": "Otherwise, a trusted contact", "À mes contacts": "For my contacts",
    "À mes contacts vérifiés seulement": "For my verified contacts only",
    "À tout le monde (serveur dédié)": "For everyone (dedicated server)",
    "Images, PDF, sons, vidéos, textes (*.png *.jpg *.jpeg *.gif *.webp *.bmp *.pdf *.mp3 *.ogg *.opus *.wav *.flac *.m4a *.mp4 *.webm *.mkv *.mov *.txt *.md *.csv *.json);;Tous les fichiers (*)":
        "Pictures, PDFs, sounds, videos, texts (*.png *.jpg *.jpeg *.gif *.webp *.bmp *.pdf *.mp3 *.ogg *.opus *.wav *.flac *.m4a *.mp4 *.webm *.mkv *.mov *.txt *.md *.csv *.json);;All files (*)",
    "adresse cachée": "hidden address", "adresse visible": "visible address", "proximité {0}": "proximity {0}",
    "Les plus actifs : {0}": "Most active: {0}", "messages ({0} envoyés)": "messages ({0} sent)",
    "appels · {0} min · {1} manqués": "calls · {0} min · {1} missed", "fichiers · {0} Mo": "files · {0} MB",
    "trames rejetées (session)": "rejected frames (session)", "Aucun message sur la période.": "No messages in this period.",
    "Quand": "When", "Événement": "Event", "Correspondant": "Contact", "Adresse": "Address",
    "Actualiser": "Refresh",
    "Correspondants : {0} ({1} en ligne) · Journal : {2} événements, {3} alertes":
        "Contacts: {0} ({1} online) · Log: {2} events, {3} alerts",
    "Adresse : cachée par {0}": "Address: hidden by {0}", "Adresse : visible": "Address: visible",
    "Adresse cachée demandée, mais aucun relais n'a accepté. Réglages › Réseau › Vos relais.":
        "Hidden address requested, but no relay has accepted. Settings › Network › Your relays.",
    "Adresse cachée désactivée (Réglages › Réseau).": "Hidden address turned off (Settings › Network).",
    "Messages et appels passent par le relais {0} : vos correspondants ne voient pas votre adresse.":
        "Messages and calls go through the relay {0}: your contacts do not see your address.",
    "Voisins Bluetooth à portée : {0} · trames relayées : {1}": "Bluetooth neighbours in range: {0} · frames relayed: {1}",
    "Afficher ou masquer la liste": "Show or hide the list", "Pour les petits écrans": "For small screens",
    "Raccourcis clavier": "Keyboard shortcuts", "Raccourcis clavier…": "Keyboard shortcuts…",
    "Touches": "Keys", "Action": "Action", "Entrée": "Enter", "Envoyer le message": "Send the message",
    "Maj+Entrée": "Shift+Enter", "Aller à la ligne": "New line", "Emojis": "Emojis",
    "Clic droit sur un mot souligné": "Right-click an underlined word",
    "Suggestions d'orthographe": "Spelling suggestions",
    "Lecteur : zoom, ajuster, tourner": "Viewer: zoom, fit, rotate",
    "Page préc. / Page suiv.": "Page Up / Page Down", "Lecteur : page d'un PDF": "Viewer: PDF page",
    "Échap": "Esc", "Fermer une fenêtre": "Close a window",
    "Animations": "Animations", "Fondus et transitions": "Fades and transitions",
    "Désactivez-les si le mouvement vous gêne, ou sur un ordinateur lent.":
        "Turn them off if motion bothers you, or on a slow computer.",
    # ---------------------------------------------------------------- 17.8
    "Micro :": "Microphone:", "Micro": "Microphone", "Haut-parleur": "Speaker",
    "Par défaut du système": "System default", "Tester": "Test", "Arrêter": "Stop",
    "Spectre du micro": "Microphone spectrum",
    "Le micro ne capte presque rien. Choisissez un autre micro dans la liste, vérifiez qu'il n'est pas coupé, et sous Windows : Paramètres › Confidentialité › Microphone › autoriser les applications de bureau.":
        "The microphone picks up almost nothing. Choose another microphone in the list, check that it is not muted, and on Windows: Settings › Privacy › Microphone › allow desktop apps.",
    "Le micro des appels et des messages vocaux. « Tester » montre ce qu'il capte réellement, avant tout traitement : des barres qui bougent quand vous parlez. Rien ne bouge ? Choisissez-en un autre.":
        "The microphone for calls and voice messages. “Test” shows what it really picks up, before any processing: bars that move when you speak. Nothing moves? Choose another one.",
    "Où vous entendez vos correspondants et vos messages vocaux.": "Where you hear your contacts and your voice messages.",
    "NKUL s'est fermé brutalement": "NKUL closed unexpectedly", "Ouvrir le dossier": "Open the folder",
    "Pour écrire sans Internet à un voisin à portée (une dizaine de mètres).":
        "To write without Internet to a neighbour in range (about ten metres).",
    "Trouver seul les appareils NKUL appairés à ce système": "Find NKUL devices paired with this system automatically",
    "Rechercher maintenant": "Search now", "Appairer un appareil…": "Pair a device…",
    "Ouvre les réglages Bluetooth du système": "Opens the system Bluetooth settings",
    "Appareils à proximité": "Nearby devices", "Recherche en cours…": "Searching…",
    "Appairez d'abord l'appareil dans le système (une seule fois, avec son code de confirmation). NKUL essaie ensuite chaque appareil appairé : ceux qui font tourner NKUL se présentent par une signature vérifiée et apparaissent dans vos découvertes, comme sur le réseau local.":
        "First pair the device in the system (once, with its confirmation code). NKUL then tries each paired device: those running NKUL introduce themselves with a verified signature and appear in your discoveries, as on the local network.",
    "Cochez d'abord « Activer le Bluetooth » et enregistrez.": "First tick “Enable Bluetooth” and save.",
    "Ouvrez les réglages Bluetooth du système pour appairer l'appareil.": "Open the system Bluetooth settings to pair the device.",
    "{0} appareil(s) avec NKUL : {1}.": "{0} device(s) with NKUL: {1}.",
    "Appareil NKUL à proximité : {0}. Il figure dans vos découvertes ; vérifiez son identité avant de lui faire confiance.":
        "NKUL device nearby: {0}. It is in your discoveries; verify its identity before trusting it.",
    "Ce fichier ne contient pas d'image.": "This file contains no picture.",
    "Lecture impossible : {0}": "Cannot play: {0}",
    "{0} (annoncé)": "{0} (claimed)",
    # ---------------------------------------------------------------- 17.11
    "Le micro ne capte presque rien. « Trouver le micro qui capte » essaie chacun d'eux ; sinon choisissez-en un autre dans la liste, vérifiez qu'il n'est pas coupé, et sous Windows : Paramètres › Confidentialité › Microphone › autoriser les applications de bureau.":
        "The microphone picks up almost nothing. “Find the microphone that works” tries each one; otherwise choose another in the list, check that it is not muted, and on Windows: Settings › Privacy › Microphone › allow desktop apps.",
    "Trouver le micro qui capte": "Find the microphone that works",
    "Écoute de chaque micro… parlez": "Listening to each microphone… speak",
    "Écoute chaque micro un instant — parlez pendant la recherche.":
        "Listens to each microphone for a moment — speak during the search.",
    "Micro retenu : {0} ({1}), {2} dB.": "Microphone chosen: {0} ({1}), {2} dB.",
    "Aucun micro n'a pu être ouvert.": "No microphone could be opened.",
    "Aucun micro n'a rien capté. Vérifiez qu'un micro est branché et non coupé, et sous Windows : Paramètres › Confidentialité › Microphone › autoriser les applications de bureau.":
        "No microphone picked up anything. Check that one is plugged in and not muted, and on Windows: Settings › Privacy › Microphone › allow desktop apps.",
    "Durée enregistrée": "Recorded time",
    "⚠  Votre micro ne capte presque rien : votre correspondant ne vous entend sans doute pas. Réglages › Appels › « Trouver le micro qui capte ».":
        "⚠  Your microphone picks up almost nothing: your contact probably cannot hear you. Settings › Calls › “Find the microphone that works”.",
    "Raccrocher": "Hang up", "Laisser un message": "Leave a message", "Rappeler": "Call back",
    "Appel vers {0} : proposition remise à son poste, en attente de la sonnerie…":
        "Calling {0}: request delivered to their device, waiting for it to ring…",
    "Appel vers {0} : son poste n'a pas encore répondu, nouvel essai…":
        "Calling {0}: their device has not answered yet, trying again…",
    "Ça sonne chez {0}…": "Ringing at {0}…",
    "Appel vers {0} : son poste (version plus ancienne) ne dit pas s'il sonne. Patientez, ou laissez-lui un message.":
        "Calling {0}: their device (older version) does not say whether it rings. Wait, or leave a message.",
    "Parlez après le signal : {0} trouvera votre message dans la conversation.":
        "Speak after the tone: {0} will find your message in the conversation.",
    "{0} a essayé de vous joindre ({1} le {2} à {3}).": "{0} tried to reach you ({1} on {2} at {3}).",
    "appel vidéo": "video call", "appel": "call",
    "{0} est mis à l'écart : trop de messages illisibles ou suspects. Ses messages et ses appels sont ignorés. Reconnectez-vous à lui (Se connecter) pour lever la mise à l'écart.":
        "{0} has been set aside: too many unreadable or suspicious messages. Their messages and calls are ignored. Reconnect to them (Connect) to lift this.",
    "son poste ne répond pas — éteint, hors ligne ou bloqué": "their device does not answer — off, offline or blocked",
    "personne n'a décroché": "nobody picked up",
    "{0} n'a pas répondu ({1}).": "{0} did not answer ({1}).",
    "Appel impossible : {0}": "Cannot call: {0}",
    "✓ remis": "✓ delivered", "✓✓ écouté le {0}": "✓✓ listened on {0}", "✓✓ vu le {0}": "✓✓ seen on {0}",
    "● non écouté": "● not listened", "● non vu": "● not seen", "écouté": "listened", "vu": "seen",
    "Invitation remise à {0}. Chaque invité doit maintenant saisir le totem que vous lui aurez dicté.":
        "Invitation delivered to {0}. Each guest must now enter the totem you will have told them.",
    "Hors ligne pour l'instant : {0}. L'invitation est gardée et partira d'elle-même dès leur retour (pendant 7 jours) — vous serez prévenu.":
        "Offline for now: {0}. The invitation is kept and will go out by itself as soon as they are back (for 7 days) — you will be notified.",
    "{0} invitation(s) remise(s).": "{0} invitation(s) delivered.",
    "Invitation au groupe « {0} » remise à {1}, de retour en ligne.":
        "Invitation to the group “{0}” delivered to {1}, back online.",
    "Configuration modifiée hors de NKUL": "Configuration changed outside NKUL",
    "Réglage": "Setting", "Avant": "Before", "Maintenant": "Now",
    "Décider plus tard": "Decide later",
    "C'est moi : garder ces modifications": "It was me: keep these changes",
    "Ce n'est pas moi : tout remettre": "It wasn't me: restore everything",
    "Modifications de la configuration acceptées. Redémarrez NKUL pour que les réglages réseau s'appliquent.":
        "Configuration changes accepted. Restart NKUL for the network settings to apply.",
    "Configuration remise dans son dernier état connu.": "Configuration restored to its last known state.",
    "Messages récents": "Recent messages", "Messages récents…": "Recent messages…",
    "Tous les messages": "All messages", "Attention, alertes et erreurs": "Warnings, alerts and errors",
    "Erreurs seulement": "Errors only", "Quand": "When", "Niveau": "Level",
    "Information": "Information", "Attention": "Warning", "Alerte": "Alert", "Erreur": "Error",
    "Tout NKUL vous a signalé depuis son ouverture.": "Everything NKUL has told you since it opened.",
    "Vérification et extraction de la sauvegarde…": "Checking and extracting the backup…",
    "Restauration prête": "Restore ready",
    "Détails techniques": "Technical details", "Vue simple": "Simple view",
    "Tout va bien": "All is well", "À regarder": "Worth a look", "À corriger": "To fix",
    "✓  Tout va bien.": "✓  All is well.",
    "⚠  Tout fonctionne ; {0} point(s) méritent un coup d'œil.": "⚠  Everything works; {0} point(s) are worth a look.",
    "✖  {0} point(s) à corriger, {1} à regarder.": "✖  {0} point(s) to fix, {1} worth a look.",
    "Suis-je relié à quelqu'un ?": "Am I connected to anyone?",
    "Pas encore de correspondant": "No contact yet",
    "Oui — {0} correspondant(s) en ligne sur {1}": "Yes — {0} contact(s) online out of {1}",
    "Aucun de vos {0} correspondants n'est en ligne": "None of your {0} contacts is online",
    "Mon adresse Internet est-elle cachée ?": "Is my Internet address hidden?",
    "Oui, derrière {0}": "Yes, behind {0}", "Pas pour l'instant": "Not for now",
    "Non (choix des réglages)": "No (settings choice)",
    "Mes messages sont-ils protégés ?": "Are my messages protected?",
    "Oui, chiffrés de bout en bout": "Yes, end-to-end encrypted",
    "Quelqu'un essaie-t-il de m'embêter ?": "Is someone trying to bother me?",
    "Rien de suspect": "Nothing suspicious",
    "{0} correspondant(s) mis à l'écart": "{0} contact(s) set aside",
    "{0} trame(s) suspecte(s) écartée(s)": "{0} suspicious frame(s) discarded",
    "Mes réglages ont-ils été trafiqués ?": "Have my settings been tampered with?",
    "Non": "No",
    "Quelqu'un peut-il ouvrir NKUL à ma place ?": "Can someone open NKUL in my place?",
    "Pas de verrouillage auto": "No automatic lock",
    "Peut-on savoir avec qui je parle ?": "Can anyone tell who I talk to?",
    "Non : routage anonyme actif": "No: anonymous routing on", "Non : Tor actif": "No: Tor on",
    "Le contenu est secret, pas les échanges": "The content is secret, not the exchanges",
    "Des fichiers sont-ils en route ?": "Are files on their way?",
    "{0} transfert(s) en cours": "{0} transfer(s) in progress",
    # ---------------------------------------------------------------- 17.12
    "Vos messages : {0}.": "Your messages: {0}.",
    "Messages de {0} : {1}.": "Messages from {0}: {1}.",
    "Messages de {0} : {1}. Vos propres messages gardent votre réglage.":
        "Messages from {0}: {1}. Your own messages keep your setting.",
    "Vos messages à {0} : {1}. Les siens suivent son propre réglage.":
        "Your messages to {0}: {1}. Theirs follow their own setting.",
    "Ouvrez d'abord une conversation ou un groupe.": "First open a conversation or a group.",
    "Non remis à : {0}": "Not delivered to: {0}",
    "Aucune image de {0}.": "No picture from {0}.",
    # ---------------------------------------------------------------- 17.16
    "Discussions": "Chats",
    "Joindre": "Attach",
    "Document": "Document", "Photos et vidéos": "Photos & videos", "Audio": "Audio",
    "Autre fichier": "Other file", "Message vocal": "Voice message", "Message vidéo": "Video message",
    "Plusieurs fichiers à la fois : Ctrl ou Maj + clic dans le sélecteur.":
        "Several files at once: Ctrl or Shift + click in the file picker.",
    "Joindre des fichiers": "Attach files",
    "Joindre des fichiers  (documents, photos et vidéos, audio… Le glisser-déposer fonctionne aussi)":
        "Attach files  (documents, photos and videos, audio… Drag and drop works too)",
    "Aucun fichier": "No file",
    "{0} fichier à envoyer": "{0} file to send", "{0} fichiers à envoyer": "{0} files to send",
    "Retirer": "Remove", "Retirer de l'envoi le fichier sélectionné": "Remove the selected file",
    "Ajouter d'autres…": "Add more…", "Envoyer les {0}": "Send all {0}",
    "Taille totale : {0} — chacun sera proposé au destinataire, qui l'accepte ou le refuse.":
        "Total size: {0} — each one is offered to the recipient, who accepts or declines it.",
    "Emojis  (Ctrl+E)": "Emojis  (Ctrl+E)",
    "Enregistrer un message vocal": "Record a voice message",
    "Enregistrer un message vidéo  (une minute au plus)": "Record a video message  (one minute at most)",
    "Envoyer  (Entrée)": "Send  (Enter)",
    "Ajouter au dictionnaire": "Add to dictionary", "Ignorer": "Ignore",
    "Ce mot ne sera plus souligné": "This word will no longer be underlined",
    "aucune suggestion": "no suggestion", "Compris": "Got it",
    "Correcteur d'orthographe indisponible : le paquet « pyspellchecker » n'est pas installé.":
        "Spell checker unavailable: the “pyspellchecker” package is not installed.",
    "Copier mon identifiant": "Copy my ID",
    "Ma carte  (une image à envoyer à vos correspondants)": "My card  (an image to send to your contacts)",
    "Verrouiller  (la phrase de passe sera redemandée)": "Lock  (the passphrase will be asked again)",
    "Sans nom — Configuration › Réglages": "No name — Configuration › Settings",
    "Chercher des correspondants sur le réseau local et dans l'annuaire distribué  (Ctrl+R)":
        "Search for contacts on the local network and in the distributed directory  (Ctrl+R)",
    "Ajouter un correspondant par son identifiant": "Add a contact by their ID",
    "Carte : charger la carte d'identité reçue d'un correspondant": "Card: load the ID card a contact sent you",
    "Rechercher dans cette conversation  (Ctrl+F)": "Search this conversation  (Ctrl+F)",
    "Appeler — audio ou vidéo  (liaison directe : votre adresse sera visible)":
        "Call — audio or video  (direct link: your address will be visible)",
    "Appeler": "Call", "Appel audio": "Audio call", "Appel vidéo": "Video call",
    "Inviter : transmettre la clé du groupe à des correspondants": "Invite: give the group key to contacts",
    "Membres du groupe": "Group members", "Vérifier": "Verify",
    "Vérifier l'empreinte de ce correspondant, de vive voix": "Verify this contact's fingerprint, by voice",
    "Conversation changée : les fichiers restants n'ont pas été envoyés.":
        "Conversation changed: the remaining files were not sent.",
    # ---------------------------------------------------------------- 17.17
    "Servir de passerelle au réseau local": "Act as a gateway for the local network",
    "Les postes de votre Wi-Fi ou de votre réseau local qui n'ont pas de radio vous confient leurs messages : votre radio les porte à la passerelle d'en face, qui les remet. Vous ne pouvez ni les lire ni savoir à qui ils vont.":
        "Computers on your Wi-Fi or local network without a radio hand you their messages: your radio carries them to the gateway on the other side, which delivers them. You can neither read them nor know who they are for.",
    "Ouverture du réseau… NKUL essaie, si besoin, plusieurs méthodes selon la carte Wi-Fi (jusqu'à deux minutes).":
        "Opening the network… NKUL tries several methods if needed, depending on the Wi-Fi card (up to two minutes).",
    # ---------------------------------------------------------------- 17.17.2
    "Son :": "Sound:",
    "Voix — naturelle, seulement amplifiée": "Voice — natural, only amplified",
    "Voix dans un lieu bruyant — bruit de fond atténué": "Voice in a noisy place — background noise reduced",
    "Musique ou ambiance — son fidèle, sans traitement": "Music or ambience — faithful sound, no processing",
    "Voix : votre voix telle quelle, amplifiée (fichier léger). Lieu bruyant : le bruit continu est atténué, la voix peut sonner un peu métallique. Musique : pour faire entendre un son tel quel — fichier environ quatre fois plus lourd.":
        "Voice: your voice as it is, amplified (small file). Noisy place: steady noise is reduced, the voice may sound a little metallic. Music: to share a sound as it is — file about four times larger.",
    # ---------------------------------------------------------------- 17.17.3
    "Pour un lieu très bruyant (ventilateur, climatiseur, circulation) : le bruit continu est atténué, mais la voix peut sonner métallique. Désactivée, votre voix est seulement amplifiée — le son le plus naturel.":
        "For a very noisy place (fan, air conditioner, traffic): steady noise is reduced, but the voice may sound metallic. Off, your voice is only amplified — the most natural sound.",
    "Votre voix est amplifiée jusqu'à un niveau confortable, puis le volume reste stable : vos nuances sont gardées.":
        "Your voice is amplified to a comfortable level, then the volume stays steady: your nuances are kept.",
}

# Langues de l'interface proposées.
LANGUES_INTERFACE = {"fr": "Français", "en": "English"}
CATALOGUES = {"en": EN}
