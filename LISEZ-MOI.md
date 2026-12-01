# pySiConfig — Station SPORTident BSM7 / BSM8 : mode, code, heure, mémoire et puces SI

pySiConfig dialogue avec une station BSM7 / BSM8 reliée au PC par un câble
série ou un adaptateur USB-série. L'application ne nécessite aucune
installation et ne propose qu'un seul script à lancer, `pySiConfig.py` :

- sans argument, il ouvre l'interface graphique PySide6 ;
- avec un ou plusieurs arguments, il reste en ligne de commande.

Le module `pysiconfig/protocol.py` contient le protocole série et les
commandes. Le projet permet de :

- lire l'état de la station (modèle, firmware, mode, code, heure, mémoire) ;
- choisir le mode : poste de contrôle, départ, arrivée, lecture, vidange,
  vérification ;
- régler le code du poste de 1 à 1023 ;
- configurer un poste de contrôle fixe en une commande ;
- régler l'heure de la station sur celle du PC ;
- exporter la mémoire en CSV (poinçons ou fiches de lecture selon le mode) ;
- afficher et exporter le détail des fiches de lecture, une ligne par
  poinçon ;
- effacer la mémoire de la station, y compris les fiches de lecture ;
- changer la vitesse de liaison entre 4800 et 38400 bauds ;
- lire une puce SI et afficher le nom et le prénom du porteur lorsqu'ils
  sont présents, ainsi que la tension réelle de la pile SIAC ; ces noms ne
  figurent jamais dans les fiches de lecture ni dans leurs exports.

## Prérequis

Python 3.10 ou plus récent. Aucune installation de pySiConfig n'est
nécessaire. Si `PySide6` et `pyserial` sont déjà présents, aucune commande
d'installation n'est nécessaire. Sinon :

```
python3 -m pip install -r requirements.txt
```

Elles se résument à `pyserial` (dialogue série) et `PySide6` (interface
graphique). Sous Linux, l'utilisateur doit pouvoir accéder au port série
(groupe `uucp` ou `dialout` selon la distribution).

Pour récupérer le projet depuis GitHub :

```
git clone https://github.com/<votre-compte>/pysiconfig.git
cd pysiconfig
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
python3 -m pip install -r requirements.txt
```

## Utilisation en ligne de commande

Sans argument, `python3 pySiConfig.py` lance l'interface graphique. Les
commandes ci-dessous utilisent donc au moins un argument et restent en ligne
de commande.

```
python3 pySiConfig.py --etat             # état de la station
python3 pySiConfig.py --liste-ports      # ports série disponibles
python3 pySiConfig.py --port COM4        # forcer le port
```

Le port est détecté automatiquement. `--debug` affiche les trames
hexadécimales échangées. `--oui` évite les demandes de confirmation.

### Choisir le mode

```
python3 pySiConfig.py --mode lecture     # Lecture (Readout), comme avant
python3 pySiConfig.py --mode poste       # Poste de contrôle, code inchangé
python3 pySiConfig.py --mode depart      # Départ
python3 pySiConfig.py --mode arrivee     # Arrivée
python3 pySiConfig.py --mode vidange     # Vidange : vide les puces
python3 pySiConfig.py --mode verification # Vérification (Check)
```

Modes et alias acceptés :

| Valeur | Mode | Alias |
|--------|------|-------|
| `0x02` | Poste de contrôle (Control) | `poste`, `control`, `controle` |
| `0x03` | Départ (Start) | `depart`, `start` |
| `0x04` | Arrivée (Finish) | `arrivee`, `finish` |
| `0x05` | Lecture (Readout) | `lecture`, `readout`, `dechargement` |
| `0x07` | Vidange (Clear) | `vidange`, `clear`, `vider` |
| `0x0A` | Vérification (Check) | `verification`, `check` |

**Attention** : `0x02` est le mode qui inscrit un poinçon dans la puce.
`0x0A` est un mode de vérification/contrôle de puce, il ne poinçonne pas.
Le mot `controle` désigne donc le poste de contrôle (`0x02`) ; pour le mode
`0x0A`, utiliser `verification` ou `check`.

Changer de mode **n'efface pas** la mémoire de la station ni les poinçons
déjà inscrits dans les puces.

### Configurer un poste de contrôle fixe

```
python3 pySiConfig.py --poste 31
python3 pySiConfig.py --poste 31 --regler-heure --oui
```

`--poste N` est un raccourci pour `--mode poste --code N`. Le code est écrit
avant le passage en mode Poste, puis la station est relue pour vérifier les
deux valeurs.

Pour ne changer que le code, sans toucher au mode :

```
python3 pySiConfig.py --code 31
```

Le code peut aussi être combiné avec n'importe quel mode :

```
python3 pySiConfig.py --code 100 --mode arrivee
python3 pySiConfig.py --code 1 --mode vidange
```

Le code du poste est stocké sur **10 bits** : 8 bits à l'adresse `0x72` et
2 bits de poids fort dans les bits 6-7 de `0x73`, soit **1 à 1023**. L'application
préserve les bits de retour optique et sonore de `0x73`.

Les puces SI5 ne stockent que 8 bits de code. Pour rester compatible avec
des SI5, utiliser un code **inférieur ou égal à 255**. L'application affiche un
avertissement au-delà.

Le mode et le code sont conservés par la station après extinction : la
station peut ensuite être débranchée et utilisée seule sur le terrain.

### Vider une puce ou effacer la mémoire de la station

Ce sont deux opérations différentes :

- **Vider une puce** : mettre la station en mode Vidange (`0x07`) avec
  `--mode vidange`. La station vide automatiquement toute puce qu'on insère
  et inscrit l'heure de vidange dans la puce.
- **Effacer la mémoire de la station** : `--effacer-memoire`. En mode
  contrôle, cela efface les poinçons enregistrés ; en mode Lecture, cela
  efface les fiches de lecture. Les puces des concurrents ne sont pas
  modifiées.

```
python3 pySiConfig.py --effacer-memoire
```

L'application affiche le nombre de poinçons présents, ou le nombre d'unités
de 8 octets en mode Lecture, demande de taper `EFFACER`, envoie la commande
`0xF5`, puis vérifie que la mémoire est vide. Cette opération est
**irréversible**. Avec `--oui`, la confirmation est sautée (utile pour un
script, à manier avec précaution).

Il est vivement conseillé d'exporter la mémoire avant de l'effacer :

```
python3 pySiConfig.py --export-memoire avant-effacement.csv
python3 pySiConfig.py --export-memoire --effacer-memoire
```

### Exporter la mémoire

```
python3 pySiConfig.py --export-memoire
python3 pySiConfig.py --export-memoire memoire.csv
python3 pySiConfig.py --export-detail
python3 pySiConfig.py --export-detail fiches-detail.csv
```

Sans nom de fichier, l'application crée
`memoire-station-<numéro>-<date-heure>.csv` en mode contrôle,
`fiches-lecture-<numéro>-<date-heure>.csv` pour le résumé en mode Lecture,
ou `fiches-lecture-detail-<numéro>-<date-heure>.csv` pour le détail. Le CSV
est encodé en UTF-8 avec BOM et utilise le point-virgule, pour une ouverture
directe dans un tableur français.

`--export-detail` n'est disponible qu'en mode Lecture. Il peut être combiné
avec `--export-memoire` : la mémoire de la station n'est alors lue qu'une
seule fois.

En mode contrôle, les colonnes sont :

```
puce;date;heure;erreur
```

La mémoire de la station ne contient pas le code du poste dans chaque
enregistrement : le code est un réglage de la station, pas une donnée du
poinçon. Il n'est donc pas exporté, et le tableau classique ne comporte pas
de colonne « Poste ». Le code affiché dans l'onglet **Configuration** est le
réglage actuel de la station ; il ne permet pas de savoir quel poste a
enregistré chaque passage.

La lecture commence à l'adresse `0x100` et s'arrête au pointeur stocké dans
les données système (`0x1C` et `0x21`). En mode Poste / Départ / Arrivée,
chaque enregistrement fait 8 octets : numéro de puce, année/mois,
mois/jour/demi-journée, secondes, fraction de seconde. Les enregistrements
en erreur sont exportés avec un champ `erreur` (`ErrA`, `ErrC`, `ErrDate`…).
La période affichée à la fin de l'export ignore ces enregistrements en
erreur.

En mode Lecture, les colonnes sont :

```
adresse;puce;generation;identite;poincons;depart;arrivee;batterie_v;problemes
```

Les heures sont celles de la puce, sans date complète. La colonne `identite`
vaut `oui` ou `non` (vide pour une fiche indécodable) : les noms ne sont
jamais exportés. Les fiches indécodables sont conservées avec leur adresse et
un texte dans `problemes`. Les doublons sont exportés tels quels.

Le détail par poinçon utilise l'en-tête suivant :

```
fiche;adresse;puce;generation;identite;numero_poincon;numero_poste;heure;date_tcard;problemes_fiche
```

Une ligne est produite par poinçon, avec :

- `numero_poste` : le code du poste enregistré dans le poinçon, en entier
  (par exemple `125`, `126`, `300`), sans hexadécimal ni troncature ;
- `heure` : l'heure lisible `HH:MM:SS` ; un `?` signale une demi-journée
  indéterminée (certaines SI5), sans heure inventée ;
- `date_tcard` : `JJ/MM` uniquement lorsque la puce tCard fournit la date,
  sinon vide ;
- `identite` : `oui`/`non`, jamais le nom du porteur ;
- `problemes_fiche` : les remarques de la fiche, sans octets bruts.

Une fiche sans poinçon ou indécodable produit une ligne avec les champs de
poinçon vides. Les doublons sont conservés. Le détail ne contient ni colonne
de données brutes, ni nom de porteur.

Un BSM7 dispose de 128 Ko de mémoire, soit environ 16 350 poinçons. Un
débordement est signalé dans l'état de la station.

### Mémoire en mode Lecture

Le mode Lecture (`0x05`) ne fonctionne pas comme les modes de contrôle : la
mémoire de sauvegarde y contient une fiche de lecture par puce lue, et non
des poinçons de 8 octets. Le nombre affiché par `--etat` est exprimé en
unités de 8 octets, avec le pointeur mémoire ; après lecture, l'interface
affiche le nombre réel de fiches.

pySiConfig décode ces fiches et permet de les exporter :

- **Lire la mémoire** remplit un tableau dédié : adresse, puce, génération,
  identité (oui/non), poinçons, départ, arrivée, pile SIAC et remarques ;
- **Détail de la fiche…** affiche les poinçons de la fiche sélectionnée
  (numéro, code du poste, heure lisible, date tCard si présente) et permet
  d'exporter cette seule fiche ;
- **Exporter en CSV** crée un fichier `fiches-lecture-…csv` ;
- **Exporter le détail…** crée un fichier
  `fiches-lecture-detail-…csv`, avec une ligne par poinçon ;
- `--export-memoire` et `--export-detail` produisent les mêmes exports en
  ligne de commande ; combinés, ils ne lisent la mémoire qu'une fois ;
- l'occupation est affichée en unités de 8 octets et en pourcentage de la
  capacité, comme pour la mémoire des poinçons ;
- **Effacer la mémoire** reste disponible avec confirmation par saisie de
  `EFFACER` ; l'opération supprime définitivement les fiches.

Les exports ne contiennent **jamais les noms des porteurs**, seulement
l'indication `identite` (`oui`/`non`). Le détail ne reproduit aucun octet
brut de puce ou de poinçon. Les doublons sont conservés, car la mémoire les
contient réellement. Avant d'effacer les fiches, les exporter si elles
doivent être conservées. L'effacement peut aussi se faire après être repassé
en mode Poste / Départ / Arrivée.

Format observé sur une BSM7-USB (firmware 656) : une fiche commence par un
en-tête `EA EA EA EA`, le numéro de puce est à l'offset `0x19`, puis les
blocs de 128 octets sont rangés dans l'ordre de lecture. Une SI9 occupe
`0x100` octets (blocs 0/1), une SIAC `0x200` octets (blocs 0/1/3/4). Les
autres générations utilisent des tailles candidates ; une fiche indécodable
est signalée sans interrompre l'analyse des suivantes.

### Régler l'heure

```
python3 pySiConfig.py --regler-heure
```

La station stocke l'heure **locale**, sans fuseau horaire ni changement
d'heure automatique. Les poinçons inscrits dans les puces utilisent
l'horloge de la station : il faut donc la régler avant une compétition et
après chaque passage à l'heure d'été ou d'hiver. Le réglage n'efface pas les
poinçons.

### Changer la vitesse de liaison

```
python3 pySiConfig.py --vitesse 38400
python3 pySiConfig.py --vitesse 4800
```

Le BSM7 accepte 4800 et 38400 bauds. La vitesse est un réglage de la
station : tous les logiciels qui s'y connectent doivent ensuite utiliser la
même valeur. L'application essaie toujours 38400 puis 4800, et reconnecte
automatiquement après le changement.

## État affiché

```
Port serie ............ /dev/ttyUSB0 (38400 bauds)
Modele ................ BSM7-RS232 / BSM7-USB (0x9197)
Numero de serie ....... 72982
Firmware .............. 656
Heure station ......... 2026-11-30 08:32:43
Ecart avec le PC ...... +0 s
MODE ACTUEL ........... Lecture (Readout)  (0x05)
Code du poste ......... 12
  (reglage actuel ; non stocke dans chaque poincon)
Retour de poincon ..... optique:oui  sonore:oui
Memoire lecture ....... 192 unites de 8 octets / 16352 (1.2 %)
  (1536 octets utilises · fiches de lecture de puces, pas des poincons)
Pointeur memoire ...... 0x0700
Debordement memoire ... non
Protocole (0x74=0x05)  protocole etendu:oui  envoi auto:non  handshake:oui
```

## Trames utilisées

Protocole « étendu » : `STX | commande | longueur | données | CRC16 | ETX`.

Chaque trame est précédée de 8 octets `FF` de réveil. C'est indispensable
en mode Poste, où la station se remet en veille entre deux commandes.

| But | Trame à envoyer (hexadécimal) |
|-----|-------------------------------|
| Ouvrir le dialogue (SET_MS direct) | `02 F0 01 4D 6D 0A 03` |
| Lire le mode courant | `02 83 02 71 01 1A 14 03` |
| Mode Poste de contrôle (`0x71` = `02`) | `02 82 02 71 02 8E 1D 03` |
| Mode Arrivée (`0x71` = `04`) | `02 82 02 71 04 8E 09 03` |
| Mode Lecture (`0x71` = `05`) | `02 82 02 71 05 0E 0C 03` |
| Mode Vidange (`0x71` = `07`) | `02 82 02 71 07 8E 03 03` |
| Lire le code (`0x72`, 2 octets) | `02 83 02 72 02 10 1E 03` |
| Écrire le code 31 (`0x72` = `1F`, `0x73` = `37`) | `02 82 03 72 1F 37 33 44 03` |
| Écrire le code 300 (`0x72` = `2C`, `0x73` = `77`) | `02 82 03 72 2C 77 73 EE 03` |
| Lire la config du protocole (`0x74`) | `02 83 02 74 01 04 14 03` |
| Protocole étendu + handshake (`0x74` = `05`) | `02 82 02 74 05 10 0C 03` |
| Lire l'heure | `02 F7 00 F7 00 03` |
| Régler l'heure | `02 F6 07 AA MM JJ DJ SS SS FF <CRC> 03` |
| Lire la mémoire à `0x100`, 128 octets | `02 81 04 00 01 00 80 FA 7F 03` |
| Effacer la mémoire de la station | `02 F5 00 F5 00 03` |
| Faire biper une fois | `02 F9 01 01 17 0A 03` |
| Vitesse 38400 (`0xFE` = `01`) | `02 FE 01 01 85 09 03` |
| Vitesse 4800 (`0xFE` = `00`) | `02 FE 01 00 84 09 03` |

Les deux trames d'écriture du code supposent le réglage de retour actuel
`0x73 = 0x37` (optique et sonore actifs). L'application lit `0x73` avant
d'écrire et conserve ses six bits bas.

En mode Lecture, l'application remet aussi l'octet de protocole `0x74` à
`protocole étendu + handshake, envoi automatique désactivé` : c'est la
configuration attendue par les logiciels de lecture de puces. Sans cela, une
station venant du mode Arrivée peut rester en « envoi automatique » et le
logiciel de dépouillement ne la reconnaît pas.

## Si ça ne marche pas

- **Aucun port proposé** : pilote de l'adaptateur USB-série absent
  (FTDI, Prolific PL2303 ou CP210x selon le câble).
- **« aucune station ne répond »** : un autre logiciel tient le port, ou le
  câble n'est pas un câble de données SPORTident, ou la station est en veille
  (poser une puce dessus pour la réveiller).
- **« commande refusée (NAK) »** : la station est protégée par mot de passe
  (bit 4 de l'octet `0x74`) — il faut alors passer par SI Config.
- **Un autre logiciel ne voit plus la station** : sa vitesse de liaison a
  peut-être été changée. Remettre 4800 ou 38400 avec
  `python3 pySiConfig.py --vitesse …`.
- **La mémoire ne s'exporte pas** : la lecture utilise le protocole étendu.
  Vérifier que `0x74` a bien le bit 0 à 1.

## Interface graphique (PySide6)

L'interface graphique est lancée par `python3 pySiConfig.py` sans argument.
Elle repose sur le même protocole que la ligne de commande. Le dossier
`pysiconfig/` suit une architecture MVC :

- **modèle** : protocole série, thread de dialogue, état de la station et
  modèles de table des poinçons (station et puce) ;
- **vue** : fenêtre PySide6, widgets et signaux utilisateur ;
- **contrôleur** : câblage des signaux entre la vue et le modèle.

### Lancement

Depuis le dossier du projet :

```
python3 pySiConfig.py
```

La fenêtre propose :

- la sélection ou la saisie du port série, la connexion et la déconnexion ;
- les informations de la station (modèle, firmware, série, protocole) ;
- le choix du mode et du code du poste, appliqués ensemble ;
- le réglage de l'heure sur celle du PC, avec contrôle de l'écart ;
- le changement de vitesse de liaison (4800 / 38400 bauds), avec reconnexion
  automatique ;
- un bip de contrôle ;
- la lecture de la mémoire dans un tableau triable (poinçons ou fiches de
  lecture selon le mode), l'export CSV, le détail d'une fiche, l'export
  détaillé par poinçon et l'effacement avec confirmation par saisie de
  `EFFACER` ;
- la lecture d'une puce SI (résumé, poinçons, informations SIAC et blocs
  bruts) ;
- un journal horodaté, avec affichage optionnel des trames hexadécimales.

Toutes les opérations série s'exécutent dans un thread dédié : l'interface
reste réactive, y compris pendant la lecture d'une mémoire de 16 000 poinçons.
Le protocole, les CRC, les modes et les modèles sont importés directement de
`pysiconfig/protocol.py`, afin de conserver un comportement identique.

### Mémoire et détail des fiches

En mode contrôle, le tableau classique des poinçons de 8 octets reste
inchangé. Une note au-dessus rappelle que le code du poste n'est pas stocké
dans chaque enregistrement : le code affiché dans l'onglet **Configuration**
est le réglage actuel de la station, pas une information par passage.

En mode Lecture, la mémoire contient des fiches. Sélectionner une fiche puis
cliquer sur **Détail de la fiche…** (ou double-cliquer sur la ligne) ouvre
son résumé et le tableau de ses poinçons : numéro, code du poste entier,
heure `HH:MM:SS` et date tCard si elle est présente. Ce dialogue ne montre
ni octet brut, ni nom de porteur. Le bouton **Exporter cette fiche…**
enregistre uniquement la fiche affichée, sans relire la station.

Le bouton **Exporter le détail…** exporte toutes les fiches en une seule
fois, avec une ligne par poinçon. Il relit la mémoire de la station, comme
l'export résumé.

### Lecture d'une puce SI

L'onglet **Puce SI** lit une puce insérée dans la station et affiche son
contenu. La lecture exige le mode **Lecture** (`0x05`) avec le protocole
étendu et le handshake : si la station est dans un autre mode, l'application
demande confirmation puis applique automatiquement cette configuration.

1. Connecter la station.
2. Ouvrir l'onglet **Puce SI** et cliquer sur **Attendre une puce**.
3. Insérer la puce dans la station ; la lecture démarre dès qu'elle est
   détectée (délai maximal : 120 secondes, annulable).
4. La station bipe et clignote après l'acquittement `0x06`, puis la puce peut
   être retirée.

La station reste ensuite en mode Lecture ; pour la remettre en service sur le
terrain, repasser en mode Poste de contrôle (`0x02`) depuis l'onglet
**Configuration**.

L'écran affiche le numéro, la génération, le compteur et les heures
d'effacement, de vérification, de départ et d'arrivée, la liste des poinçons
(code, heure, date tCard) et, pour les SIAC, les réserves, la date et la
tension de pile. Le bouton **Blocs bruts…** montre les 128 octets lus par bloc.

Générations prises en charge : SI5, SI6, SI6\*, SI8, SI9, SI10, SI11, SIAC,
pCard et tCard. Les fCard sont détectées mais refusées : aucun document de
référence ne décrit leur disposition de lecture. Les incohérences non
bloquantes (code réservé, série inattendue, heure hors plage…) sont listées
sous le tableau des poinçons.

### Nom du porteur

Le prénom et le nom sont lus dans la zone de données du porteur :

- SI6 : champs fixes (nom à `0x30`, prénom à `0x44`) ;
- SI8, SI9, tCard : chaîne `prénom;nom;` sur 24 octets à partir de `0x20` ;
- pCard, SI10, SI11, SIAC : chaîne complète sur 128 octets à partir de `0x20`,
  à cheval sur les blocs 0 et 1. Pour la pCard, le tableau officiel
  SPORTident autorise 128 octets, alors que `sportident.js` n'en lit que 24 :
  c'est le tableau officiel qui est suivi ici.

Les champs ne sont affichés que s'ils sont réellement présents. Ils sont
repris tels quels : une puce personnalisée avec des données de club peut donc
afficher autre chose qu'un prénom et un nom. Les autres données personnelles
(club, courriel, téléphone, adresse) ne sont pas affichées et les noms ne sont
**jamais** écrits dans le journal.

Pour les SIAC, le bloc 1 n'est lu que pour compléter cette chaîne : s'il est
absent ou illisible, la lecture de la puce continue et le nom de famille est
masqué s'il risque d'être tronqué.

### Tension de pile SIAC

La tension est lue dans le bloc 3 de la SIAC, octet `0x47` (`MVBAT`). La
valeur brute est convertie avec la formule documentée par SPORTident :

```
tension = 1,9 V + valeur_brute × 0,09 V
```

Exemple : `0x0C` donne `1,9 + 12 × 0,09 = 2,98 V`. Les valeurs `0x00`, `0xEE`
et `0xFF` sont considérées comme « non mesurées » et affichées `—`.

Le témoin `LBAT` du même bloc indique si la pile est faible (`0x6C`) ou
correcte (`0xAA`). Seuils indicatifs : moins de 2,44 V, la liaison sans contact
n'est plus fiable ; moins de 2,72 V, il faut envisager le remplacement ;
jusqu'à 3,07 V, la tension est normale.

**Matériel testé** : le flux de lecture a été validé sur une station
BSM7-USB (firmware 656) avec une puce SI9 et une SIAC. Les deux puces ont
fourni un nom et un prénom de porteur. La SIAC a donné 19 poinçons et une
tension de pile de 2,89 V (valeur brute `0x0B`), avec l'indicateur de pile
faible à « non ». Après ces lectures, la station en mode Lecture pointait sur
192 unités de 8 octets (`0x0700`), soit quatre fiches : la SI9 et la SIAC
lues deux fois. Le décodage retrouve les mêmes numéros, poinçons et tension
que la lecture en direct, avec une fiche SI9 de `0x100` octets et une fiche
SIAC de `0x200` octets (blocs 0/1/3/4). Les noms complets ne sont pas
reproduits ici et ne sont pas exportés.

Les autres générations (SI5, SI6, SI8, SI10, SI11, pCard, tCard) restent à
confirmer sur du matériel physique. Les fCard ne sont pas prises en charge.

### Structure du projet

```
pySiConfig.py                      # script à lancer : GUI ou ligne de commande
pysiconfig/
├── __main__.py                    # aiguillage GUI / ligne de commande
├── protocol.py                    # protocole série et commandes
├── app.py                         # démarrage de l'interface PySide6
├── models/
│   ├── station.py                 # SiStation avec journalisation des trames
│   ├── station_model.py           # thread série + état observable
│   ├── card.py                    # décodage pur des images de puces
│   ├── card_model.py              # QAbstractTableModel des poinçons d'une puce
│   ├── memory_model.py            # QAbstractTableModel des poinçons de la station
│   ├── readout_backup.py          # décodage et export des fiches de lecture
│   └── readout_model.py           # QAbstractTableModel des fiches de lecture
├── views/
│   └── main_window.py             # fenêtre, widgets et signaux
└── controllers/
    └── main_controller.py         # liaison vue <-> modèle
tests/
├── conftest.py                    # racine du projet dans sys.path pour pytest
├── test_card.py                   # décodage des noms, SIAC et pile
├── test_card_integration.py       # stratégie de lecture avec une station factice
├── test_launcher.py               # aiguillage GUI / ligne de commande
├── test_readout_backup.py         # décodage et exports détaillés des fiches
└── test_readout_mode.py           # export et effacement des fiches
docs/capture-puce-si.png           # capture de l'onglet « Puce SI »
```

Les tests ne nécessitent ni station ni puce :

```
pytest
# ou
python3 -m unittest discover -s tests -v
```

## Sources

Protocole d'après la documentation constructeur SPORTident et
l'implémentation de référence `python-sireader` (G. Steinlin / S. Harston,
GPLv3). Le CRC16 a été vérifié octet par octet contre cette implémentation
de référence (43 cas de test, aucun écart).

La disposition des données de porteur et les informations de pile SIAC sont
recoupées avec le tableau officiel SPORTident
`SI_cards_data_structure_developer.ods`, l'implémentation `sportident.js`
(Quick-Box) et le code de lecture de `QuickEvent` (`libsiut`). La formule
`1,9 V + 0,09 V × valeur` et l'offset `MVBAT` (`0x47` dans le bloc 3) sont
confirmés par ces sources et par une capture de SIAC publiée.
