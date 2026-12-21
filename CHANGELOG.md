# Journal des versions

## 0.4.0 — décembre 2026

Interface

- Bandeau permanent : sens, profil, nombre de fichiers, volume actuel et projeté, gain, et « Convertir maintenant ». Le remplacement des originaux y demande la même confirmation qu'à l'étape 4.
- Étapes accessibles d'un clic, avec une pastille d'état ; les étapes 3 et 4 s'ouvrent dès qu'il y a des fichiers.
- L'analyse démarre toute seule quand les dossiers ou les filtres changent ; boutons pour l'actualiser ou l'arrêter.
- Profils : renommer et supprimer, dans la fenêtre et avec `dracoconv profiles`.
- Doublons : plusieurs dossiers, sélections en un clic (originaux déjà en `.drc`, garder le plus petit, le plus récent ou le chemin le plus court), date de modification, copies exactes distinguées des modèles de même géométrie. Un projet 3MF n'est jamais coché par ces sélections, sauf face à une copie exacte.
- Journal : lots précédents, relance de leurs échecs, double-clic pour montrer un fichier dans l'Explorateur.
- Thème clair et sombre redessiné ; icône de la barre des tâches rouge en cas d'échec, jaune si le disque est plein.

Comportements modifiés

- Des fichiers lâchés sur la fenêtre ou envoyés par l'Explorateur remplacent la sélection au lieu de s'y ajouter ; Ctrl pendant le dépôt pour ajouter.
- « Lancer un passage » des dossiers surveillés enregistre d'abord les réglages affichés.

Corrections

- Choisir un dossier et l'un de ses sous-dossiers comptait deux fois les mêmes fichiers : un fichier unique passait pour son propre doublon et pouvait être coché pour la corbeille.
- Décocher un type de fichier, exclure ou retirer un dossier après l'analyse laissait l'ancien plan en place, et la conversion traitait quand même ces fichiers.
- Une fenêtre ouverte sans fichier n'était pas reconnue : un clic droit dans l'Explorateur en ouvrait une seconde.
- Ouvrir des fichiers pendant un lot modifiait la sélection en cours ; ils attendent maintenant la fin du lot.
- Désinstallation : le dossier est retiré du PATH où qu'il s'y trouve, sans abîmer une entrée qui commence de la même façon.
- Le verrou d'instance unique et les journaux des lots sont toujours refermés.
- Le journal des dossiers surveillés suit la langue choisie.
- Un original dont le chemin dépasse 260 caractères n'est plus envoyé à la corbeille, qui ne gère pas ces chemins de façon sûre : il reste en place et c'est signalé.
- La commande équivalente suit le sens de conversion et reprend les filtres et les options de l'étape 4.

## 0.3.0 — novembre 2026

- Clic droit « Ouvrir dans le trancheur » sur les `.drc` : décodage en STL temporaires vérifiés, toute la sélection dans une seule fenêtre de Bambu Studio, OrcaSlicer ou PrusaSlicer ; trancheur à choisir dans le menu « Trancheur ».
- Doublons : menu « Outils », « Chercher les doublons… », et commande `dracoconv duplicates`. Fichiers identiques, et même modèle sous une autre forme (STL et son `.drc`, `.drc` d'autres réglages ou d'une ancienne version). Corbeille des fichiers cochés après confirmation, au moins un fichier gardé par groupe.
- Dossiers surveillés : menu « Outils », « Dossiers surveillés… ». Conversion des nouveaux modèles par une tâche planifiée de Windows, sans programme résident ; priorité basse, pas de passage sur batterie.
- Glisser-déposer de fichiers et de dossiers sur la fenêtre.
- Avancement du lot dans l'icône de la barre des tâches, notification Windows en fin de lot quand la fenêtre n'est pas au premier plan.

## 0.2.0 — novembre 2026

- Avis de nouvelle version : une vérification par jour sur GitHub, à décocher dans le menu « Aide ».
- Menu « Aide » avec le lien vers la page du projet.

## 0.1.0 — novembre 2026

Première version.

- Conversion vers `.drc` depuis STL, OBJ, PLY, 3MF et ZIP ; retour vers STL, OBJ ou PLY ; par fichier, dossier ou disque.
- Fenêtre en cinq étapes et ligne de commande, en français et en anglais ; thèmes Système, Clair et Sombre.
- Projection du gain de place et mesure de la perte de qualité avant conversion.
- Vérification de chaque fichier produit ; originaux jamais touchés par défaut.
- Réglage « Préserver la topologie » pour les modèles non étanches.
- Clic droit de l'Explorateur « Convertir avec dracoconv » (une seule fenêtre pour toute une sélection).
- Installateur Windows par utilisateur (`tools/build_installer.ps1`, Inno Setup) et dossier autonome sans Python (`tools/build_exe.ps1`).
- L'extension pour l'Explorateur Windows (miniatures et aperçu 3D des `.drc` et STEP) est devenue un projet à part : [explorer-draco-step-preview](https://github.com/DrFreeman001/explorer-draco-step-preview).
