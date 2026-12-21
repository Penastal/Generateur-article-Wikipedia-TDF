"""Génération de profils de parcours SVG à partir des kilométrages GPX."""

from __future__ import annotations

import html
import math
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
    associer_lieux_gpx,
    detecter_montees,
    fr,
    geocoder_lieux,
    haversine_km,
    longueur_txt,
    parse_gpx,
    pourcent,
)


def _contient_nom_col(texte: str) -> bool:
    return bool(re.match(r"^(col|cote|mont|montagne|pic|sommet)\b", _norm_txt(texte)))


def _nom_lieu(lieu: dict) -> str:
    champs = [str(lieu.get("lieu_passage") or "").strip(), str(lieu.get("ville") or "").strip()]
    for champ in champs:
        if champ and _contient_nom_col(champ):
            return champ
    return next(
        (champ for champ in (champs[1], champs[0]) if champ),
        "Lieu sans nom",
    )


def _est_nom_col(lieu: dict) -> bool:
    return any(
        _contient_nom_col(str(lieu.get(champ) or ""))
        for champ in ("lieu_passage", "ville")
    )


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


def _selectionner_lieux_principaux(lieux: list[dict], distance_gpx: float | None = None) -> tuple[list[dict], str]:
    selectionnes = [
        lieu for lieu in lieux if lieu.get("intro") and not _est_nom_col(lieu)
    ]
    if selectionnes:
        return selectionnes, "selection_lieu_intro"
    candidats = sorted(
        [lieu for lieu in lieux if not _est_nom_col(lieu) and lieu.get("km_gpx") is not None],
        key=lambda lieu: float(lieu["km_gpx"]),
    )
    if distance_gpx is not None:
        candidats = [
            lieu for lieu in candidats
            if 2 < float(lieu["km_gpx"]) < distance_gpx - 2
        ]
    if len(candidats) <= 8:
        return candidats, "tous_les_lieux"
    indices = [round(i * (len(candidats) - 1) / 7) for i in range(8)]
    return [candidats[i] for i in indices], "echantillonnage_regulier"


def _nom_extremite(fiche: dict, cle: str, defaut: str) -> str:
    extremite = fiche.get(cle) or {}
    reel = extremite.get("lieu_reel") or extremite
    nom = str(reel.get("ville") or extremite.get("ville") or defaut)
    page = str(reel.get("page") or "").strip()
    return page if len(nom) > 30 and page else nom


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

    marqueurs = [
        _marqueur(trace, 0, _nom_extremite(fiche, "depart", "Départ"), "depart"),
        _marqueur(trace, trace.longueur, _nom_extremite(fiche, "arrivee", "Arrivée"), "arrivee"),
    ]
    non_positionnes = []
    lieux_principaux, methode_selection = _selectionner_lieux_principaux(lieux, trace.longueur)
    for lieu in lieux_principaux:
        if lieu.get("km_gpx") is None:
            non_positionnes.append(_nom_lieu(lieu))
            continue
        marqueurs.append(_marqueur(trace, float(lieu["km_gpx"]), _nom_lieu(lieu), "lieu"))

    lieux_cols = [lieu for lieu in lieux if _est_nom_col(lieu)]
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
        if lieu_col is not None:
            nom = _nom_lieu(lieu_col)
            cols_utilises.add(id(lieu_col))
        else:
            nom = "Sommet non nommé"
            cols_sans_nom.append(round(col.km_sommet, 3))
        detail = f"{longueur_txt(col.longueur_km)} à {pourcent(col.pente_moyenne)}"
        marqueur = _marqueur(trace, col.km_sommet, nom, "col", detail)
        marqueur["altitude"] = float(col.alt_sommet)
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
        "geocodage": diagnostic_geocodage,
        "association": association,
    }
    return {"trace": trace, "marqueurs": marqueurs_uniques, "diagnostic": diagnostic}


def _pas_nombre(intervalle: float, divisions: int = 6) -> float:
    brut = max(intervalle / divisions, 1e-6)
    puissance = 10 ** math.floor(math.log10(brut))
    for facteur in (1, 2, 5, 10):
        if brut <= facteur * puissance:
            return facteur * puissance
    return 10 * puissance


def _coordonnees_svg(value: float) -> str:
    return f"{value:.1f}"


def _texte(x: float, y: float, valeur: str, taille: int = 14,
           fill: str = "#222222", poids: int = 400, ancrage: str = "start") -> str:
    return (f'<text x="{_coordonnees_svg(x)}" y="{_coordonnees_svg(y)}" '
            f'font-size="{taille}" fill="{fill}" font-weight="{poids}" '
            f'text-anchor="{ancrage}">{html.escape(str(valeur))}</text>')


def generer_svg(profil: dict) -> str:
    trace: Trace = profil["trace"]
    marqueurs = profil["marqueurs"]
    diagnostic = profil["diagnostic"]
    largeur, hauteur = 1400, 900
    gauche, droite, haut, bas = 100, 1300, 450, 750
    distance = trace.longueur
    altitude_min = min(trace.eles)
    altitude_max = max(trace.eles)
    pas_altitude = _pas_nombre(max(altitude_max - altitude_min, 1))
    y_min = math.floor(altitude_min / pas_altitude) * pas_altitude
    y_max = math.ceil(altitude_max / pas_altitude) * pas_altitude
    if y_max <= y_min:
        y_max = y_min + pas_altitude

    def x_km(km: float) -> float:
        return gauche + km / distance * (droite - gauche) if distance else gauche

    def y_altitude(altitude: float) -> float:
        return bas - (altitude - y_min) / (y_max - y_min) * (bas - haut)

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{largeur}" height="{hauteur}" '
        f'viewBox="0 0 {largeur} {hauteur}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
        _texte(gauche, 45, f"Profil de l'étape {diagnostic.get('id_etape', '')}".rstrip(), 26, poids=700),
        _texte(
            gauche, 75,
            f"Distance GPX : {fr(distance)} km  •  D+ : {fr(diagnostic['denivele_positif_m'], 0)} m",
            16, fill="#555555",
        ),
    ]

    nb_y = int(round((y_max - y_min) / pas_altitude))
    for i in range(nb_y + 1):
        altitude = y_min + i * pas_altitude
        y = y_altitude(altitude)
        svg.append(f'<line x1="{gauche}" y1="{_coordonnees_svg(y)}" x2="{droite}" '
                   f'y2="{_coordonnees_svg(y)}" stroke="#DDDDDD" stroke-width="1"/>')
        svg.append(_texte(gauche - 12, y + 5, f"{round(altitude)} m", 12,
                          fill="#666666", ancrage="end"))

    pas_km = _pas_nombre(distance)
    nb_x = int(math.floor(distance / pas_km))
    kms = [i * pas_km for i in range(nb_x + 1)]
    if not kms or distance - kms[-1] > pas_km * 0.25:
        kms.append(distance)
    elif kms:
        kms[-1] = distance
    for km in kms:
        x = x_km(km)
        svg.append(f'<line x1="{_coordonnees_svg(x)}" y1="{haut}" x2="{_coordonnees_svg(x)}" '
                   f'y2="{bas}" stroke="#CFCFCF" stroke-width="1"/>')

    indices = list(range(0, len(trace.points), max(1, len(trace.points) // 1200)))
    if indices[-1] != len(trace.points) - 1:
        indices.append(len(trace.points) - 1)
    coordonnees = [
        (x_km(trace.cum_gpx[i]), y_altitude(trace.eles[i]))
        for i in indices
    ]
    ligne = " ".join(
        ("M" if i == 0 else "L") + f"{_coordonnees_svg(x)} {_coordonnees_svg(y)}"
        for i, (x, y) in enumerate(coordonnees)
    )
    aire = (f"M{_coordonnees_svg(coordonnees[0][0])} {bas} "
            + " ".join(f"L{_coordonnees_svg(x)} {_coordonnees_svg(y)}" for x, y in coordonnees)
            + f" L{_coordonnees_svg(coordonnees[-1][0])} {bas} Z")
    svg.append(f'<path d="{aire}" fill="#FFF200" fill-opacity="0.75" stroke="none"/>')
    svg.append(f'<path d="{ligne}" fill="none" stroke="#C8B900" stroke-width="2"/>')
    svg.append(f'<rect x="{gauche}" y="{bas}" width="{droite - gauche}" height="45" fill="#111111"/>')

    for km in kms:
        x = x_km(km)
        label = f"{fr(km)} km" if km == distance else fr(km)
        ancrage = "start" if km == 0 else "end" if km == distance else "middle"
        svg.append(_texte(x, bas + 29, label, 14, fill="white", poids=700, ancrage=ancrage))

    derniers_x = [-math.inf, -math.inf]
    couleurs = {"depart": "#1688C9", "arrivee": "#111111", "col": "#D71920", "lieu": "#777777"}
    for index, marqueur in enumerate(marqueurs):
        x = x_km(marqueur["km"])
        disponibles = [n for n in range(2) if x - derniers_x[n] >= 110]
        if disponibles:
            niveau = disponibles[0]
        else:
            niveau = 0 if derniers_x[0] <= derniers_x[1] else 1
        derniers_x[niveau] = x
        y_label = 355 + niveau * 55
        x_label = x + 5 + niveau * 45
        couleur = couleurs[marqueur["type"]]
        svg.append(f'<line x1="{_coordonnees_svg(x)}" y1="430" x2="{_coordonnees_svg(x)}" '
                   f'y2="{bas}" stroke="{couleur}" stroke-width="1.4" stroke-dasharray="6 5"/>')
        svg.append(f'<circle cx="{_coordonnees_svg(x)}" cy="430" r="7" fill="{couleur}"/>')
        nom = str(marqueur["nom"])
        if len(nom) > 30:
            nom = nom[:29].rstrip() + "…"
        details = f"km {fr(marqueur['km'])}  •  {round(marqueur['altitude'])} m"
        svg.append(f'<line x1="{_coordonnees_svg(x)}" y1="{y_label}" '
                   f'x2="{_coordonnees_svg(x_label - 2)}" y2="{y_label}" '
                   f'stroke="{couleur}" stroke-width="1"/>')
        svg.append(f'<g transform="translate({_coordonnees_svg(x_label)} {y_label}) rotate(-90)">')
        svg.append(_texte(0, 0, nom, 16, poids=700))
        svg.append(_texte(0, 18, details, 12, fill="#555555"))
        if marqueur["detail"]:
            svg.append(_texte(0, 36, marqueur["detail"], 12, fill="#555555"))
        svg.append('</g>')

    legendes = [("depart", "Départ"), ("lieu", "Lieu principal"), ("col", "Col / côte"), ("arrivee", "Arrivée")]
    x_legende = gauche
    for type_lieu, label in legendes:
        svg.append(f'<circle cx="{x_legende}" cy="835" r="6" fill="{couleurs[type_lieu]}"/>')
        svg.append(_texte(x_legende + 12, 840, label, 13, fill="#555555"))
        x_legende += 190
    svg.append(_texte(droite, 840, "Kilomètres calculés depuis le GPX", 13,
                      fill="#555555", ancrage="end"))
    svg.extend(['</g>', '</svg>'])
    return "\n".join(svg)


def generer_fichier_profil(chemin_gpx: str | Path, fiche: dict, sortie: str | Path,
                           geocodage: bool = True) -> dict:
    points, waypoints = parse_gpx(str(chemin_gpx))
    lieux = [dict(lieu) for lieu in fiche.get("lieux", [])]
    diagnostic_geocodage = None
    if geocodage and lieux:
        lieux, diagnostic_geocodage = geocoder_lieux(lieux, points=points)
    profil = construire_profil(points, waypoints, lieux, fiche, diagnostic_geocodage)
    sortie = Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(generer_svg(profil), encoding="utf-8")
    diagnostic = profil["diagnostic"]
    diagnostic["fichier_svg"] = str(sortie)
    return diagnostic
