"""Génère le profil SVG d’une étape avec les kilométrages du GPX."""

import json
import sys
from pathlib import Path

from moteur_parcours import (
    DOSSIER_SCRIPT,
    chercher_gpx,
    construire_fiche,
    get_stage_row,
    load_data,
    normalize_id,
)
from profil_parcours import generer_fichier_profil


def main() -> int:
    id_etape = normalize_id(
        sys.argv[1] if len(sys.argv) > 1 else input("Id de l'étape (ex : 0602) : ").strip()
    )
    df_etapes, df_territoires, df_lieux, _, _ = load_data()
    row = get_stage_row(df_etapes, id_etape)
    chemin, raison = chercher_gpx(row)
    if chemin is None:
        saisie = input(f"Pas de GPX dans la base ({raison}).\nChemin du fichier GPX : ").strip().strip('"')
        chemin = Path(saisie) if saisie else None
    if chemin is None or not chemin.is_file():
        print(f"GPX introuvable : {raison}")
        return 1

    fiche = construire_fiche(row, df_etapes, df_lieux, id_etape, df_territoires)
    fiche["id_etape"] = id_etape
    sorties = DOSSIER_SCRIPT / "sorties"
    sortie_svg = sorties / f"Profil_{id_etape}.svg"
    diagnostic = generer_fichier_profil(chemin, fiche, sortie_svg)
    sortie_json = sorties / f"Profil_{id_etape}.json"
    sortie_json.write_text(
        json.dumps(diagnostic, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    print(f"Profil SVG : {sortie_svg}")
    print(f"Diagnostic : {sortie_json}")
    print(f"Distance GPX : {diagnostic['distance_gpx_km']:.2f} km")
    for marqueur in diagnostic["marqueurs"]:
        print(f"  {marqueur['km']:7.2f} km — {marqueur['type']:8} — {marqueur['nom']}")
    if diagnostic["lieux_principaux_non_positionnes"]:
        print("Lieux principaux non positionnés : "
              + ", ".join(diagnostic["lieux_principaux_non_positionnes"]))
    if diagnostic["cols_sans_nom_bdd"]:
        print("Sommets sans nom dans la BDD : "
              + ", ".join(str(km) for km in diagnostic["cols_sans_nom_bdd"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
