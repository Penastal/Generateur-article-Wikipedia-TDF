# Générateur d’articles Wikipédia — Tour de France

Outils Python destinés à générer le wikicode des articles consacrés aux étapes du Tour de France à partir d’une base Google Sheets et de traces GPX.

## Fichiers

- `moteur_parcours.py` : moteur commun de lecture de la base, d’analyse GPX et de génération du parcours.
- `generateur_wikicode_etape.py` : génère le début complet d’un article, y compris la section « Parcours de l’étape ».
- `generateur_parcours_etape.py` : génère uniquement la section « Parcours de l’étape » et affiche les valeurs calculées à reporter dans la base.
- `profil_parcours.py` : construit les marqueurs d’un profil à partir des kilométrages GPX.
- `profil_rendu_tour.py` : applique l’échelle fixe de 100 m et le style visuel du Tour de France au SVG.
- `icones/depart.png` et `icones/arrivee.png` : pictogrammes des extrémités, incorporés au SVG.
- `icones/HC.png`, `icones/1.png` à `icones/4.png` et `icones/Montagne.png` : pictogrammes des cols selon leur catégorie.
- `generateur_profil_etape.py` : lanceur interactif du prototype de profil SVG.

## Utilisation

Python 3.12 ou une version ultérieure est requis.

```bash
python -m pip install pandas requests
python generateur_parcours_etape.py
```

Saisir ensuite un identifiant d’étape, par exemple `0602`. Le classeur Google Sheets doit être accessible en lecture par toute personne disposant du lien. Les fichiers GPX sont localisés à partir de la colonne `{{emplacement.fichier.gpx}}`.

La section est affichée dans le terminal et enregistrée dans `sorties/Parcours_0602.txt`. Le fichier `sorties/Diagnostic_0602.json` accompagne cette sortie avec le détail du géocodage et du recalage. Pour générer l’article complet avec la même section, lancer `python generateur_wikicode_etape.py` et saisir le même identifiant.

## Territoires dans l’introduction

Le second paragraphe lit les territoires de `#2-Territoires-traverses-etapes` avec `{{id.etape}}`, `{{validite.nom.territoire}}`, `{{ordre.territoire}}`, `{{nom.territoire}}`, `{{type.territoire}}` et `{{wikicode.territoire}}`. La colonne `{{preposition.territoire}}` n’est plus lue : `_preposition_territoire()` déduit `du`, `des`, `de la`, `de l'`, `d'` ou `de` à partir du type et du nom, avec des listes explicites pour les masculins, pluriels, absences d’élision et exceptions linguistiques. Ces listes, dans `moteur_parcours.py`, doivent être enrichies si un nouveau cas apparaît. Les formes `-` ou vides de `DATA/Liste-territoires` ne sont pas interprétées comme des prépositions.

## Tableau détaillé du parcours

La fin de la section `== Parcours de l'étape ==` contient un tableau wikitable construit à partir de tous les lieux de `#3-Liste-lieux-traverses-etapes`, triés par `{{kilometrage}}` et regroupés selon `{{departement.commune}}`. Le rattachement aux territoires de `#2-Territoires-traverses-etapes` utilise `{{nom.territoire}}`, avec des alias pour les parenthèses et les préfixes comme `Province de`, `Province du`, `Région de` ou `Département de`. Les groupes suivent l’ordre de première apparition sur le parcours ; les lieux et les kilométrages de chaque groupe sont séparés par `<br>`.

L’en-tête est `! Territoire !! Lieu !! km`. Le libellé associe le type et le nom du territoire, par exemple `Département de la Sarthe`, `Département de l'Orne` ou `Province du Brabant wallon`, tout en conservant la cible et le suffixe de `{{wikicode.territoire}}`. Le wikicode de chaque lieu provient de `{{wikicode.lieu.passage}}`, avec repli sur `{{article.wikipédia.lieu.traversee}}`. Le départ et l’arrivée, ainsi que leurs kilométrages, sont en gras.

La légende indique `Détail du parcours de la {{Ne}} étape`, avec les formes particulières du prologue et de la première étape. Lorsqu’une référence Gallica existe, elle est nommée `:0` et réutilisée dans la légende par `<ref name=":0" />`. Un territoire absent de `#2` ou une valeur non reconnue reste affiché en texte brut, avec un avertissement : aucune correspondance géographique n’est inventée. Sans lieu dans `#3`, aucun tableau n’est ajouté.

## Fichiers GPX et alertes

Les chemins relatifs sont recherchés depuis la racine du projet puis depuis `gpx/`. La variable d’environnement `TDF_GPX_DIR` permet de choisir un autre dossier. Les anciens chemins Windows sont également retrouvés par nom de fichier dans ces emplacements.

Un écart de distance supérieur à 2 km et à 5 % entre le GPX et la BDD ajoute une alerte en commentaire HTML. Un type d’étape inconnu est conservé dans l’article avec une alerte, tandis que le diagnostic propose la valeur calculée par le GPX à reporter dans la BDD.

## Recalage des kilométrages et localisation des difficultés

Le moteur combine les kilométrages officiels de l’onglet `#3-Liste-lieux-traverses-etapes` avec les points du GPX. Les lieux sont géocodés avec `geo.api.gouv.fr`, puis avec Wikidata si le premier service ne les résout pas ou si le résultat est trop éloigné du tracé. Le nom renvoyé est validé : si le code INSEE de la BDD correspond à une autre commune, une recherche par nom est effectuée. Les homonymes sont départagés par leur distance au GPX. Une divergence est affichée dans les avertissements et dans le diagnostic ; **la BDD n’est jamais modifiée silencieusement**.

La colonne `{{geolocalisation.manuelle}}` permet d’imposer une position au format `latitude, longitude`, par exemple `45.114035, 6.005920`. Les cellules vides, les valeurs `TRUE`/`FALSE` et les booléens exportés par Google Sheets sont ignorés sans avertissement. Une coordonnée valide est prioritaire sur le cache et les services de géocodage, sans appel réseau ; sa source `BDD` et son statut `geolocalisation_manuelle` sont conservés dans les ancres et les diagnostics du parcours et du profil. Une valeur non vide invalide produit un avertissement et le géocodage automatique est utilisé en repli.

Les coordonnées sont mises en cache dans `cache_bdd/geocodage_lieux.json`, avec une clé liée à l’emprise du GPX pour éviter de réutiliser un mauvais homonyme sur une autre étape. Internet est donc nécessaire lors des premiers lancements, mais pas pour relire des résultats déjà cachés. Une indisponibilité des services n’empêche pas la génération : le moteur utilise les ancres disponibles, puis un recalage linéaire si aucune ancre intérieure fiable ne subsiste.

Chaque lieu retenu devient une ancre `(km officiel, km GPX)`. Les ancres sont choisies dans l’ordre du parcours et les distances sont interpolées **par morceaux** entre elles. Le relief et les altitudes continuent à provenir du GPX, tandis que les kilométrages affichés et les lieux traversés utilisent le référentiel officiel. Une même commune traversée à deux kilométrages différents est conservée deux fois, ce qui permet de traiter les boucles.

Une difficulté est localisée seulement si la distance géographique et l’écart de kilométrage aligné sont tous deux suffisamment faibles :

- lieu proche et kilométrage concordant : « une côte à [[...]] » ;
- concordance moins précise : « une côte aux alentours de [[...]] » ;
- confiance insuffisante : aucun nom n’est inventé et seul le kilométrage est indiqué.

Ces comparaisons utilisent le centre de la commune, pas ses limites administratives. Un lieu historique mal orthographié, un lieu-dit sans coordonnées ou une commune homonyme trop éloignée peut donc rester sans ancre. C’est volontaire : le repli est préférable à une localisation fausse.

Dans `sorties/Diagnostic_<étape>.json`, les clés `geocodage` et `recalage` permettent de contrôler le résultat. `ancres_retenues` donne les km GPX et officiels, la distance au tracé, la confiance et le résidu d’interpolation ; `ancres_ecartees`, `lieux_non_geocodes`, `lieux_sans_candidat` et `lieux_sans_ancre` expliquent les replis. Le terminal affiche également un résumé du nombre d’ancres et des deux distances.

## Profils de parcours SVG — prototype

Lancer `python generateur_profil_etape.py 0602`, ou démarrer `python generateur_profil_etape.py` puis saisir l’identifiant. Le script produit `sorties/Profil_0602.svg`, lisible dans un navigateur ou intégrable à Wikipédia, et `sorties/Profil_0602.json` pour contrôler les marqueurs. Aucune bibliothèque graphique supplémentaire n’est requise.

Le rendu utilise le jaune officiel `#FFC61E`. Les graduations sont uniquement de **100 m**, avec une échelle compacte de **12 px par tranche de 100 m** ; la graduation **0 m** reste alignée sur le bandeau noir, sans libellé latéral supplémentaire. Une moyenne glissante de **15 points** adoucit uniquement le tracé SVG, sans modifier la trace, les altitudes affichées ni le diagnostic. Les lignes **orange doré `#D5A800`** sont limitées par un masque à la zone jaune du relief, tandis que les étiquettes restent dans la marge blanche ; la hauteur du SVG s’adapte à l’amplitude pour préserver le relief, qui reste donc visuellement très plat sur les étapes de plaine. Les localités et les cols ont des étiquettes **verticales**, avec l’altitude en **16 px** avant le nom en **majuscules, 17 px et graisse 400**, séparés par **2 px**. Les pictogrammes de cols sont placés **à 2 px de la dernière lettre du nom** et centrés horizontalement sur son épaisseur. Tous les pictogrammes, y compris le départ et l’arrivée, sont agrandis de **15 %**. Les noms de localités suivent la courbe lissée avec un écart vertical de **50 px**. Tous les connecteurs sont **gris `#777777` avec un trait de 1,5 px**, y compris ceux des cols : continus entre le texte et la limite du relief, puis pointillés de cette limite jusqu’au bandeau noir. Le trait plein d’un col non déporté mesure **46 px**. Seuls le départ et l’arrivée ont de grands noms **horizontaux en 40 px, graisse 900 renforcée par un contour de 1,2 px**, avec l’altitude en **22 px**, espacée de **34 px** de la ligne de nom, et le pictogramme resserrés sous le nom ; les noms simples longs sont réenroulés à **20 caractères**. Les extrémités utilisent `{{nom.complet.lieu}}` de la feuille 3. Lorsqu’il contient « commune - précision », la commune reste en **majuscules, 40 px**, et seule la précision passe en casse titre, à **25 px** (**MARCQ-EN-BARŒUL**, **Hippodrome Croisé-Laroche**) ; les deux parties sont affichées sur des lignes distinctes avec un interligne de **32 px** (42 px pour les noms simples), avec une largeur de 30 caractères et trois lignes au maximum. Leur bloc est décalé de **10 px vers l’intérieur** pour ménager une marge blanche avec le crochet. Les pictogrammes de départ (triangle bleu) et d’arrivée (damier rouge), ainsi que les autres icônes PNG, sont intégrés en base64 dans le SVG, qui reste ainsi autonome. Les bornes `0` et distance totale sont portées à **26 px**, le bandeau noir est compacté, avec des kilométrages jaunes séparés horizontalement d’au moins **40 px** et une rangée supplémentaire de **18 px** uniquement lorsque c’est nécessaire ; des **crochets gris de 4 px**, tangents au profil sans espace blanc, encadrent les extrémités du graphique. La mention « Kilomètres calculés depuis le GPX » n’est pas affichée. La famille déclarée est **`Univers Condensed, Roboto Condensed, Arial Narrow, Arial, Helvetica, sans-serif`** ; le rendu Univers Condensed exact nécessite que cette police soit installée sur le poste ou intégrée avec une licence valide. La largeur des noms verticaux est estimée caractère par caractère pour éviter les vides excessifs avec les polices condensées.

Dans ce prototype, **toutes les positions et tous les kilométrages affichés proviennent du GPX**, sans conversion vers le kilométrage officiel. Les noms des marqueurs de lieux et de cols proviennent de `{{nom.complet.lieu}}`, avec repli sur `{{nom.commune}}` si cette cellule est vide ; `{{lieu.passage}}` n’est plus utilisé pour les nommer. Seules les localités cochées dans `{{selection.lieux.carte}}` sont associées géographiquement à la trace, puis affichées à leur km GPX ; `{{selection.lieu.intro}}` n’influence plus le profil. Le départ et l’arrivée sont ajoutés automatiquement. Si aucune case `carte` n’est cochée, aucune localité intermédiaire n’est ajoutée et `methode_selection_lieux` vaut `aucun_lieu_carte_coche`. Lorsque deux étiquettes se chevauchent, une **optimisation globale** choisit les **décrochés continus** de coût minimal sans collision et en préservant leur ordre ; l’ancien placement glouton de droite à gauche sert de repli ; la liaison pointillée part de la courbe lissée et rejoint le socle noir à son kilométrage exact. Seules les lignes cochées **à la fois** dans `{{col.montagne}}` et `{{selection.lieux.carte}}` peuvent produire un marqueur de col ; les sommets GPX sans cette double sélection ne sont pas affichés. `{{categorie.col}}` fournit la catégorie et les pictos `HC.png`, `1.png`, `2.png`, `3.png` et `4.png` lui correspondent ; un col sans catégorie reconnue utilise `Montagne.png`. Les cols BDD sélectionnés sont recherchés dans un rayon de 4 km GPX et de 8 km autour des sommets détectés. Les sommets sans col BDD sélectionné restent consignés dans le diagnostic, sans recevoir de nom inventé ni de marqueur.

Le JSON indique la distance GPX, le D+, chaque marqueur avec son km, son altitude et, pour les cols, sa catégorie normalisée, ainsi que les lieux principaux non positionnés et les cols non associés. Comme pour le texte, le premier géocodage nécessite Internet ; les réponses sont ensuite mises en cache.

Les territoires valides de `#2-Territoires-traverses-etapes` sont affichés en majuscules sous le bandeau noir, dans l’ordre de `{{ordre.territoire}}`. Pour chaque frontière, `{{km.gpx.frontière}}` est lu sur la ligne du territoire **quitté** : avec Isère `62,7`, Savoie `145,8`, puis Hautes-Alpes sans valeur, les segments sont `[0–62,7]`, `[62,7–145,8]` et `[145,8–distance GPX]`. Les noms de territoires sont portés de 14 à **18,2 px** (**+30 %**) et les noms longs sont répartis sur deux lignes au maximum, dans des niveaux de **32 px** avec un interligne de **14 px** et des séparateurs de **2 px** ; les mots ne sont pas coupés et tout chevauchement horizontal ajoute un niveau de **32 px**, chaque frontière couvre uniquement le niveau du département à sa droite, avec ajustement des bornes et de la hauteur. Sans chevauchement, les bornes de distance sont placées à 102 px sous le bandeau et la hauteur totale avec territoires est de 127 px. Si une frontière intermédiaire est absente, non numérique, hors du GPX ou non croissante, aucune position n’est inventée : le bandeau des territoires est omis et l’avertissement est consigné dans le diagnostic JSON.

## Chapeau en trois phrases

1. La première phrase indique le type, le profil et les difficultés. Les valeurs de la BDD sont prioritaires ; à défaut, les côtes et grandes ascensions sont comptées à partir du GPX. Lorsque le GPX est analysé, elle précise aussi le **dénivelé positif total (D+)**, arrondi comme dans le corps du texte ; sans GPX, aucune valeur n’est inventée.
2. La deuxième phrase relie les villes d’étape, puis précise les lieux réels lorsqu’ils diffèrent. Une boucle est reconnue lorsque les lieux réels sont identiques dans la BDD ou lorsque les extrémités du GPX sont distantes de 0,5 km au maximum. La nature de la route — pavés, traversées de villes, routes de montagne, etc. — n’est ajoutée que si `{{caracteristique.route}}` est renseignée ; si le champ est vide, aucune description de route n’est inventée. Un parcours inédit est signalé le cas échéant. Lorsque le champ route est vide, la comparaison de distance est conservée si elle est disponible : elle porte sur les étapes du même type dans les cinq éditions précédentes présentes, avec regroupement des CLM individuels et par équipes. Elle n’apparaît que si **chacune** de ces éditions contient au moins une étape du même type avec une distance valide. Aucun type manquant n’est assimilé à une catégorie et aucune catégorie de col n’est inventée.
3. La troisième phrase annonce le nombre de parties et leurs bornes géographiques. Si le relief est homogène, elle explique qu’aucun découpage n’est nécessaire ; sans GPX, elle signale que le découpage ne peut pas être calculé.

## Références Gallica

Une référence `<ref name=":0">{{Article|...}}</ref>` est ajoutée à la fin du chapeau et réutilisée dans la légende du tableau détaillé par `<ref name=":0" />`. Le point final de la troisième phrase est placé **après la balise fermante**, sous la forme `… phrase <ref name=":0">…</ref>.`, sans point avant la référence ni double punctuation. Son URL est lue dans `{{lien.article.reference.parcours}}`. Si ce champ est vide, le code remonte dans la même édition jusqu’à la première étape précédente possédant une référence et utilise **sa date**, pas celle de l’étape courante.

L’identifiant ark et le numéro de page sont extraits de l’URL Gallica : par exemple, `bd6t51013071/f4.item` produit `pages=4` et `{{Gallica|id=bd6t51013071/f4}}`. Les dates `jj/mm/aaaa` et ISO sont acceptées. Une URL ou une date inexploitable entraîne l’omission de la référence avec un avertissement.

## Tests

```bash
python -m unittest discover -s tests -v
```

Les tests utilisent des traces GPX synthétiques et des réponses simulées : ils ne nécessitent ni accès au classeur Google Sheets, ni accès aux services de géocodage.

## État du projet

Le classeur BDD n’est pas inclus. Le moteur de parcours est mutualisé et les deux points d’entrée utilisent la même implémentation. Les références Gallica des parcours sont générées automatiquement à partir de la BDD. Le recalage géographique et la localisation confiante des difficultés sont documentés ci-dessus ; les caches et les sorties générées ne font pas partie des sources à committer.
