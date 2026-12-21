# Générateur d’articles Wikipédia — Tour de France

Outils Python destinés à générer le wikicode des articles consacrés aux étapes du Tour de France à partir d’une base Google Sheets et de traces GPX.

## Fichiers

- `moteur_parcours.py` : moteur commun de lecture de la base, d’analyse GPX et de génération du parcours.
- `generateur_wikicode_etape.py` : génère le début complet d’un article, y compris la section « Parcours de l’étape ».
- `generateur_parcours_etape.py` : génère uniquement la section « Parcours de l’étape » et affiche les valeurs calculées à reporter dans la base.

## Utilisation

Python 3.12 ou une version ultérieure est requis.

```bash
python -m pip install pandas requests
python generateur_parcours_etape.py
```

Saisir ensuite un identifiant d’étape, par exemple `0602`. Le classeur Google Sheets doit être accessible en lecture par toute personne disposant du lien. Les fichiers GPX sont localisés à partir de la colonne `{{emplacement.fichier.gpx}}`.

La section est affichée dans le terminal et enregistrée dans `sorties/Parcours_0602.txt`. Pour générer l’article complet avec la même section, lancer `python generateur_wikicode_etape.py` et saisir le même identifiant.

## Fichiers GPX et alertes

Les chemins relatifs sont recherchés depuis la racine du projet puis depuis `gpx/`. La variable d’environnement `TDF_GPX_DIR` permet de choisir un autre dossier. Les anciens chemins Windows sont également retrouvés par nom de fichier dans ces emplacements.

Un écart de distance supérieur à 2 km et à 5 % entre le GPX et la BDD ajoute une alerte en commentaire HTML. Un type d’étape inconnu est conservé dans l’article avec une alerte, tandis que le diagnostic propose la valeur calculée par le GPX à reporter dans la BDD.

## Chapeau en trois phrases

1. La première phrase indique le type, le profil et les difficultés. Les valeurs de la BDD sont prioritaires ; à défaut, les côtes et grandes ascensions sont comptées à partir du GPX.
2. La deuxième phrase relie les villes d’étape, puis précise les lieux réels lorsqu’ils diffèrent. Une boucle est reconnue lorsque les lieux réels sont identiques dans la BDD ou lorsque les extrémités du GPX sont distantes de 0,5 km au maximum. La nature de la route — pavés, traversées de villes, routes de montagne, etc. — n’est ajoutée que si `{{caracteristique.route}}` est renseignée ; si le champ est vide, aucune description de route n’est inventée. Un parcours inédit est signalé le cas échéant. Lorsque le champ route est vide, la comparaison de distance est conservée si elle est disponible : elle porte sur les étapes du même type dans les cinq éditions précédentes présentes, avec regroupement des CLM individuels et par équipes. Elle n’apparaît que si **chacune** de ces éditions contient au moins une étape du même type avec une distance valide. Aucun type manquant n’est assimilé à une catégorie et aucune catégorie de col n’est inventée.
3. La troisième phrase annonce le nombre de parties et leurs bornes géographiques. Si le relief est homogène, elle explique qu’aucun découpage n’est nécessaire ; sans GPX, elle signale que le découpage ne peut pas être calculé.

## Références Gallica

Une référence `<ref>{{Article|...}}</ref>` est ajoutée à la fin du chapeau. Son URL est lue dans `{{lien.article.reference.parcours}}`. Si ce champ est vide, le code remonte dans la même édition jusqu’à la première étape précédente possédant une référence et utilise **sa date**, pas celle de l’étape courante.

L’identifiant ark et le numéro de page sont extraits de l’URL Gallica : par exemple, `bd6t51013071/f4.item` produit `pages=4` et `{{Gallica|id=bd6t51013071/f4}}`. Les dates `jj/mm/aaaa` et ISO sont acceptées. Une URL ou une date inexploitable entraîne l’omission de la référence avec un avertissement.

## Tests

```bash
python -m unittest discover -s tests -v
```

Les tests utilisent des traces GPX synthétiques et ne nécessitent pas d’accès au classeur Google Sheets.

## État du projet

Le classeur BDD n’est pas inclus. Le moteur de parcours est mutualisé et les deux points d’entrée utilisent la même implémentation. Les références Gallica des parcours sont générées automatiquement à partir de la BDD.
