# -*- coding: utf-8 -*-
"""
Générateur de la section « Parcours de l'étape » (articles d'étape du Tour de France).

À partir d'un id d'étape (ex : « 0602 ») et du fichier GPX de l'étape (colonne
{{emplacement.fichier.gpx}} de la base), ce script :

1. analyse le tracé (distance, dénivelé, montées) et détermine le TYPE d'étape :
   plaine, vallonnée, moyenne montagne ou montagne ;
2. rédige la section « Parcours de l'étape » en wikicode :
   - un court chapeau (parcours « inédit » si la ville de départ / d'arrivée n'avait
     jamais accueilli d'étape) puis une phrase sur la longueur de l'étape ;
   - le découpage en 2 ou 3 parties (aucune si le profil est linéaire), chacune en
     sous-section : phrase décrivant le relief de la partie, principales difficultés,
     lieux traversés (feuille #3 de la base), dénivelé cumulé, final ;
3. affiche les valeurs qui alimentent la courte phrase du 2e paragraphe de
   l'introduction ({{type.etape}}, {{caracteristique.profil}}, {{caracteristique.relief}},
   {{caracteristique.arrivee}}) et indique celles à reporter dans la base. Règle : une
   valeur déjà renseignée dans la base l'emporte sur l'analyse du GPX ;
   {{difficultes.repertoriees}} remplace le relief du GPX ; {{caracteristique.route}}
   vient uniquement de la base.

La section est affichée et enregistrée dans le dossier « sorties » (à côté du script).

Installation :
    pip install pandas requests

Utilisation :
    python generateur_parcours_etape.py
    (puis entrer l'id de l'étape ; si la base n'indique pas de GPX, le script demande le
    chemin du fichier. Commandes : "maj" = recharger la base, "q" = quitter)

Le moteur est mutualisé dans `moteur_parcours.py`, également utilisé par
generateur_wikicode_etape.py.
"""

import json
import sys

from moteur_parcours import (
    CACHE_DUREE_MIN,
    DIAGNOSTIC,
    DOSSIER_SCRIPT,
    afficher_valeurs_pour_la_base,
    chercher_gpx,
    generer_section_parcours,
    get_stage_row,
    load_data,
    normalize_id,
)


if __name__ == "__main__":
    try:
        data = load_data()
    except RuntimeError as e:
        print(f"Erreur : {e}")
        sys.exit(1)

    print(f"(Copies locales valables {CACHE_DUREE_MIN} min. Commandes : un id d'étape, "
          "'maj' pour recharger la base, 'q' pour quitter.)")
    while True:
        saisie = input("\nId de l'étape (ex: 0602) : ").strip()
        if not saisie:
            continue
        if saisie.lower() in ("q", "quit", "exit"):
            break
        if saisie.lower() in ("maj", "m", "r"):
            try:
                data = load_data(forcer=True)
            except RuntimeError as e:
                print(f"Erreur : {e}")
            continue

        df_etapes, df_territoires, df_lieux, df_editions, df_engages = data
        try:
            # GPX : si la base n'en indique pas, on propose de saisir un chemin
            gpx_override = None
            chemin, raison = chercher_gpx(get_stage_row(df_etapes, saisie))
            if chemin is None:
                rep = input(f"Pas de GPX dans la base ({raison}).\n"
                            "Chemin du fichier GPX (Entrée = sans analyse du parcours) : ").strip().strip('"')
                gpx_override = rep or None
            section = generer_section_parcours(df_etapes, df_lieux, saisie, gpx_override, df_territoires)
            print("\n" + section + "\n")
            afficher_valeurs_pour_la_base()
            sorties = DOSSIER_SCRIPT / "sorties"
            sorties.mkdir(exist_ok=True)
            fichier = sorties / f"Parcours_{normalize_id(saisie)}.txt"
            fichier.write_text(section + "\n", encoding="utf-8")
            print(f"\n(Enregistré : {fichier})")
            fichier_diagnostic = sorties / f"Diagnostic_{normalize_id(saisie)}.json"
            fichier_diagnostic.write_text(
                json.dumps(DIAGNOSTIC, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            print(f"(Diagnostic du recalage : {fichier_diagnostic})")
        except ValueError as e:
            print(f"Erreur : {e}")
