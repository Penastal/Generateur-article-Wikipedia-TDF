"""Rendu SVG des profils dans le style visuel du Tour de France."""

from __future__ import annotations

import base64
import html
import math
import re
import textwrap
from bisect import bisect_left
from pathlib import Path
from statistics import mean

from moteur_parcours import Trace, fr

JAUNE_TDF = "#FFC61E"
ORANGE_RELIEF = "#D5A800"
PIXELS_PAR_100M = 12
GRADUATION_ALTITUDE_M = 100
POLICE = "Univers Condensed, Roboto Condensed, Arial Narrow, Arial, Helvetica, sans-serif"
HAUTEUR_BANDEAU_KM = 42
ECART_KM_BANDEAU = 40
INTERLIGNE_KM = 18
HAUTEUR_TERRITOIRES = 40
EPAISSEUR_FRONTIERE_TERRITOIRE = 2
EPAISSEUR_LIAISON = 1.5
MARGE_COLLISION_HORIZONTALE = 2
TAILLE_KM = 14
ECHELLE_TERRITOIRE = 1.3
TAILLE_TERRITOIRE = 14 * ECHELLE_TERRITOIRE
ECHELLE_PICTO = 1.15
LARGEUR_PICTO = 36 * ECHELLE_PICTO
HAUTEUR_PICTO = 23.5 * ECHELLE_PICTO
ECART_PICTO_LABEL = 2
ECART_ALTITUDE_NOM = 2
EPAISSEUR_CROCHET = 4
LISSAGE_RENDU_POINTS = 15
ECART_LABEL_PROFIL = 50
TAILLE_NOM_ETIQUETTE = 17
TAILLE_ALTITUDE_ETIQUETTE = 16
TAILLE_NOM_EXTREMITE = 40
TAILLE_SOUS_TEXTE_EXTREMITE = 25
INTERLIGNE_NOM_EXTREMITE = 42
INTERLIGNE_SOUS_TEXTE_EXTREMITE = 32
TAILLE_ALTITUDE_EXTREMITE = 22
ECART_ALTITUDE_EXTREMITE = 34
TAILLE_BORNES_DISTANCE = 26
MARGE_EXTREMITE = 10
POIDS_EXTREMITE = 900
CONTOUR_EXTREMITE = 1.2
RATIO_CENTRE_TEXTE_VERTICAL = 0.35
RATIO_LARGEUR_TEXTE = 0.62
LARGEUR_EXTREMITE_COMPOSEE = 30
PARTICULES_NOM = {
    "au", "aux", "d", "de", "des", "du", "en", "l", "la", "le", "les", "sous", "sur",
}
LARGEURS_CARACTERES = {
    caractere: ratio
    for ratio, caracteres in (
        (0.17, "'"),
        (0.19, "’"),
        (0.20, ","),
        (0.23, " "),
        (0.25, "I-ÎÏ"),
        (0.26, "."),
        (0.31, "("),
        (0.32, ")"),
        (0.37, "/"),
        (0.48, "FJL"),
        (0.49, "0123456789"),
        (0.50, "EÉÈÊ"),
        (0.52, "STYZ"),
        (0.53, "R"),
        (0.55, "BKPX"),
        (0.56, "UVÙÛÜ"),
        (0.57, "CDÇ"),
        (0.58, "AÀÂÄ"),
        (0.59, "G"),
        (0.60, "OQÔÖ"),
        (0.62, "HN"),
        (0.63, "%"),
        (0.75, "m"),
        (0.76, "MW"),
        (0.81, "Æ"),
        (0.83, "Œ"),
    )
    for caractere in caracteres
}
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


def _lisser_altitudes_rendu(altitudes: list[float]) -> list[float]:
    demi_fenetre = LISSAGE_RENDU_POINTS // 2
    return [
        mean(altitudes[max(0, i - demi_fenetre):min(len(altitudes), i + demi_fenetre + 1)])
        for i in range(len(altitudes))
    ]


def _altitude_rendu_a_km(cum: list[float], altitudes: list[float], km: float) -> float:
    i = bisect_left(cum, km)
    if i <= 0:
        return altitudes[0]
    if i >= len(cum):
        return altitudes[-1]
    span = cum[i] - cum[i - 1]
    if span <= 0:
        return altitudes[i]
    ratio = min(max((km - cum[i - 1]) / span, 0.0), 1.0)
    return altitudes[i - 1] + ratio * (altitudes[i] - altitudes[i - 1])


def _coordonnees(value: float) -> str:
    return f"{value:.1f}"


def _largeur_texte(valeur: str, taille: float) -> float:
    return sum(LARGEURS_CARACTERES.get(c, 0.55) for c in str(valeur)) * taille


def _texte(x: float, y: float, valeur: str, taille: float = 14,
           fill: str = "#222222", poids: int = 400, ancrage: str = "start",
           contour: float = 0) -> str:
    contour_svg = (
        f' stroke="{fill}" stroke-width="{_coordonnees(contour)}" stroke-linejoin="round"'
        if contour else ""
    )
    return (f'<text x="{_coordonnees(x)}" y="{_coordonnees(y)}" '
            f'font-size="{taille}" fill="{fill}" font-weight="{poids}" '
            f'text-anchor="{ancrage}"{contour_svg}>{html.escape(str(valeur))}</text>')


def _casse_titre(valeur: str) -> str:
    morceaux = re.split(r"(\s+|-|'|’)", str(valeur).strip().lower())
    premier_mot = True
    for index, morceau in enumerate(morceaux):
        if not morceau or morceau.isspace() or morceau in {"-", "'", "’"}:
            continue
        if premier_mot or morceau not in PARTICULES_NOM:
            morceaux[index] = morceau[:1].upper() + morceau[1:]
        premier_mot = False
    return "".join(morceaux)


def _lignes_nom(nom: str, largeur: int = 20, maximum: int = 3,
                majuscules: bool = True) -> list[str]:
    texte = str(nom).upper() if majuscules else _casse_titre(nom)
    lignes = textwrap.wrap(
        texte, width=largeur,
        break_long_words=False, break_on_hyphens=False,
    ) or [""]
    if len(lignes) > maximum:
        lignes = lignes[:maximum]
        lignes[-1] += "…"
    return lignes


def _lignes_extremite(nom: str) -> list[str]:
    parties = re.split(r"\s+-\s+", str(nom).strip(), maxsplit=1)
    if len(parties) == 1:
        return _lignes_nom(nom, 20, 2)
    lignes = []
    for index, partie in enumerate(parties):
        lignes.extend(_lignes_nom(
            partie, LARGEUR_EXTREMITE_COMPOSEE, 3, majuscules=index == 0,
        ))
    if len(lignes) > 3:
        lignes = lignes[:3]
        lignes[-1] += "…"
    return lignes


def _lignes_territoire(nom: str, largeur: float) -> list[str]:
    largeur_caracteres = max(1, int(
        (largeur - 8) / (TAILLE_TERRITOIRE * RATIO_LARGEUR_TEXTE)
    ))
    lignes = textwrap.wrap(
        str(nom).upper(), width=largeur_caracteres,
        break_long_words=False, break_on_hyphens=True,
    ) or [""]
    if len(lignes) > 2:
        lignes = lignes[:2]
        lignes[-1] += "…"
    return lignes


def _placements_kilometres(marqueurs: list[dict], x_km) -> list[tuple[dict, float, int]]:
    derniers_x = []
    placements = []
    for marqueur in sorted(marqueurs, key=lambda item: item["km"]):
        if marqueur["type"] in ("depart", "arrivee"):
            continue
        x = x_km(marqueur["km"])
        rangee = next(
            (index for index, dernier in enumerate(derniers_x)
             if x - dernier >= ECART_KM_BANDEAU),
            None,
        )
        if rangee is None:
            rangee = len(derniers_x)
            derniers_x.append(-math.inf)
        derniers_x[rangee] = x
        placements.append((marqueur, x, rangee))
    return placements


def _placements_territoires(segments: list[dict], x_km) -> tuple[list[dict], int]:
    placements = []
    niveaux = []
    for index, segment in enumerate(segments):
        debut = x_km(segment["km_debut"])
        fin = x_km(segment["km_fin"])
        lignes = _lignes_territoire(segment["nom"], fin - debut)
        x_texte = debut + (2 if index == 0 else 5)
        largeur = max(
            _largeur_texte(ligne, TAILLE_TERRITOIRE) for ligne in lignes
        )
        placement = {
            "index": index,
            "debut": debut,
            "lignes": lignes,
            "x_texte": x_texte,
            "gauche": x_texte,
            "droite": x_texte + largeur,
        }
        niveau = 0
        while True:
            if niveau == len(niveaux):
                niveaux.append([])
            if not any(
                placement["gauche"] < autre["droite"] + 2
                and placement["droite"] + 2 > autre["gauche"]
                for autre in niveaux[niveau]
            ):
                break
            niveau += 1
        placement["niveau"] = niveau
        niveaux[niveau].append(placement)
        placements.append(placement)
    return placements, len(niveaux)


def _svg_territoires(placements: list[dict], nb_niveaux: int, bas: float,
                     hauteur_bandeau: float) -> list[str]:
    haut = bas + hauteur_bandeau
    hauteur = HAUTEUR_TERRITOIRES * nb_niveaux
    svg = ['<g id="territoires-traverses">']
    for placement in placements:
        index = placement["index"]
        debut = placement["debut"]
        if index:
            svg.append(
                f'<line class="frontiere-territoire" x1="{_coordonnees(debut)}" '
                f'y1="{_coordonnees(haut)}" x2="{_coordonnees(debut)}" '
                f'y2="{_coordonnees(haut + hauteur)}" '
                f'stroke="#777777" stroke-width="{EPAISSEUR_FRONTIERE_TERRITOIRE}"/>'
            )
        lignes = placement["lignes"]
        y = (
            haut + placement["niveau"] * HAUTEUR_TERRITOIRES
            + (26 if len(lignes) == 1 else 16)
        )
        for ligne in lignes:
            svg.append(_texte(
                placement["x_texte"], y, ligne,
                TAILLE_TERRITOIRE, fill="#777777",
            ))
            y += 19
    svg.append('</g>')
    return svg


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


def _etiquettes(marqueurs: list[dict], x_km, y_profile, gauche: float, droite: float):
    candidats_horizontaux = [(0, 0)]
    candidats_horizontaux.extend((dx, 0) for dx in (-42, 42, -84, 84, -126, 126))
    candidats_cols = list(candidats_horizontaux)
    for dy in (-50, -100, -150, -200, -250):
        candidats_cols.extend((dx, dy) for dx in (0, -42, 42, -84, 84))

    def candidats_pour(marqueur: dict) -> list[dict]:
        nom = _nom_vertical(marqueur["nom"])
        altitude = f"{round(marqueur['altitude'])} m"
        detail = str(marqueur.get("detail") or "")
        offset_nom = (
            _largeur_texte(altitude, TAILLE_ALTITUDE_ETIQUETTE)
            + ECART_ALTITUDE_NOM
        )
        longueur_nom = _largeur_texte(nom, TAILLE_NOM_ETIQUETTE)
        longueur = offset_nom + longueur_nom + 4
        x = x_km(marqueur["km"])
        y_courbe = y_profile(marqueur["km"])
        est_col = marqueur["type"] == "col"
        candidats = candidats_cols if est_col else candidats_horizontaux
        placements = []
        for dx, dy in candidats:
            label_x = min(max(x + dx, gauche + 18), droite - 18)
            deporte = abs(label_x - x) > 2
            label_y = (
                y_courbe - (60 if deporte else ECART_LABEL_PROFIL) + dy
                if est_col else y_courbe - ECART_LABEL_PROFIL
            )
            placements.append({
                "marqueur": marqueur,
                "x": x,
                "label_x": label_x,
                "label_y": label_y,
                "nom": nom,
                "altitude": altitude,
                "offset_nom": offset_nom,
                "gauche": label_x - (22 if est_col else 16),
                "droite": label_x + (22 if detail or est_col else 7),
                "fin_nom": label_y - offset_nom - longueur_nom,
                "haut_texte": label_y - longueur,
                "haut": label_y - longueur - (
                    HAUTEUR_PICTO + ECART_PICTO_LABEL if est_col else 0
                ),
                "bas": label_y + 4,
                "cout": abs(dx) + abs(dy) * 0.25,
            })
        return placements

    def collision(a: dict, b: dict) -> bool:
        return not (
            a["droite"] + MARGE_COLLISION_HORIZONTALE <= b["gauche"]
            or a["gauche"] - MARGE_COLLISION_HORIZONTALE >= b["droite"]
            or a["bas"] + 4 <= b["haut"]
            or a["haut"] - 4 >= b["bas"]
        )

    def ordre_invalide(a: dict, b: dict) -> bool:
        chevauchement_vertical = not (
            a["bas"] + 4 <= b["haut"] or b["bas"] + 4 <= a["haut"]
        )
        return chevauchement_vertical and a["label_x"] > b["label_x"] + 0.01

    def chemin_valide(chemin: list[dict]) -> bool:
        return all(
            not collision(a, b) and not ordre_invalide(a, b)
            for index, a in enumerate(chemin)
            for b in chemin[index + 1:]
        )

    tries = sorted(
        (m for m in marqueurs if m["type"] not in ("depart", "arrivee")),
        key=lambda item: item["km"],
    )
    tous_les_candidats = [candidats_pour(marqueur) for marqueur in tries]
    if tous_les_candidats:
        etats = {
            index: (placement["cout"], [placement])
            for index, placement in enumerate(tous_les_candidats[0])
        }
        for courants in tous_les_candidats[1:]:
            suivants = {}
            for index, actuel in enumerate(courants):
                meilleur = None
                for cout, chemin in etats.values():
                    precedent = chemin[-1]
                    if collision(precedent, actuel) or ordre_invalide(precedent, actuel):
                        continue
                    candidat = (cout + actuel["cout"], chemin + [actuel])
                    if meilleur is None or candidat[0] < meilleur[0]:
                        meilleur = candidat
                if meilleur is not None:
                    suivants[index] = meilleur
            if not suivants:
                etats = {}
                break
            etats = suivants
        if etats:
            chemin = min(etats.values(), key=lambda item: item[0])[1]
            if chemin_valide(chemin):
                yield from chemin
                return

    occupations = []
    for marqueur, candidats in reversed(list(zip(tries, tous_les_candidats))):
        meilleur_score = None
        meilleur_placement = None
        for placement in candidats:
            collisions = [autre for autre in occupations if collision(placement, autre)]
            score = (len(collisions), placement["cout"])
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
    territoires = profil.get("territoires") or []
    altitudes_rendu = _lisser_altitudes_rendu(trace.eles)
    mise_en_page = calculer_mise_en_page(altitudes_rendu)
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

    def y_profile(km: float) -> float:
        altitude = _altitude_rendu_a_km(trace.cum_gpx, altitudes_rendu, km)
        return y_altitude(altitude)

    etiquettes = list(_etiquettes(marqueurs, x_km, y_profile, gauche, droite))
    if etiquettes:
        haut_min = min(etiquette["haut"] for etiquette in etiquettes)
        decalage = max(0, math.ceil(150 - haut_min))
        if decalage:
            bas += decalage
            etiquettes = list(_etiquettes(marqueurs, x_km, y_profile, gauche, droite))
    placements_kilometres = _placements_kilometres(marqueurs, x_km)
    nb_rangees = max(
        (rangee + 1 for _, _, rangee in placements_kilometres), default=0,
    )
    hauteur_bandeau = (
        HAUTEUR_BANDEAU_KM + max(0, nb_rangees - 2) * INTERLIGNE_KM
    )
    surplus_bandeau = hauteur_bandeau - HAUTEUR_BANDEAU_KM
    placements_territoires, nb_niveaux_territoires = (
        _placements_territoires(territoires, x_km) if territoires else ([], 0)
    )
    surplus_territoires = (
        HAUTEUR_TERRITOIRES * max(0, nb_niveaux_territoires - 1)
        if territoires else 0
    )
    hauteur = math.ceil(
        bas + (135 if territoires else 130) + surplus_bandeau + surplus_territoires
    )

    indices = list(range(0, len(trace.points), max(1, len(trace.points) // 1200)))
    if indices[-1] != len(trace.points) - 1:
        indices.append(len(trace.points) - 1)
    coordonnees = [(x_km(trace.cum_gpx[i]), y_altitude(altitudes_rendu[i])) for i in indices]
    ligne = " ".join(
        ("M" if i == 0 else "L") + f"{_coordonnees(x)} {_coordonnees(y)}"
        for i, (x, y) in enumerate(coordonnees)
    )
    aire = (f"M{_coordonnees(coordonnees[0][0])} {bas} "
            + " ".join(f"L{_coordonnees(x)} {_coordonnees(y)}" for x, y in coordonnees)
            + f" L{_coordonnees(coordonnees[-1][0])} {bas} Z")
    crochet_gauche_x = gauche - EPAISSEUR_CROCHET / 2
    crochet_droit_x = droite + EPAISSEUR_CROCHET / 2

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{largeur}" height="{hauteur}" viewBox="0 0 {largeur} {hauteur}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<path id="crochet-gauche" d="M{_coordonnees(gauche + 20)} 6 '
        f'H{_coordonnees(crochet_gauche_x)} V{_coordonnees(hauteur - 6)} '
        f'H{_coordonnees(gauche + 20)}" fill="none" stroke="#C8C8C8" '
        f'stroke-width="{EPAISSEUR_CROCHET}"/>',
        f'<path id="crochet-droit" d="M{_coordonnees(droite - 20)} 6 '
        f'H{_coordonnees(crochet_droit_x)} V{_coordonnees(hauteur - 6)} '
        f'H{_coordonnees(droite - 20)}" fill="none" stroke="#C8C8C8" '
        f'stroke-width="{EPAISSEUR_CROCHET}"/>',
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
    svg.append(f'<path d="{ligne}" fill="none" stroke="{ORANGE_RELIEF}" stroke-width="1.6" '
               'stroke-linecap="round" stroke-linejoin="round"/>')

    for marqueur in marqueurs:
        if marqueur["type"] not in ("depart", "arrivee"):
            continue
        depart = marqueur["type"] == "depart"
        x = gauche + MARGE_EXTREMITE if depart else droite - MARGE_EXTREMITE
        ancrage = "start" if depart else "end"
        lignes = _lignes_extremite(marqueur["nom"])
        compose = bool(re.search(r"\s+-\s+", marqueur["nom"]))
        y = INTERLIGNE_NOM_EXTREMITE
        for index, ligne_nom in enumerate(lignes):
            if index:
                y += (
                    INTERLIGNE_SOUS_TEXTE_EXTREMITE if compose
                    else INTERLIGNE_NOM_EXTREMITE
                )
            taille = (
                TAILLE_SOUS_TEXTE_EXTREMITE if compose and index else TAILLE_NOM_EXTREMITE
            )
            svg.append(_texte(
                x, y, ligne_nom, taille, poids=POIDS_EXTREMITE,
                ancrage=ancrage, contour=CONTOUR_EXTREMITE,
            ))
        y += ECART_ALTITUDE_EXTREMITE
        svg.append(_texte(x, y, f"{round(marqueur['altitude'])} m", TAILLE_ALTITUDE_EXTREMITE,
                          fill="#444444", ancrage=ancrage))
        if depart:
            svg.append(_image_icone("depart", x, y + 8))
        else:
            svg.append(_image_icone("arrivee", x - LARGEUR_PICTO, y + 8))

    for etiquette in etiquettes:
        marqueur = etiquette["marqueur"]
        x = etiquette["x"]
        label_x = etiquette["label_x"]
        label_y = etiquette["label_y"]
        y_courbe = y_profile(marqueur["km"])
        couleur = "#777777"
        if abs(label_x - x) > 2:
            y_coude = min(label_y + 12, y_courbe - 4)
            decroche = (f"M{_coordonnees(label_x)} {_coordonnees(label_y + 4)} "
                        f"L{_coordonnees(label_x)} {_coordonnees(y_coude)} "
                        f"L{_coordonnees(x)} {_coordonnees(y_coude)} "
                        f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
            svg.append(f'<path class="decroche-etiquette" d="{decroche}" fill="none" '
                       f'stroke="{couleur}" stroke-width="{EPAISSEUR_LIAISON}"/>')
        else:
            liaison = (f"M{_coordonnees(x)} {_coordonnees(label_y + 4)} "
                       f"L{_coordonnees(x)} {_coordonnees(y_courbe)}")
            svg.append(f'<path class="liaison-etiquette" d="{liaison}" fill="none" '
                       f'stroke="{couleur}" stroke-width="{EPAISSEUR_LIAISON}"/>')
        liaison_point = (f"M{_coordonnees(x)} {_coordonnees(y_courbe)} "
                         f"L{_coordonnees(x)} {_coordonnees(bas)}")
        svg.append(f'<path class="liaison-point" d="{liaison_point}" fill="none" '
                   f'stroke="{couleur}" stroke-width="{EPAISSEUR_LIAISON}" stroke-dasharray="4 4"/>')
        if marqueur["type"] == "col":
            svg.append(_image_col(
                str(marqueur.get("categorie_col") or ""),
                label_x - TAILLE_NOM_ETIQUETTE * RATIO_CENTRE_TEXTE_VERTICAL - LARGEUR_PICTO / 2,
                etiquette["fin_nom"] - HAUTEUR_PICTO - ECART_PICTO_LABEL,
            ))
        svg.append(f'<g transform="translate({_coordonnees(label_x)} {_coordonnees(label_y)}) rotate(-90)">')
        svg.append(_texte(0, 0, etiquette["altitude"], TAILLE_ALTITUDE_ETIQUETTE, poids=400))
        svg.append(_texte(
            etiquette["offset_nom"], 0, etiquette["nom"], TAILLE_NOM_ETIQUETTE, poids=400,
        ))
        if marqueur["detail"]:
            svg.append(_texte(0, 18, marqueur["detail"], 11, fill="#D71920"))
        svg.append('</g>')

    svg.append(f'<rect x="{gauche}" y="{bas}" width="{droite - gauche}" '
               f'height="{hauteur_bandeau}" fill="#111111"/>')
    for marqueur, x, rangee in placements_kilometres:
        svg.append(_texte(
            x, bas + 16 + rangee * INTERLIGNE_KM, fr(marqueur["km"]), TAILLE_KM,
            fill=JAUNE_TDF, poids=700, ancrage="middle",
        ))
    if territoires:
        svg.extend(_svg_territoires(
            placements_territoires, nb_niveaux_territoires, bas, hauteur_bandeau,
        ))
    y_bornes = (
        bas + (110 if territoires else 105) + surplus_bandeau + surplus_territoires
    )
    svg.append(_texte(gauche, y_bornes, "0", TAILLE_BORNES_DISTANCE, poids=700))
    svg.append(_texte(
        droite, y_bornes, f"{fr(distance)} km", TAILLE_BORNES_DISTANCE,
        poids=700, ancrage="end",
    ))
    svg.extend(['</g>', '</svg>'])
    return "\n".join(svg)
