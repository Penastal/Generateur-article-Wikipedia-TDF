"""Rendu SVG des profils dans le style visuel du Tour de France."""

from __future__ import annotations

import base64
import html
import math
import textwrap
from pathlib import Path

from moteur_parcours import Trace, fr

JAUNE_TDF = "#FFC61E"
ORANGE_RELIEF = "#D5A800"
PIXELS_PAR_100M = 12
GRADUATION_ALTITUDE_M = 100
POLICE = "Univers Condensed, Arial, Helvetica, sans-serif"
HAUTEUR_BANDEAU_KM = 42
TAILLE_KM = 14
LARGEUR_PICTO = 36
HAUTEUR_PICTO = 23.5
ECART_PICTO_LABEL = 8
DOSSIER_ICONES = Path(__file__).resolve().parent / "icones"


def calculer_mise_en_page(altitudes: list[float]) -> dict:
    altitude_max = max(altitudes)
    y_min = 0
    y_max = math.ceil(altitude_max / GRADUATION_ALTITUDE_M) * GRADUATION_ALTITUDE_M
    if y_max <= y_min:
        y_max = y_min + GRADUATION_ALTITUDE_M
    intervalles = int((y_max - y_min) / GRADUATION_ALTITUDE_M)
    bas = max(600, 400 + intervalles * PIXELS_PAR_100M)
    return {
        "y_min": y_min,
        "y_max": y_max,
        "bas": bas,
        "hauteur": bas + 130,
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


def _nom_vertical(nom: str, maximum: int = 36) -> str:
    texte = str(nom).upper()
    if len(texte) <= maximum:
        return texte
    return texte[:maximum - 1].rstrip() + "…"


def _image_icone(nom: str, x: float, y: float) -> str:
    donnees = base64.b64encode((DOSSIER_ICONES / f"{nom}.png").read_bytes()).decode("ascii")
    return (f'<image x="{_coordonnees(x)}" y="{_coordonnees(y)}" '
            f'width="{LARGEUR_PICTO}" height="{HAUTEUR_PICTO}" '
            f'xlink:href="data:image/png;base64,{donnees}"/>')


def _image_col(categorie: str, x: float, y: float) -> str:
    nom = categorie if categorie in ("HC", "1", "2", "3", "4") else "Montagne"
    return _image_icone(nom, x, y)


def _etiquettes(marqueurs: list[dict], x_km, y_altitude, gauche: float, droite: float):
    occupations = []
    candidats = [(0, 0)]
    candidats.extend((dx, 0) for dx in (42, -42, 84, -84, 126, -126))
    for dy in (-50, -100, -150, -200, -250):
        candidats.extend((dx, dy) for dx in (0, 42, -42, 84, -84))
    for marqueur in sorted(marqueurs, key=lambda item: item["km"]):
        if marqueur["type"] in ("depart", "arrivee"):
            continue
        nom = _nom_vertical(marqueur["nom"])
        altitude = f"{round(marqueur['altitude'])} m"
        detail = str(marqueur.get("detail") or "")
        offset_nom = len(altitude) * 7.4 + 8
        longueur = offset_nom + len(nom) * 8.4 + 4
        x = x_km(marqueur["km"])
        y_courbe = y_altitude(marqueur["altitude"])
        meilleur_score = None
        meilleur_placement = None
        for dx, dy in candidats:
            label_x = min(max(x + dx, gauche + 18), droite - 18)
            deporte = abs(label_x - x) > 2
            label_y = y_courbe - (60 if deporte else 18) + dy
            placement = {
                "marqueur": marqueur,
                "x": x,
                "label_x": label_x,
                "label_y": label_y,
                "nom": nom,
                "altitude": altitude,
                "offset_nom": offset_nom,
                "gauche": label_x - (20 if marqueur["type"] == "col" else 16),
                "droite": label_x + (
                    22 if detail else (20 if marqueur["type"] == "col" else 6)
                ),
                "haut_texte": label_y - longueur,
                "haut": label_y - longueur - (
                    HAUTEUR_PICTO + ECART_PICTO_LABEL
                    if marqueur["type"] == "col" else 0
                ),
                "bas": label_y + 4,
            }
            collisions = [
                autre for autre in occupations
                if not (
                    placement["droite"] + 4 <= autre["gauche"]
                    or placement["gauche"] - 4 >= autre["droite"]
                    or placement["bas"] + 4 <= autre["haut"]
                    or placement["haut"] - 4 >= autre["bas"]
                )
            ]
            score = (len(collisions), abs(dx) + abs(dy) * 0.25)
            if meilleur_score is None or score < meilleur_score:
                meilleur_score = score
                meilleur_placement = placement
            if not collisions:
                break
        occupations.append(meilleur_placement)
        yield meilleur_placement


def generer_svg_tour(profil: dict) -> str:
    trace: Trace = profil["trace"]
    marqueurs = profil["marqueurs"]
    mise_en_page = calculer_mise_en_page(trace.eles)
    largeur = 1400
    gauche, droite = 100, 1300
    bas = mise_en_page["bas"]
    y_min = mise_en_page["y_min"]
    y_max = mise_en_page["y_max"]
    distance = trace.longueur

    def x_km(km: float) -> float:
        return gauche + km / distance * (droite - gauche) if distance else gauche

    def y_altitude(altitude: float) -> float:
        return altitude_vers_y(altitude, y_min, bas)

    etiquettes = list(_etiquettes(marqueurs, x_km, y_altitude, gauche, droite))
    if etiquettes:
        haut_min = min(etiquette["haut"] for etiquette in etiquettes)
        decalage = max(0, math.ceil(150 - haut_min))
        if decalage:
            bas += decalage
            etiquettes = list(_etiquettes(marqueurs, x_km, y_altitude, gauche, droite))
    hauteur = math.ceil(bas + 130)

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
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{largeur}" height="{hauteur}" viewBox="0 0 {largeur} {hauteur}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<path id="crochet-gauche" d="M{_coordonnees(gauche + 20)} 6 '
        f'H{_coordonnees(gauche - 6)} V{_coordonnees(hauteur - 6)} '
        f'H{_coordonnees(gauche + 20)}" fill="none" stroke="#C8C8C8" stroke-width="2"/>',
        f'<path id="crochet-droit" d="M{_coordonnees(droite - 20)} 6 '
        f'H{_coordonnees(droite + 6)} V{_coordonnees(hauteur - 6)} '
        f'H{_coordonnees(droite - 20)}" fill="none" stroke="#C8C8C8" stroke-width="2"/>',
        f'<defs><clipPath id="zone-relief" clipPathUnits="userSpaceOnUse"><path d="{aire}"/></clipPath></defs>',
        f'<g font-family="{POLICE}">',
        f'<path id="silhouette-relief" d="{aire}" fill="{JAUNE_TDF}" stroke="none"/>',
    ]

    nb_y = int((y_max - y_min) / GRADUATION_ALTITUDE_M)
    graduations = [
        (y_min + i * GRADUATION_ALTITUDE_M, y_altitude(y_min + i * GRADUATION_ALTITUDE_M))
        for i in range(nb_y + 1)
    ]
    svg.append(f'<g id="graduations-altitude" clip-path="url(#zone-relief)" '
               f'stroke="{ORANGE_RELIEF}" stroke-width="1">')
    for _, y in graduations:
        svg.append(f'<line x1="{gauche}" y1="{_coordonnees(y)}" x2="{droite}" '
                   f'y2="{_coordonnees(y)}"/>')
    svg.append('</g>')
    for altitude, y in graduations:
        if altitude == 0:
            continue
        svg.append(_texte(gauche - 12, y + 4, f"{round(altitude)} m", 11,
                          fill="#777777", ancrage="end"))
    svg.append(f'<path d="{ligne}" fill="none" stroke="{ORANGE_RELIEF}" stroke-width="1.6"/>')

    for marqueur in marqueurs:
        if marqueur["type"] not in ("depart", "arrivee"):
            continue
        depart = marqueur["type"] == "depart"
        x = gauche if depart else droite
        ancrage = "start" if depart else "end"
        lignes = _lignes_nom(marqueur["nom"], 30, 2)
        y = 34
        for ligne_nom in lignes:
            svg.append(_texte(x, y, ligne_nom, 30, poids=700, ancrage=ancrage))
            y += 30
        y -= 6
        svg.append(_texte(x, y, f"{round(marqueur['altitude'])} m", 16,
                          fill="#444444", ancrage=ancrage))
        if depart:
            svg.append(_image_icone("depart", x, y + 12))
        else:
            svg.append(_image_icone("arrivee", x - LARGEUR_PICTO, y + 12))

    for etiquette in etiquettes:
        marqueur = etiquette["marqueur"]
        x = etiquette["x"]
        label_x = etiquette["label_x"]
        label_y = etiquette["label_y"]
        y_courbe = y_altitude(marqueur["altitude"])
        couleur = "#D71920" if marqueur["type"] == "col" else "#777777"
        if abs(label_x - x) > 2:
            y_coude = label_y + 12
            decroche = (f"M{_coordonnees(label_x)} {_coordonnees(label_y + 4)} "
                        f"L{_coordonnees(label_x)} {_coordonnees(y_coude)} "
                        f"L{_coordonnees(x)} {_coordonnees(y_coude)}")
            svg.append(f'<path class="decroche-etiquette" d="{decroche}" fill="none" '
                       f'stroke="{couleur}" stroke-width="1.2"/>')
            liaison = (f"M{_coordonnees(x)} {_coordonnees(y_coude)} "
                       f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
        else:
            liaison = (f"M{_coordonnees(x)} {_coordonnees(label_y + 4)} "
                       f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
        svg.append(f'<path class="liaison-point" d="{liaison}" fill="none" stroke="{couleur}" '
                   'stroke-width="1.2" stroke-dasharray="4 4"/>')
        if marqueur["type"] == "col":
            svg.append(_image_col(
                str(marqueur.get("categorie_col") or ""),
                label_x - LARGEUR_PICTO / 2,
                etiquette["haut_texte"] - HAUTEUR_PICTO - ECART_PICTO_LABEL,
            ))
        svg.append(f'<g transform="translate({_coordonnees(label_x)} {_coordonnees(label_y)}) rotate(-90)">')
        svg.append(_texte(0, 0, etiquette["altitude"], 12, poids=400))
        svg.append(_texte(etiquette["offset_nom"], 0, etiquette["nom"], 13, poids=400))
        if marqueur["detail"]:
            svg.append(_texte(0, 18, marqueur["detail"], 11, fill="#D71920"))
        svg.append('</g>')

    svg.append(f'<rect x="{gauche}" y="{bas}" width="{droite - gauche}" '
               f'height="{HAUTEUR_BANDEAU_KM}" fill="#111111"/>')
    svg.append(_texte(gauche - 12, bas + 28, "0", 14,
                      fill="#777777", ancrage="end"))
    derniers_x = [-math.inf, -math.inf]
    for index, marqueur in enumerate(sorted(marqueurs, key=lambda item: item["km"])):
        if marqueur["type"] in ("depart", "arrivee"):
            continue
        x = x_km(marqueur["km"])
        rangee = 0 if x - derniers_x[0] >= 56 else 1
        if x - derniers_x[rangee] < 56:
            rangee = index % 2
        derniers_x[rangee] = x
        svg.append(_texte(x, bas + 16 + rangee * 18, fr(marqueur["km"]), TAILLE_KM,
                          fill=JAUNE_TDF, poids=700, ancrage="middle"))
    svg.append(_texte(gauche, bas + 105, "0", 18, poids=700))
    svg.append(_texte(droite, bas + 105, f"{fr(distance)} km", 20, poids=700, ancrage="end"))
    svg.append(_texte((gauche + droite) / 2, bas + 105, "Kilomètres calculés depuis le GPX",
                      12, fill="#777777", ancrage="middle"))
    svg.extend(['</g>', '</svg>'])
    return "\n".join(svg)
