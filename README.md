# pySiConfig — Station SPORTident BSM7 / BSM8

pySiConfig est une application en français pour configurer une station
SPORTident BSM7 / BSM8 et lire les puces SI. Un seul script, `pySiConfig.py`,
regroupe :

- l'interface graphique PySide6, lancée sans argument ;
- la ligne de commande, utilisée dès qu'un argument est fourni.

Aucune installation du programme n'est nécessaire. Le dialogue série est
repris de `pysiconfig/protocol.py` ; l'interface suit une architecture MVC
(modèles / vues / contrôleur).

![Onglet « Puce SI »](docs/capture-puce-si.png)

*Exemple avec une puce de démonstration ; les données affichées sont fictives.*

## Fonctions

- connexion à une station BSM7 / BSM8 par port série ou adaptateur USB-série ;
- lecture de l'état : modèle, firmware, numéro de série, protocole, mode,
  code du poste, heure et mémoire ;
- choix du mode (poste de contrôle, départ, arrivée, lecture, vidange,
  vérification) et du code de 1 à 1023 ;
- réglage de l'heure de la station sur celle du PC ;
- changement de vitesse de liaison entre 4800 et 38400 bauds ;
- lecture de la mémoire dans un tableau triable (poinçons ou fiches de
  lecture selon le mode), export CSV, export détaillé des fiches (une ligne
  par poinçon) et effacement avec confirmation ;
- lecture d'une puce SI : numéro, génération, série, compteur, heures,
  poinçons, blocs bruts et, pour les SIAC, les informations de pile ;
- affichage du **nom et du prénom du porteur** lors de la lecture directe
  d'une puce, lorsqu'ils sont présents ; ils ne figurent jamais dans les
  fiches de lecture ni dans leurs exports ;
- journal horodaté, avec affichage optionnel des trames hexadécimales.

Générations prises en charge : SI5, SI6, SI6\*, SI8, SI9, SI10, SI11, SIAC,
pCard et tCard. Les fCard sont détectées mais refusées, faute de
documentation suffisante sur leur disposition de lecture.

## Dépendances

Prérequis : Python 3.10 ou plus récent, une station BSM7 / BSM8 et un câble
série ou un adaptateur USB-série.

Aucune installation de pySiConfig n'est nécessaire. Si `PySide6` et `pyserial`
sont déjà présents, aucune commande d'installation n'est nécessaire. Sinon,
installer les dépendances :

```bash
git clone https://github.com/<votre-compte>/pysiconfig.git
cd pysiconfig
python3 -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
python3 -m pip install -r requirements.txt
```

Sous Linux, l'utilisateur doit pouvoir accéder au port série (groupe
`dialout` ou `uucp` selon la distribution).

## Lancement

Depuis le dossier du projet :

```bash
python3 pySiConfig.py          # interface graphique
python3 pySiConfig.py --help   # aide de la ligne de commande
```

Sans argument, `pySiConfig.py` ouvre l'interface graphique. Avec un ou
plusieurs arguments, il reste en ligne de commande :

```bash
python3 pySiConfig.py --etat
python3 pySiConfig.py --liste-ports
python3 pySiConfig.py --mode lecture
python3 pySiConfig.py --export-memoire memoire.csv
python3 pySiConfig.py --export-detail fiches-detail.csv
```

Les commandes disponibles sont détaillées dans
[LISEZ-MOI.md](LISEZ-MOI.md).

## Lecture d'une puce

1. Connecter la station.
2. Ouvrir l'onglet **Puce SI** et cliquer sur **Attendre une puce**.
3. Insérer la puce ; la lecture démarre dès sa détection (120 secondes
   maximum, annulable).
4. La station bipe et clignote après l'acquittement, puis la puce peut être
   retirée.

La lecture exige le mode **Lecture** (`0x05`) avec le protocole étendu et le
handshake. Si la station est dans un autre mode, l'application demande
confirmation puis applique automatiquement cette configuration. Pour remettre
la station en service sur le terrain, repasser ensuite en mode **Poste de
contrôle** (`0x02`).

### Nom du porteur

Le nom et le prénom sont lus dans la zone de données du porteur :

- SI6 : champs fixes (nom à `0x30`, prénom à `0x44`) ;
- SI8, SI9, tCard : chaîne `prénom;nom;` sur 24 octets à partir de `0x20` ;
- pCard, SI10, SI11, SIAC : chaîne complète sur 128 octets à partir de `0x20`,
  à cheval sur les blocs 0 et 1. Pour la pCard, le tableau officiel
  SPORTident autorise 128 octets, alors que `sportident.js` n'en lit que 24 :
  c'est le tableau officiel qui est suivi ici.

Les champs ne sont affichés que s'ils sont réellement présents. Ils sont
repris tels quels : une puce personnalisée avec des données de club peut donc
afficher autre chose qu'un prénom et un nom. Les autres données personnelles
(club, courriel, téléphone, adresse) ne sont pas affichées. Les noms ne sont
**jamais** écrits dans le journal de débogage.

### Tension de pile SIAC

La tension est lue dans le bloc 3 de la SIAC, octet `0x47` (`MVBAT`). La
valeur brute est convertie avec la formule documentée par SPORTident :

```text
tension = 1,9 V + valeur_brute × 0,09 V
```

Exemple : `0x0C` donne `1,9 + 12 × 0,09 = 2,98 V`.

Les valeurs `0x00`, `0xEE` et `0xFF` sont considérées comme « non mesurées »
et affichées `—`. Le témoin `LBAT` du même bloc indique si la pile est
faible (`0x6C`) ou correcte (`0xAA`). Seuils indicatifs : moins de 2,44 V,
la liaison sans contact n'est plus fiable ; moins de 2,72 V, il faut
envisager le remplacement ; jusqu'à 3,07 V, la tension est normale.

### Mémoire en mode Lecture

En mode Lecture (`0x05`), la mémoire de sauvegarde ne contient pas des
poinçons : elle stocke les fiches de lecture des puces présentées à la
station. pySiConfig sait maintenant les lire et les exporter :

- **Lire la mémoire** affiche les fiches avec leur adresse, le numéro de
  puce, la génération, l'identité (oui/non), le nombre de poinçons, les
  heures de départ et d'arrivée, la tension SIAC et les éventuels problèmes ;
- **Détail de la fiche…** affiche les poinçons de la fiche sélectionnée :
  numéro de poinçon, code du poste en entier, heure lisible et date tCard
  lorsqu'elle existe ;
- **Exporter en CSV** produit un résumé `fiches-lecture-…csv` ;
- **Exporter le détail…** produit `fiches-lecture-detail-…csv`, avec une
  ligne par poinçon pour toutes les fiches ; `--export-detail` fait de même
  en ligne de commande ;
- **Exporter cette fiche…**, dans le détail, exporte uniquement la fiche
  affichée, sans relire la station.

Les exports ne contiennent **jamais les noms des porteurs**, seulement
l'indication « identité : oui/non ». Le détail ne contient aucun octet brut
de puce ou de poinçon. Les doublons sont conservés, car la mémoire les
contient réellement. L'occupation de la mémoire de lecture est affichée en
unités de 8 octets et en pourcentage de la capacité, comme pour les poinçons.
L'effacement est disponible avec confirmation par saisie de `EFFACER` ;
il supprime définitivement les fiches, donc mieux vaut les exporter avant.

En mode contrôle, la mémoire de 8 octets par poinçon ne stocke pas le code
du poste : celui-ci est un réglage de la station, pas une donnée du passage.
Le tableau classique reste donc inchangé et n'affiche pas de colonne
« Poste ».

Le format observé sur une BSM7-USB (firmware 656) est une image de puce par
fiche : en-tête `EA EA EA EA`, numéro à l'offset `0x19`, puis blocs de
128 octets. Une SI9 occupe `0x100` octets (blocs 0/1), une SIAC `0x200`
octets (blocs 0/1/3/4). Les autres générations utilisent des tailles
candidates ; une fiche indécodable est signalée sans interrompre l'analyse
des suivantes.

## Tests

Les tests ne nécessitent ni station ni puce :

```bash
pytest
# ou
python3 -m unittest discover -s tests -v
```

Ils couvrent le décodage des noms (SI6, SI8, SI9, pCard, tCard, SI10, SI11,
SIAC), la conversion de la tension SIAC, la stratégie de lecture des blocs,
y compris l'échec toléré du bloc 1 SIAC, l'aiguillage entre l'interface
graphique et la ligne de commande, le décodage des fiches de lecture, la
conservation des doublons, l'export détaillé par poinçon et l'effacement
confirmé en mode Lecture.

## Matériel testé

Le flux de lecture a été validé sur une station **BSM7-USB** (firmware 656)
avec :

- une puce **SI9** : blocs 0/1, 4 poinçons, nom et prénom présents ;
- une **SIAC** : blocs 0/1/3/4, 19 poinçons, nom et prénom présents,
  tension **2,89 V** (valeur brute `0x0B`), pile faible : **non**.

Après ces lectures, la station en mode Lecture pointait sur 192 unités de
8 octets (`0x0700`), soit quatre fiches : la SI9 et la SIAC lues deux fois.
Le décodage retrouve exactement les mêmes numéros, poinçons et tension que
la lecture en direct, avec une fiche SI9 de `0x100` octets et une fiche SIAC
de `0x200` octets (blocs 0/1/3/4). Les exports résumé et détaillé de ces
fiches fonctionnent ; ils ne contiennent pas les noms des porteurs et le
détail ne reproduit aucun octet brut.

Les noms complets ne sont pas reproduits dans la documentation. Les autres
générations (SI5, SI6, SI8, SI10, SI11, pCard, tCard) restent à confirmer sur
du matériel physique. Les fCard ne sont pas prises en charge.

## Documentation complète

Le guide détaillé (protocole, configuration, mémoire, dépannage) est dans
[LISEZ-MOI.md](LISEZ-MOI.md).

## Licence

Ce projet est distribué sous licence **GNU GPL v3 ou ultérieure**
(`GPL-3.0-or-later`). Voir [LICENSE](LICENSE).

`pysiconfig/protocol.py` s'appuie sur la documentation constructeur SPORTident
et sur l'implémentation de référence `python-sireader` (G. Steinlin /
S. Harston, GPLv3).
