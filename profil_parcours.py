"""Génération de profils de parcours SVG à partir des kilométrages GPX."""

from __future__ import annotations

import re
from pathlib import Path

from moteur_parcours import (
    COTE_GAIN_MIN_M,
    COTE_LONGUEUR_MIN_KM,
    COTE_PENTE_MIN,
    Col,
    Point,
    Trace,
    _norm_txt,
    _warn,
    associer_lieux_gpx,
    detecter_montees,
    geocoder_lieux,
    haversine_km,
    longueur_txt,
    parse_gpx,
    pourcent,
)
from profil_rendu_tour import generer_svg_tour


def _nom_lieu(lieu: dict) -> str:
    return next(
        (
            champ
            for champ in (
                str(lieu.get("nom_complet") or "").strip(),
                str(lieu.get("ville") or "").strip(),
            )
            if champ
        ),
        "Lieu sans nom",
    )


def _est_col(lieu: dict) -> bool:
    return bool(lieu.get("col_montagne"))


def _est_col_selectionne(lieu: dict) -> bool:
    return _est_col(lieu) and bool(lieu.get("carte"))


def _categorie_col(lieu: dict | None) -> str:
    categorie = _norm_txt((lieu or {}).get("categorie_col"))
    if categorie in ("hc", "h.c.", "hors categorie", "hors-categorie"):
        return "HC"
    correspondance = re.fullmatch(
        r"(?:categorie\s+)?([1-4])(?:\.0|er|ere|eme|e|re|de)?(?:\s+categorie)?",
        categorie,
    )
    return correspondance.group(1) if correspondance else ""


def _altitude_a_km(trace: Trace, km: float) -> float:
    i = trace.idx(km)
    if i == 0:
        return trace.eles[0]
    span = trace.cum_gpx[i] - trace.cum_gpx[i - 1]
    if span <= 0:
        return trace.eles[i]
    ratio = min(max((km - trace.cum_gpx[i - 1]) / span, 0.0), 1.0)
    return trace.eles[i - 1] + ratio * (trace.eles[i] - trace.eles[i - 1])


def _marqueur(trace: Trace, km: float, nom: str, type_lieu: str, detail: str = "") -> dict:
    return {
        "km": float(km),
        "altitude": float(_altitude_a_km(trace, km)),
        "nom": nom,
        "type": type_lieu,
        "detail": detail,
    }


def _selectionner_lieux_principaux(lieux: list[dict]) -> tuple[list[dict], str]:
    selectionnes = [
        lieu for lieu in lieux if lieu.get("carte") and not _est_col(lieu)
    ]
    if selectionnes:
        return selectionnes, "selection_lieux_carte"
    return [], "aucun_lieu_carte_coche"


def _nom_extremite(fiche: dict, cle: str, defaut: str) -> str:
    extremite = fiche.get(cle) or {}
    reel = extremite.get("lieu_reel") or extremite
    nom = str(reel.get("ville") or extremite.get("ville") or defaut)
    page = str(reel.get("page") or "").strip()
    compose = bool(re.search(r"\s+-\s+", nom))
    if compose:
        return nom
    return page if len(nom) > 30 and page else nom


def _nom_extremite_feuille3(lieux: list[dict], depart: bool,
                            extremite: dict) -> str | None:
    kms = sorted({
        float(lieu["km"]) for lieu in lieux if lieu.get("km") is not None
    })
    if not kms:
        return None
    km_cible = kms[0] if depart else kms[-1]
    if depart and abs(km_cible) > 0.01:
        return None
    reel = extremite.get("lieu_reel") or extremite
    commune = str(reel.get("page") or reel.get("ville") or "").strip()
    candidats = []
    for lieu in lieux:
        if lieu.get("km") is None or abs(float(lieu["km"]) - km_cible) > 0.001:
            continue
        nom = str(lieu.get("nom_complet") or "").strip()
        if nom:
            candidats.append((lieu, nom))
    if commune:
        commune_norm = _norm_txt(commune)
        for lieu, nom in candidats:
            if (
                _norm_txt(str(lieu.get("ville") or "")) == commune_norm
                or commune_norm in _norm_txt(nom)
            ):
                return nom
        return None
    return candidats[0][1] if len(candidats) == 1 else None


def _km_frontiere(value) -> float | None:
    brut = "" if value is None else str(value).strip()
    if not re.fullmatch(r"\+?(?:\d+(?:[.,]\d*)?|[.,]\d+)", brut):
        return None
    return float(brut.replace(",", "."))


def _segments_territoires(territoires: list[dict], distance: float) -> tuple[list[dict], list[str]]:
    if not territoires or distance <= 0:
        return [], []
    segments = []
    debut = 0.0
    for index, territoire in enumerate(territoires):
        nom = str(territoire.get("nom") or "").strip()
        if not nom:
            return [], [f"Territoire sans nom à la position {index + 1} ; bandeau non affiché."]
        fin = distance
        if index + 1 < len(territoires):
            brut = territoire.get("km_gpx_frontiere")
            km = _km_frontiere(brut)
            if km is None:
                valeur = str(brut).strip() if brut is not None else ""
                return [], [
                    f"Frontière GPX absente ou invalide après {nom} "
                    f"({valeur or 'cellule vide'}) ; bandeau des territoires non affiché."
                ]
            if not debut < km < distance:
                return [], [
                    f"Frontière GPX invalide après {nom} ({km} km) ; "
                    "bandeau des territoires non affiché."
                ]
            fin = km
        segments.append({"nom": nom, "km_debut": debut, "km_fin": fin})
        debut = fin
    return segments, []


def _associer_col(col: Col, lieux_cols: list[dict]) -> dict | None:
    if col.lat_sommet is None or col.lon_sommet is None:
        return None
    sommet = Point(col.lat_sommet, col.lon_sommet, None)
    candidats = []
    for lieu in lieux_cols:
        if lieu.get("km_gpx") is None or lieu.get("lat") is None or lieu.get("lon") is None:
            continue
        ecart_km = abs(float(lieu["km_gpx"]) - col.km_sommet)
        distance = haversine_km(sommet, Point(float(lieu["lat"]), float(lieu["lon"]), None))
        if ecart_km <= 4 and distance <= 8:
            candidats.append((ecart_km + distance * 0.25, lieu))
    return min(candidats, key=lambda item: item[0])[1] if candidats else None


def construire_profil(points: list[Point], waypoints: list[dict], lieux: list[dict],
                      fiche: dict, diagnostic_geocodage: dict | None = None) -> dict:
    trace = Trace(points, waypoints)
    territoires, avertissements_territoires = _segments_territoires(
        fiche.get("territoires") or [], trace.longueur,
    )
    lieux = [dict(lieu) for lieu in lieux]
    distance_reference = fiche.get("longueur_officielle_km") or max(
        [float(lieu["km"]) for lieu in lieux] or [trace.longueur]
    )
    association = {}
    if lieux and distance_reference > 0:
        _, association = associer_lieux_gpx(
            lieux, points, trace.cum_gpx, float(distance_reference),
        )
    else:
        for lieu in lieux:
            lieu["km_gpx"] = None

    nom_depart = (
        _nom_extremite_feuille3(lieux, True, fiche.get("depart") or {})
        or _nom_extremite(fiche, "depart", "Départ")
    )
    nom_arrivee = (
        _nom_extremite_feuille3(lieux, False, fiche.get("arrivee") or {})
        or _nom_extremite(fiche, "arrivee", "Arrivée")
    )
    marqueurs = [
        _marqueur(trace, 0, nom_depart, "depart"),
        _marqueur(trace, trace.longueur, nom_arrivee, "arrivee"),
    ]
    non_positionnes = []
    lieux_principaux, methode_selection = _selectionner_lieux_principaux(lieux)
    for lieu in lieux_principaux:
        if lieu.get("km_gpx") is None:
            non_positionnes.append(_nom_lieu(lieu))
            continue
        marqueurs.append(_marqueur(trace, float(lieu["km_gpx"]), _nom_lieu(lieu), "lieu"))

    lieux_cols = [lieu for lieu in lieux if _est_col_selectionne(lieu)]
    montees = detecter_montees(
        points, waypoints, trace.cum_gpx, trace.eles,
        gain_min=COTE_GAIN_MIN_M,
        longueur_min=COTE_LONGUEUR_MIN_KM,
        ecarter_rampes=False,
    )
    cols_sans_nom = []
    cols_utilises = set()
    for col in montees:
        if not col.est_difficulte or col.pente_moyenne < COTE_PENTE_MIN:
            continue
        lieu_col = _associer_col(col, lieux_cols)
        if lieu_col is None:
            cols_sans_nom.append(round(col.km_sommet, 3))
            continue
        nom = _nom_lieu(lieu_col)
        cols_utilises.add(id(lieu_col))
        detail = f"{longueur_txt(col.longueur_km)} à {pourcent(col.pente_moyenne)}"
        marqueur = _marqueur(trace, col.km_sommet, nom, "col", detail)
        marqueur["altitude"] = float(col.alt_sommet)
        marqueur["categorie_col"] = _categorie_col(lieu_col)
        marqueurs.append(marqueur)

    cols_non_associes = [
        _nom_lieu(lieu) for lieu in lieux_cols if id(lieu) not in cols_utilises
    ]
    priorite = {"col": 0, "depart": 1, "arrivee": 1, "lieu": 2}
    marqueurs_uniques = []
    for marqueur in sorted(marqueurs, key=lambda item: (item["km"], priorite[item["type"]])):
        doublon = any(
            abs(marqueur["km"] - autre["km"]) < 0.25
            and (marqueur["type"] == autre["type"] or "lieu" in (marqueur["type"], autre["type"]))
            for autre in marqueurs_uniques
        )
        if not doublon:
            marqueurs_uniques.append(marqueur)

    diagnostic = {
        "id_etape": fiche.get("id_etape", ""),
        "kilometrage": "GPX",
        "distance_gpx_km": trace.longueur,
        "denivele_positif_m": round(trace.dplus[-1]),
        "altitude_min_m": min(trace.eles),
        "altitude_max_m": max(trace.eles),
        "marqueurs": marqueurs_uniques,
        "methode_selection_lieux": methode_selection,
        "lieux_principaux_retenus": [
            _nom_lieu(lieu) for lieu in lieux_principaux if lieu.get("km_gpx") is not None
        ],
        "lieux_principaux_non_positionnes": non_positionnes,
        "cols_sans_nom_bdd": cols_sans_nom,
        "cols_bdd_non_associes": cols_non_associes,
        "geolocalisations_manuelles": [
            {
                "nom": _nom_lieu(lieu),
                "lat": float(lieu["lat"]),
                "lon": float(lieu["lon"]),
                "km_gpx": lieu.get("km_gpx"),
            }
            for lieu in lieux
            if lieu.get("statut_geocodage") == "geolocalisation_manuelle"
            and lieu.get("lat") is not None and lieu.get("lon") is not None
        ],
        "geocodage": diagnostic_geocodage,
        "association": association,
        "territoires": {
            "segments": territoires,
            "avertissements": avertissements_territoires,
        },
    }
    return {
        "trace": trace,
        "marqueurs": marqueurs_uniques,
        "territoires": territoires,
        "diagnostic": diagnostic,
    }


def generer_svg(profil: dict) -> str:
    return generer_svg_tour(profil)


def generer_fichier_profil(chemin_gpx: str | Path, fiche: dict, sortie: str | Path,
                           geocodage: bool = True) -> dict:
    points, waypoints = parse_gpx(str(chemin_gpx))
    lieux = [dict(lieu) for lieu in fiche.get("lieux", [])]
    diagnostic_geocodage = None
    if geocodage and lieux:
        lieux, diagnostic_geocodage = geocoder_lieux(lieux, points=points)
    profil = construire_profil(points, waypoints, lieux, fiche, diagnostic_geocodage)
    for avertissement in profil["diagnostic"]["territoires"]["avertissements"]:
        _warn(avertissement)
    sortie = Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(generer_svg(profil), encoding="utf-8")
    diagnostic = profil["diagnostic"]
    diagnostic["fichier_svg"] = str(sortie)
    return diagnostic
