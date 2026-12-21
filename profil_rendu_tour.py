"""Rendu SVG des profils dans le style visuel du Tour de France."""

from __future__ import annotations

import html
import math
import textwrap

from moteur_parcours import Trace, fr

JAUNE_TDF = "#FFC61E"
PIXELS_PAR_100M = 40
GRADUATION_ALTITUDE_M = 100
POLICE = "Eurostyle, Arial, Helvetica, sans-serif"


def calculer_mise_en_page(altitudes: list[float]) -> dict:
    altitude_min = min(altitudes)
    altitude_max = max(altitudes)
    y_min = math.floor(altitude_min / GRADUATION_ALTITUDE_M) * GRADUATION_ALTITUDE_M
    y_max = math.ceil(altitude_max / GRADUATION_ALTITUDE_M) * GRADUATION_ALTITUDE_M
    if y_max <= y_min:
        y_max = y_min + GRADUATION_ALTITUDE_M
    intervalles = int((y_max - y_min) / GRADUATION_ALTITUDE_M)
    bas = max(600, 400 + intervalles * PIXELS_PAR_100M)
    return {
        "y_min": y_min,
        "y_max": y_max,
        "bas": bas,
        "hauteur": bas + 150,
        "pas_altitude": GRADUATION_ALTITUDE_M,
        "pixels_par_100m": PIXELS_PAR_100M,
    }


def altitude_vers_y(altitude: float, y_min: float, bas: float) -> float:
    return bas - (altitude - y_min) / GRADUATION_ALTITUDE_M * PIXELS_PAR_100M


def _coordonnees(value: float) -> str:
    return f"{value:.1f}"


def _texte(x: float, y: float, valeur: str, taille: int = 14,
           fill: str = "#222222", poids: int = 400, ancrage: str = "start") -> str:
    return (f'<text x="{_coordonnees(x)}" y="{_coordonnees(y)}" '
            f'font-size="{taille}" fill="{fill}" font-weight="{poids}" '
            f'text-anchor="{ancrage}">{html.escape(str(valeur))}</text>')


def _lignes_nom(nom: str, largeur: int = 20, maximum: int = 3) -> list[str]:
    lignes = textwrap.wrap(
        str(nom).upper(), width=largeur,
        break_long_words=False, break_on_hyphens=False,
    ) or [""]
    if len(lignes) > maximum:
        lignes = lignes[:maximum]
        lignes[-1] += "…"
    return lignes


def _drapeau_depart(x: float, y: float) -> list[str]:
    return [
        f'<path d="M{_coordonnees(x)} {_coordonnees(y)} l34 8 -9 24 -25 -8 Z" fill="#1688C9"/>',
        f'<path d="M{_coordonnees(x + 8)} {_coordonnees(y + 7)} l16 5 -6 9 -10 -5 Z" fill="white"/>',
    ]


def _drapeau_arrivee(x: float, y: float) -> list[str]:
    svg = [f'<g transform="translate({_coordonnees(x)} {_coordonnees(y)}) skewX(-12)">',
           '<rect width="36" height="25" fill="white" stroke="#111111" stroke-width="1"/>']
    for ligne in range(4):
        for colonne in range(6):
            if (ligne + colonne) % 2 == 0:
                svg.append(f'<rect x="{colonne * 6}" y="{ligne * 6.25}" width="6" height="6.25" fill="#111111"/>')
    svg.append('</g>')
    return svg


def _drapeau_col(x: float, y: float) -> str:
    return (f'<path d="M{_coordonnees(x)} {_coordonnees(y)} l24 5 -8 15 -16 -5 Z" '
            'fill="#D71920"/>')


def _etiquettes(marqueurs: list[dict], x_km, y_altitude, gauche: float, droite: float):
    occupations = []
    for index, marqueur in enumerate(marqueurs):
        if marqueur["type"] in ("depart", "arrivee"):
            continue
        lignes = _lignes_nom(marqueur["nom"], 19, 3)
        largeur = max(64, max(len(ligne) for ligne in lignes) * 7.4 + 18)
        x = x_km(marqueur["km"])
        centre = min(max(x, gauche + largeur / 2), droite - largeur / 2)
        niveau = index % 3
        for candidat in range(3):
            libre = all(
                centre + largeur / 2 < autre["gauche"] - 10
                or centre - largeur / 2 > autre["droite"] + 10
                for autre in occupations if autre["niveau"] == candidat
            )
            if libre:
                niveau = candidat
                break
        y_courbe = y_altitude(marqueur["altitude"])
        bas_label = y_courbe - 18 - niveau * 95
        hauteur_label = 16 * (1 + len(lignes) + bool(marqueur["detail"]))
        haut_label = bas_label - hauteur_label
        occupations.append({
            "niveau": niveau,
            "gauche": centre - largeur / 2,
            "droite": centre + largeur / 2,
        })
        yield marqueur, x, centre, haut_label, bas_label, lignes


def generer_svg_tour(profil: dict) -> str:
    trace: Trace = profil["trace"]
    marqueurs = profil["marqueurs"]
    mise_en_page = calculer_mise_en_page(trace.eles)
    largeur = 1400
    hauteur = mise_en_page["hauteur"]
    gauche, droite = 100, 1300
    bas = mise_en_page["bas"]
    y_min = mise_en_page["y_min"]
    y_max = mise_en_page["y_max"]
    distance = trace.longueur

    def x_km(km: float) -> float:
        return gauche + km / distance * (droite - gauche) if distance else gauche

    def y_altitude(altitude: float) -> float:
        return altitude_vers_y(altitude, y_min, bas)

    indices = list(range(0, len(trace.points), max(1, len(trace.points) // 1200)))
    if indices[-1] != len(trace.points) - 1:
        indices.append(len(trace.points) - 1)
    coordonnees = [(x_km(trace.cum_gpx[i]), y_altitude(trace.eles[i])) for i in indices]
    ligne = " ".join(
        ("M" if i == 0 else "L") + f"{_coordonnees(x)} {_coordonnees(y)}"
        for i, (x, y) in enumerate(coordonnees)
    )
    aire = (f"M{_coordonnees(coordonnees[0][0])} {bas} "
            + " ".join(f"L{_coordonnees(x)} {_coordonnees(y)}" for x, y in coordonnees)
            + f" L{_coordonnees(coordonnees[-1][0])} {bas} Z")

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{largeur}" height="{hauteur}" '
        f'viewBox="0 0 {largeur} {hauteur}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<g font-family="{POLICE}">',
        f'<path d="{aire}" fill="{JAUNE_TDF}" stroke="none"/>',
    ]

    nb_y = int((y_max - y_min) / GRADUATION_ALTITUDE_M)
    for i in range(nb_y + 1):
        altitude = y_min + i * GRADUATION_ALTITUDE_M
        y = y_altitude(altitude)
        svg.append(f'<line x1="{gauche}" y1="{_coordonnees(y)}" x2="{droite}" '
                   f'y2="{_coordonnees(y)}" stroke="#D9D9D9" stroke-width="1"/>')
        svg.append(_texte(gauche - 12, y + 4, f"{round(altitude)} m", 11,
                          fill="#777777", ancrage="end"))
    svg.append(f'<path d="{ligne}" fill="none" stroke="#D5A800" stroke-width="1.6"/>')

    for marqueur in marqueurs:
        if marqueur["type"] not in ("depart", "arrivee"):
            continue
        depart = marqueur["type"] == "depart"
        x = gauche if depart else droite
        ancrage = "start" if depart else "end"
        lignes = _lignes_nom(marqueur["nom"], 30, 2)
        y = 30
        for ligne_nom in lignes:
            svg.append(_texte(x, y, ligne_nom, 23, poids=700, ancrage=ancrage))
            y += 26
        svg.append(_texte(x, y, f"{round(marqueur['altitude'])} m", 14,
                          fill="#444444", ancrage=ancrage))
        if depart:
            svg.extend(_drapeau_depart(x, y + 14))
        else:
            svg.extend(_drapeau_arrivee(x - 36, y + 14))

    for marqueur, x, centre, haut_label, bas_label, lignes in _etiquettes(
        marqueurs, x_km, y_altitude, gauche, droite,
    ):
        y_courbe = y_altitude(marqueur["altitude"])
        couleur = "#D71920" if marqueur["type"] == "col" else "#777777"
        if abs(centre - x) > 2:
            y_coude = bas_label + 12
            connecteur = (f"M{_coordonnees(centre)} {_coordonnees(bas_label + 4)} "
                          f"L{_coordonnees(centre)} {_coordonnees(y_coude)} "
                          f"L{_coordonnees(x)} {_coordonnees(y_coude)} "
                          f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
        else:
            connecteur = (f"M{_coordonnees(x)} {_coordonnees(bas_label + 4)} "
                          f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
        svg.append(f'<path d="{connecteur}" fill="none" stroke="{couleur}" '
                   'stroke-width="1.2" stroke-dasharray="4 4"/>')
        if marqueur["type"] == "col":
            svg.append(_drapeau_col(x, bas_label + 4))
        svg.append(_texte(centre, haut_label + 12, f"{round(marqueur['altitude'])} m",
                          12, poids=700, ancrage="middle"))
        for i, ligne_nom in enumerate(lignes):
            svg.append(_texte(centre, haut_label + 28 + i * 15, ligne_nom,
                              13, poids=700, ancrage="middle"))
        if marqueur["detail"]:
            svg.append(_texte(centre, bas_label - 2, marqueur["detail"], 11,
                              fill="#D71920", ancrage="middle"))

    svg.append(f'<rect x="{gauche}" y="{bas}" width="{droite - gauche}" height="55" fill="#111111"/>')
    derniers_x = [-math.inf, -math.inf]
    for index, marqueur in enumerate(sorted(marqueurs, key=lambda item: item["km"])):
        if marqueur["type"] in ("depart", "arrivee"):
            continue
        x = x_km(marqueur["km"])
        rangee = 0 if x - derniers_x[0] >= 48 else 1
        if x - derniers_x[rangee] < 48:
            rangee = index % 2
        derniers_x[rangee] = x
        svg.append(_texte(x, bas + 20 + rangee * 22, fr(marqueur["km"]), 12,
                          fill=JAUNE_TDF, poids=700, ancrage="middle"))
    svg.append(_texte(gauche, bas + 125, "0", 16, poids=700))
    svg.append(_texte(droite, bas + 125, f"{fr(distance)} km", 18, poids=700, ancrage="end"))
    svg.append(_texte((gauche + droite) / 2, bas + 125, "Kilomètres calculés depuis le GPX",
                      12, fill="#777777", ancrage="middle"))
    svg.extend(['</g>', '</svg>'])
    return "\n".join(svg)
