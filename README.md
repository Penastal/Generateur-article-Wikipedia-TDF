# Générateur d’articles Wikipédia — Tour de France

Outils Python destinés à générer le wikicode des articles consacrés aux étapes du Tour de France à partir d’une base Google Sheets et de traces GPX.

## Fichiers

- `generateur_wikicode_etape.py` : génère le début complet d’un article, y compris la section « Parcours de l’étape ».
- `generateur_parcours_etape.py` : génère uniquement la section « Parcours de l’étape » et affiche les valeurs calculées à reporter dans la base.

## Utilisation

Python 3.12 ou une version ultérieure est requis.

```bash
python -m pip install pandas requests
python generateur_parcours_etape.py
```

Saisir ensuite un identifiant d’étape, par exemple `0602`. Le classeur Google Sheets doit être accessible en lecture par toute personne disposant du lien. Les fichiers GPX sont localisés à partir de la colonne `{{emplacement.fichier.gpx}}`.

## État du projet

Cette version initiale conserve les deux scripts fournis. Le classeur BDD n’est pas inclus. La mutualisation du moteur d’analyse du parcours et les tests de non-régression seront ajoutés sur une branche de travail séparée.
