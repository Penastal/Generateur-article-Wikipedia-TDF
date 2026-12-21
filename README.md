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

## Tests

```bash
python -m unittest discover -s tests -v
```

Les tests utilisent des traces GPX synthétiques et ne nécessitent pas d’accès au classeur Google Sheets.

## État du projet

Le classeur BDD n’est pas inclus. Le moteur de parcours est mutualisé et les deux points d’entrée utilisent la même implémentation.
