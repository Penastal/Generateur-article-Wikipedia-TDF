import base64
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import moteur_parcours as moteur
import profil_parcours as profil_module
import profil_rendu_tour as rendu
from profil_parcours import construire_profil, generer_fichier_profil, generer_svg
from profil_rendu_tour import altitude_vers_y, calculer_mise_en_page


class ProfilParcoursTest(unittest.TestCase):
    @staticmethod
    def _points(nb=101):
        return [moteur.Point(45, 6 + i * 0.01, 100) for i in range(nb)]

    @staticmethod
    def _cum(points):
        cum = [0.0]
        for i in range(1, len(points)):
            cum.append(cum[-1] + moteur.haversine_km(points[i - 1], points[i]))
        return cum

    @staticmethod
    def _fiche():
        return {
            "id_etape": "TEST",
            "longueur_officielle_km": 100,
            "depart": {"ville": "Ville départ"},
            "arrivee": {"ville": "Ville arrivée"},
        }

    def test_les_marqueurs_utilisent_les_km_gpx_pas_les_km_officiels(self):
        points = self._points()
        cum = self._cum(points)
        index_a = min(range(len(cum)), key=lambda i: abs(cum[i] - 25))
        index_b = min(range(len(cum)), key=lambda i: abs(cum[i] - 40))
        lieux = [
            {
                "km": 27, "ville": "A", "lieu_passage": "A", "carte": True,
                "lat": points[index_a].lat, "lon": points[index_a].lon,
            },
            {
                "km": 38, "ville": "B", "lieu_passage": "B", "carte": True,
                "lat": points[index_b].lat, "lon": points[index_b].lon,
            },
        ]
        profil = construire_profil(points, [], lieux, self._fiche())
        marqueurs = {marqueur["nom"]: marqueur for marqueur in profil["marqueurs"]}
        self.assertAlmostEqual(marqueurs["A"]["km"], cum[index_a])
        self.assertAlmostEqual(marqueurs["B"]["km"], cum[index_b])
        self.assertNotEqual(marqueurs["A"]["km"], 27)
        self.assertNotEqual(marqueurs["B"]["km"], 38)
        self.assertEqual(profil["diagnostic"]["kilometrage"], "GPX")

        svg = generer_svg(profil)
        ET.fromstring(svg)
        self.assertNotIn("Kilomètres calculés depuis le GPX", svg)
        self.assertIn(f">{moteur.fr(cum[index_a])}</text>", svg)
        self.assertIn(f">{moteur.fr(cum[index_b])}</text>", svg)

    def test_le_style_tour_distingue_localites_verticales_et_extremites_horizontales(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        profil["marqueurs"].insert(1, {
            "km": profil["trace"].longueur / 2,
            "altitude": 100,
            "nom": "Ville étape",
            "type": "lieu",
            "detail": "",
        })
        svg = generer_svg(profil)
        root = ET.fromstring(svg)
        groupes_verticaux = [
            element for element in root.iter()
            if element.tag.endswith("g")
            and "rotate(-90)" in element.attrib.get("transform", "")
        ]
        texte_vertical = " ".join(
            "".join(groupe.itertext()) for groupe in groupes_verticaux
        )
        images = [element for element in root.iter() if element.tag.endswith("image")]
        textes = [element for element in root.iter() if element.tag.endswith("text")]
        textes_par_contenu = {}
        for texte in textes:
            textes_par_contenu.setdefault("".join(texte.itertext()), []).append(texte)
        crochets = [
            element for element in root.iter()
            if element.attrib.get("id") in {"crochet-gauche", "crochet-droit"}
        ]
        self.assertIn("#FFC61E", svg)
        self.assertIn(f'font-family="{rendu.POLICE}"', svg)
        self.assertTrue(rendu.POLICE.startswith("Univers Condensed, Roboto Condensed, Arial Narrow"))
        self.assertNotIn('font-family="Helvetica, Arial, sans-serif"', svg)
        self.assertNotIn("Eurostyle", svg)
        self.assertIn("VILLE DÉPART", svg)
        self.assertIn("VILLE ARRIVÉE", svg)
        self.assertEqual(len(groupes_verticaux), 1)
        self.assertIn("100 m", texte_vertical)
        self.assertIn("VILLE ÉTAPE", texte_vertical)
        self.assertNotIn("VILLE DÉPART", texte_vertical)
        self.assertNotIn("VILLE ARRIVÉE", texte_vertical)
        for nom in ("VILLE DÉPART", "VILLE ARRIVÉE"):
            texte = textes_par_contenu[nom][0]
            self.assertEqual(texte.attrib["font-weight"], str(rendu.POIDS_EXTREMITE))
            self.assertEqual(texte.attrib["stroke-width"], str(rendu.CONTOUR_EXTREMITE))
        self.assertEqual(textes_par_contenu["VILLE ÉTAPE"][0].attrib["font-weight"], "400")
        self.assertEqual(textes_par_contenu["VILLE ÉTAPE"][0].attrib["font-size"], "17")
        self.assertTrue(all(
            texte.attrib["font-weight"] == "400"
            for texte in textes_par_contenu["100 m"]
        ))
        self.assertEqual(len(images), 2)
        for image, nom in zip(images, ("depart", "arrivee")):
            href = image.attrib["{http://www.w3.org/1999/xlink}href"]
            donnees = base64.b64encode(
                (Path(__file__).resolve().parents[1] / "icones" / f"{nom}.png").read_bytes(),
            ).decode("ascii")
            self.assertEqual(href, f"data:image/png;base64,{donnees}")
            self.assertEqual(image.attrib["width"], str(rendu.LARGEUR_PICTO))
            self.assertEqual(image.attrib["height"], str(rendu.HAUTEUR_PICTO))
            self.assertEqual(rendu.ECHELLE_PICTO, 1.15)
        self.assertEqual(len(crochets), 2)
        self.assertTrue(all(crochet.attrib["stroke"] == "#C8C8C8" for crochet in crochets))
        self.assertNotIn("<circle", svg)

    def test_les_crochets_sont_epais_et_tangents_au_profil(self):
        self.assertEqual(rendu.EPAISSEUR_CROCHET, 4)
        profil = construire_profil(self._points(), [], [], self._fiche())
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        gauche = float(bandeau.attrib["x"])
        droite = gauche + float(bandeau.attrib["width"])
        crochets = {
            element.attrib["id"]: element
            for element in root.iter()
            if element.attrib.get("id") in {"crochet-gauche", "crochet-droit"}
        }
        x_gauche = float(crochets["crochet-gauche"].attrib["d"].split()[2][1:])
        x_droit = float(crochets["crochet-droit"].attrib["d"].split()[2][1:])
        for crochet in crochets.values():
            self.assertEqual(crochet.attrib["stroke-width"], str(rendu.EPAISSEUR_CROCHET))
        self.assertAlmostEqual(x_gauche + rendu.EPAISSEUR_CROCHET / 2, gauche)
        self.assertAlmostEqual(x_droit - rendu.EPAISSEUR_CROCHET / 2, droite)

    def test_le_lissage_rendu_attenue_les_micropics_sans_modifier_la_trace(self):
        altitudes = [100.0] * 20 + [180.0] + [100.0] * 20
        pic = 20
        original = list(altitudes)
        lisse = rendu._lisser_altitudes_rendu(altitudes)
        self.assertEqual(altitudes, original)
        self.assertLess(max(lisse), max(original))
        demi_fenetre = rendu.LISSAGE_RENDU_POINTS // 2
        fenetre = original[pic - demi_fenetre:pic + demi_fenetre + 1]
        self.assertAlmostEqual(lisse[pic], sum(fenetre) / len(fenetre))
        self.assertEqual(rendu.LISSAGE_RENDU_POINTS, 15)
        self.assertLess(max(lisse), 100 + 80 / 11)
        points = [
            moteur.Point(45, 6 + i * 0.0001, altitude)
            for i, altitude in enumerate(altitudes)
        ]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[]):
            profil = construire_profil(points, [], [], self._fiche())
        eles_avant = list(profil["trace"].eles)
        root = ET.fromstring(generer_svg(profil))
        self.assertEqual(profil["trace"].eles, eles_avant)
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        silhouette = next(
            element for element in root.iter()
            if element.attrib.get("id") == "silhouette-relief"
        )
        attendu = rendu._lisser_altitudes_rendu(eles_avant)
        i = max(range(len(attendu)), key=attendu.__getitem__)
        x = 100 + profil["trace"].cum_gpx[i] / profil["trace"].longueur * 1200
        y = rendu.altitude_vers_y(attendu[i], 0, float(bandeau.attrib["y"]))
        self.assertIn(f"L{x:.1f} {y:.1f}", silhouette.attrib["d"])

    def test_les_localites_suivent_le_profil_avec_un_ecart_fixe(self):
        self.assertEqual(rendu.ECART_LABEL_PROFIL, 50)
        self.assertEqual(rendu.TAILLE_ALTITUDE_ETIQUETTE, 16)
        self.assertEqual(rendu.ECART_ALTITUDE_NOM, 2)
        self.assertEqual(rendu.RATIO_LARGEUR_TEXTE, 0.62)
        points = [
            moteur.Point(45, 6 + i * 0.001, 500 + i * 10)
            for i in range(101)
        ]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[]):
            profil = construire_profil(points, [], [], self._fiche())
        for i, nom in ((20, "Première localité"), (80, "Deuxième localité")):
            profil["marqueurs"].append({
                "km": profil["trace"].cum_gpx[i],
                "altitude": profil["trace"].eles[i],
                "nom": nom,
                "type": "lieu",
                "detail": "",
            })
        root = ET.fromstring(generer_svg(profil))
        groupes = [
            element for element in root.iter()
            if element.tag.endswith("g") and "rotate(-90)" in element.attrib.get("transform", "")
        ]
        solides = [
            element for element in root.iter()
            if element.attrib.get("class") == "liaison-etiquette"
        ]
        pointilles = [
            element for element in root.iter()
            if element.attrib.get("class") == "liaison-point"
        ]
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        self.assertEqual(len(groupes), 2)
        self.assertEqual(len(solides), 2)
        self.assertEqual(len(pointilles), 2)
        y_courbes = []
        for groupe, solide, pointille in zip(groupes, solides, pointilles):
            label_y = float(groupe.attrib["transform"].split()[1].rstrip(")"))
            morceaux_pointille = pointille.attrib["d"].split()
            morceaux_solide = solide.attrib["d"].split()
            y_courbe = float(morceaux_pointille[1])
            y_courbes.append(y_courbe)
            self.assertAlmostEqual(y_courbe - label_y, rendu.ECART_LABEL_PROFIL, places=1)
            self.assertEqual(float(morceaux_solide[3]), y_courbe)
            self.assertEqual(float(morceaux_pointille[3]), bas)
            self.assertNotIn("stroke-dasharray", solide.attrib)
            self.assertEqual(pointille.attrib["stroke-dasharray"], "4 4")
            texte_nom = next(
                texte for texte in groupe.iter()
                if texte.tag.endswith("text") and "LOCALITÉ" in "".join(texte.itertext())
            )
            contenu = "".join(texte_nom.itertext())
            self.assertEqual(contenu, contenu.upper())
            self.assertEqual(texte_nom.attrib["font-size"], "17")
            self.assertEqual(texte_nom.attrib["font-weight"], "400")
            texte_altitude = next(
                texte for texte in groupe.iter()
                if texte.tag.endswith("text") and "".join(texte.itertext()).endswith(" m")
            )
            self.assertEqual(texte_altitude.attrib["font-size"], "16")
            altitude = "".join(texte_altitude.itertext())
            offset_attendu = (
                rendu._largeur_texte(altitude, rendu.TAILLE_ALTITUDE_ETIQUETTE)
                + rendu.ECART_ALTITUDE_NOM
            )
            self.assertAlmostEqual(float(texte_nom.attrib["x"]), offset_attendu, delta=0.051)
        self.assertNotEqual(y_courbes[0], y_courbes[1])

    def test_les_extremites_sont_plus_grandes_gras_et_compactes(self):
        self.assertEqual(rendu.MARGE_EXTREMITE, 10)
        self.assertEqual(rendu.POIDS_EXTREMITE, 900)
        self.assertGreater(rendu.CONTOUR_EXTREMITE, 0.6)
        points = [
            moteur.Point(45, 6 + i * 0.01, 222 + (1335 - 222) * i / 100)
            for i in range(101)
        ]
        fiche = self._fiche()
        fiche["depart"] = {"ville": "Grenoble"}
        fiche["arrivee"] = {"ville": "Briançon"}
        with mock.patch.object(profil_module, "detecter_montees", return_value=[]):
            profil = construire_profil(points, [], [], fiche)
        root = ET.fromstring(generer_svg(profil))
        textes = [element for element in root.iter() if element.tag.endswith("text")]
        images = [element for element in root.iter() if element.tag.endswith("image")]
        for marqueur, nom, image, depart in (
            (profil["marqueurs"][0], "GRENOBLE", images[0], True),
            (profil["marqueurs"][-1], "BRIANÇON", images[1], False),
        ):
            altitude = f"{round(marqueur['altitude'])} m"
            texte_nom = next(
                texte for texte in textes if "".join(texte.itertext()) == nom
            )
            texte_altitude = next(
                texte for texte in textes if "".join(texte.itertext()) == altitude
            )
            self.assertEqual(texte_nom.attrib["font-size"], "40")
            self.assertEqual(texte_nom.attrib["font-weight"], str(rendu.POIDS_EXTREMITE))
            self.assertEqual(texte_nom.attrib["stroke-width"], str(rendu.CONTOUR_EXTREMITE))
            self.assertEqual(texte_altitude.attrib["font-size"], "22")
            x_attendu = 100 + rendu.MARGE_EXTREMITE if depart else 1300 - rendu.MARGE_EXTREMITE
            x_image_attendu = x_attendu if depart else x_attendu - rendu.LARGEUR_PICTO
            self.assertEqual(float(texte_nom.attrib["x"]), x_attendu)
            self.assertEqual(float(texte_altitude.attrib["x"]), x_attendu)
            self.assertEqual(float(image.attrib["x"]), x_image_attendu)
            self.assertEqual(rendu.ECART_ALTITUDE_EXTREMITE, 34)
            self.assertEqual(
                float(texte_altitude.attrib["y"]) - float(texte_nom.attrib["y"]),
                rendu.ECART_ALTITUDE_EXTREMITE,
            )
            self.assertEqual(
                float(image.attrib["y"]) - float(texte_altitude.attrib["y"]), 8,
            )

    def test_les_noms_long_des_extremites_sont_reenroules_sans_depassement(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        profil["marqueurs"][0]["nom"] = "Une très longue commune de départ"
        profil["marqueurs"][-1]["nom"] = "Une très longue commune d’arrivée"
        root = ET.fromstring(generer_svg(profil))
        lignes = [
            element for element in root.iter()
            if element.tag.endswith("text") and element.attrib.get("font-size") == "40"
        ]
        self.assertEqual(len(lignes), 4)
        for ligne in lignes:
            self.assertLessEqual(len("".join(ligne.itertext())), 20)

    def test_les_extremites_composees_conservent_la_commune_et_le_lieu(self):
        fiche = self._fiche()
        nom_depart = "MARCQ-EN-BARŒUL - HIPPODROME CROISÉ-LAROCHE"
        fiche["depart"] = {
            "ville": "Marcq-en-Barœul",
            "page": "Marcq-en-Barœul",
            "lieu_reel": {"ville": nom_depart, "page": "Marcq-en-Barœul"},
        }
        fiche["arrivee"] = {"ville": "LE BOURG-D'OISANS - L'ALPE D'HUEZ"}
        profil = construire_profil(self._points(), [], [], fiche)
        self.assertEqual(profil["marqueurs"][0]["nom"], nom_depart)
        root = ET.fromstring(generer_svg(profil))
        elements = [
            element for element in root.iter()
            if element.tag.endswith("text")
            and element.attrib.get("font-size") in ("40", "25")
        ]
        lignes = ["".join(element.itertext()) for element in elements]
        self.assertEqual(lignes, [
            "MARCQ-EN-BARŒUL",
            "Hippodrome Croisé-Laroche",
            "LE BOURG-D'OISANS",
            "L'Alpe d'Huez",
        ])
        self.assertEqual(
            [element.attrib["font-size"] for element in elements],
            ["40", "25", "40", "25"],
        )
        self.assertEqual(
            [float(element.attrib["y"]) for element in elements],
            [42, 74, 42, 74],
        )
        self.assertEqual(rendu.INTERLIGNE_SOUS_TEXTE_EXTREMITE, 32)
        self.assertEqual(rendu.TAILLE_SOUS_TEXTE_EXTREMITE, 25)
        self.assertNotIn("…", "".join(lignes))

    def test_deux_localites_proches_utilisent_un_decroche_plein(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        distance = profil["trace"].longueur
        for fraction, nom in ((0.45, "Première localité"), (0.47, "Deuxième localité")):
            profil["marqueurs"].append({
                "km": distance * fraction,
                "altitude": 100,
                "nom": nom,
                "type": "lieu",
                "detail": "",
            })
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        decroches = [
            element for element in root.iter()
            if element.attrib.get("class") == "decroche-etiquette"
        ]
        liaisons = [
            element for element in root.iter()
            if element.attrib.get("class") == "liaison-point"
        ]
        self.assertEqual(len(decroches), 1)
        self.assertNotIn("stroke-dasharray", decroches[0].attrib)
        self.assertEqual(decroches[0].attrib["d"].count("L"), 3)
        self.assertEqual(len(liaisons), 2)
        for liaison in liaisons:
            morceaux = liaison.attrib["d"].split()
            self.assertEqual(liaison.attrib.get("stroke-dasharray"), "4 4")
            self.assertEqual(morceaux[0][1:], morceaux[2][1:])
            self.assertLess(float(morceaux[1]), bas)
            self.assertEqual(float(morceaux[3]), bas)

    def test_valloire_reste_alignee_quand_la_marge_suffit(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        distance = profil["trace"].longueur
        km_col = distance * 0.5
        km_valloire = km_col + distance * 43.2 / 1200
        profil["marqueurs"].extend([
            {
                "km": km_col,
                "altitude": 1544,
                "nom": "Col du Télégraphe",
                "type": "col",
                "detail": "11,8 km à 7 %",
                "categorie_col": "",
            },
            {
                "km": km_valloire,
                "altitude": 1462,
                "nom": "Valloire",
                "type": "lieu",
                "detail": "",
            },
        ])
        root = ET.fromstring(generer_svg(profil))
        groupe = next(
            element for element in root.iter()
            if element.tag.endswith("g")
            and "rotate(-90)" in element.attrib.get("transform", "")
            and "VALLOIRE" in "".join(element.itertext())
        )
        transformation = groupe.attrib["transform"].split()
        label_x = float(transformation[0].replace("translate(", ""))
        self.assertAlmostEqual(label_x, 100 + km_valloire / distance * 1200, delta=0.11)
        self.assertFalse(any(
            element.attrib.get("class") == "decroche-etiquette"
            for element in root.iter()
        ))
        self.assertEqual(rendu.MARGE_COLLISION_HORIZONTALE, 2)

    def test_seclin_reste_aligne_sans_decaler_carvin_et_lille(self):
        kms = [
            3, 5.8, 26.7, 34.4, 36.4, 48.7, 64.9, 82.9,
            114.7, 144.4, 180.1, 192.3, 195.5, 206.9, 215.1, 226.8,
        ]
        noms = [
            "Sarcelles", "Écouen", "Chantilly", "Creil", "Nogent-sur-Oise",
            "Clermont", "Saint-Just-en-Chaussée", "Breteuil-sur-Noye", "Amiens",
            "Doullens", "Arras", "Avion", "Lens", "Carvin", "Seclin", "Lille",
        ]
        marqueurs = [
            {"km": km, "nom": nom, "altitude": 30, "type": "lieu", "detail": ""}
            for km, nom in zip(kms, noms)
        ]
        placements = {
            placement["marqueur"]["nom"]: placement
            for placement in rendu._etiquettes(
                marqueurs, lambda km: 100 + km / 235.1 * 1200,
                lambda km: 600, 100, 1300,
            )
        }
        self.assertLess(placements["Avion"]["label_x"], placements["Avion"]["x"])
        for nom in ("Lens", "Carvin", "Seclin", "Lille"):
            self.assertAlmostEqual(placements[nom]["label_x"], placements[nom]["x"])
        xs = [placements[nom]["label_x"] for nom in noms]
        self.assertEqual(xs, sorted(xs))

    def test_le_bandeau_des_kilometres_est_compact_et_plus_lisible(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        km_lieu = profil["trace"].longueur / 2
        profil["marqueurs"].insert(1, {
            "km": km_lieu,
            "altitude": 100,
            "nom": "Ville étape",
            "type": "lieu",
            "detail": "",
        })
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        textes = [element for element in root.iter() if element.tag.endswith("text")]
        kilometrage = next(
            texte for texte in textes
            if "".join(texte.itertext()) == moteur.fr(km_lieu)
        )
        distance = next(
            texte for texte in textes
            if "".join(texte.itertext()) == f"{moteur.fr(profil['trace'].longueur)} km"
        )
        bas = float(bandeau.attrib["y"])
        zero = next(
            texte for texte in textes
            if "".join(texte.itertext()) == "0" and float(texte.attrib["y"]) == bas + 105
        )
        self.assertEqual(bandeau.attrib["height"], "42")
        self.assertEqual(kilometrage.attrib["font-size"], "14")
        self.assertEqual(rendu.TAILLE_BORNES_DISTANCE, 26)
        self.assertEqual(distance.attrib["font-size"], "26")
        self.assertEqual(zero.attrib["font-size"], "26")

    def test_le_bandeau_separe_creil_et_nogent_sur_oise(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        distance = profil["trace"].longueur
        kms = [
            3, 5.8, 26.7, 34.4, 36.4, 48.7, 64.9, 82.9,
            114.7, 144.4, 180.1, 192.3, 195.5, 206.9, 215.1, 226.8,
        ]
        noms = [
            "Sarcelles", "Écouen", "Chantilly", "Creil", "Nogent-sur-Oise",
            "Clermont", "Saint-Just-en-Chaussée", "Breteuil-sur-Noye", "Amiens",
            "Doullens", "Arras", "Avion", "Lens", "Carvin", "Seclin", "Lille",
        ]
        for km, nom in zip(kms, noms):
            profil["marqueurs"].append({
                "km": km / 235.1 * distance,
                "altitude": 50,
                "nom": nom,
                "type": "lieu",
                "detail": "",
            })
        root = ET.fromstring(generer_svg(profil))
        textes = [
            element for element in root.iter()
            if element.tag.endswith("text")
            and element.attrib.get("fill") == rendu.JAUNE_TDF
            and element.attrib.get("font-size") == "14"
        ]
        self.assertEqual(len(textes), len(kms))
        self.assertNotEqual(
            float(textes[3].attrib["y"]), float(textes[4].attrib["y"]),
        )
        rangees = {}
        for texte in textes:
            rangees.setdefault(float(texte.attrib["y"]), []).append(
                float(texte.attrib["x"]),
            )
        for xs in rangees.values():
            xs.sort()
            for precedent, suivant in zip(xs, xs[1:]):
                self.assertGreaterEqual(
                    suivant - precedent, rendu.ECART_KM_BANDEAU - 0.11,
                )
        self.assertEqual(rendu.ECART_KM_BANDEAU, 40)

    def test_le_bandeau_ajoute_une_rangee_pour_trois_kilometrages_proches(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        distance = profil["trace"].longueur
        for fraction, nom in ((0.5, "A"), (0.501, "B"), (0.502, "C")):
            profil["marqueurs"].append({
                "km": distance * fraction,
                "altitude": 100,
                "nom": nom,
                "type": "lieu",
                "detail": "",
            })
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        self.assertEqual(float(bandeau.attrib["height"]), 60)
        self.assertEqual(float(root.attrib["height"]), bas + 148)
        textes = [
            element for element in root.iter()
            if element.tag.endswith("text")
            and element.attrib.get("fill") == rendu.JAUNE_TDF
            and element.attrib.get("font-size") == "14"
        ]
        self.assertEqual(len({texte.attrib["y"] for texte in textes}), 3)
        zero = next(
            element for element in root.iter()
            if element.tag.endswith("text") and "".join(element.itertext()) == "0"
        )
        self.assertEqual(float(zero.attrib["y"]), bas + 123)

    def test_les_territoires_sont_segmentes_par_leurs_frontieres_gpx(self):
        fiche = self._fiche()
        fiche["territoires"] = [
            {"nom": "Isère", "km_gpx_frontiere": "20"},
            {"nom": "Savoie", "km_gpx_frontiere": "50"},
            {"nom": "Hautes-Alpes", "km_gpx_frontiere": ""},
        ]
        profil = construire_profil(self._points(), [], [], fiche)
        distance = profil["trace"].longueur
        self.assertEqual(profil["territoires"], [
            {"nom": "Isère", "km_debut": 0.0, "km_fin": 20.0},
            {"nom": "Savoie", "km_debut": 20.0, "km_fin": 50.0},
            {"nom": "Hautes-Alpes", "km_debut": 50.0, "km_fin": distance},
        ])
        self.assertEqual(profil["diagnostic"]["territoires"]["avertissements"], [])

        fiche["territoires"] = [{"nom": "Isère", "km_gpx_frontiere": ""}]
        unique = construire_profil(self._points(), [], [], fiche)
        self.assertEqual(unique["territoires"], [{
            "nom": "Isère", "km_debut": 0.0, "km_fin": unique["trace"].longueur,
        }])

    def test_le_svg_place_les_territoires_sous_le_bandeau(self):
        fiche = self._fiche()
        fiche["territoires"] = [
            {"nom": "Isère", "km_gpx_frontiere": "20"},
            {"nom": "Savoie", "km_gpx_frontiere": "50"},
            {"nom": "Hautes-Alpes", "km_gpx_frontiere": ""},
        ]
        profil = construire_profil(self._points(), [], [], fiche)
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        groupe = next(
            element for element in root.iter()
            if element.attrib.get("id") == "territoires-traverses"
        )
        textes = [element for element in groupe.iter() if element.tag.endswith("text")]
        self.assertEqual(
            ["".join(texte.itertext()) for texte in textes],
            ["ISÈRE", "SAVOIE", "HAUTES-ALPES"],
        )
        self.assertTrue(all(float(texte.attrib["y"]) > bas + 42 for texte in textes))
        self.assertTrue(all(
            float(texte.attrib["font-size"]) == rendu.TAILLE_TERRITOIRE
            for texte in textes
        ))
        self.assertEqual(rendu.ECHELLE_TERRITOIRE, 1.3)
        self.assertEqual(rendu.TAILLE_TERRITOIRE, 18.2)
        frontieres = [
            element for element in groupe.iter()
            if element.attrib.get("class") == "frontiere-territoire"
        ]
        self.assertEqual(len(frontieres), 2)
        distance = profil["trace"].longueur
        for frontiere, km in zip(frontieres, (20, 50)):
            self.assertAlmostEqual(
                float(frontiere.attrib["x1"]), 100 + km / distance * 1200, delta=0.11,
            )
            self.assertEqual(float(frontiere.attrib["y1"]), bas + 42)
            self.assertEqual(
                float(frontiere.attrib["y2"]), bas + 42 + rendu.HAUTEUR_TERRITOIRES,
            )
            self.assertEqual(
                float(frontiere.attrib["stroke-width"]),
                rendu.EPAISSEUR_FRONTIERE_TERRITOIRE,
            )
        zero = next(
            texte for texte in root.iter()
            if texte.tag.endswith("text") and "".join(texte.itertext()) == "0"
        )
        bornes_attendues = bas + 42 + rendu.HAUTEUR_TERRITOIRES + 28
        self.assertEqual(float(zero.attrib["y"]), bornes_attendues)
        self.assertEqual(float(root.attrib["height"]), bornes_attendues + 25)
        self.assertEqual(rendu.HAUTEUR_TERRITOIRES, 32)
        self.assertEqual(rendu.INTERLIGNE_TERRITOIRE, 14)

    def test_un_territoire_long_reste_dans_sa_zone_avec_la_police_agrandie(self):
        fiche = self._fiche()
        fiche["territoires"] = [
            {"nom": "Isère", "km_gpx_frontiere": "20"},
            {"nom": "Savoie", "km_gpx_frontiere": "70"},
            {"nom": "Pyrénées-Orientales", "km_gpx_frontiere": ""},
        ]
        profil = construire_profil(self._points(), [], [], fiche)
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        groupe = next(
            element for element in root.iter()
            if element.attrib.get("id") == "territoires-traverses"
        )
        textes = [
            element for element in groupe.iter()
            if element.tag.endswith("text")
            and "".join(element.itertext()) in ("PYRÉNÉES-", "ORIENTALES")
        ]
        self.assertEqual(len(textes), 2)
        self.assertEqual(
            float(textes[1].attrib["y"]) - float(textes[0].attrib["y"]),
            rendu.INTERLIGNE_TERRITOIRE,
        )
        self.assertLessEqual(
            float(textes[-1].attrib["y"]), bas + 42 + rendu.HAUTEUR_TERRITOIRES,
        )
        self.assertTrue(all(
            float(texte.attrib["font-size"]) == 18.2 for texte in textes
        ))

    def test_les_territoires_qui_se_chevauchent_utilisent_deux_niveaux(self):
        fiche = self._fiche()
        distance = construire_profil(self._points(), [], [], fiche)["trace"].longueur
        fiche["territoires"] = [
            {"nom": "Seine", "km_gpx_frontiere": str(distance * 0.005)},
            {"nom": "Seine-et-Oise", "km_gpx_frontiere": str(distance * 0.09)},
            {"nom": "Oise", "km_gpx_frontiere": ""},
        ]
        profil = construire_profil(self._points(), [], [], fiche)
        distance = profil["trace"].longueur
        placements, nb_niveaux = rendu._placements_territoires(
            profil["territoires"], lambda km: 100 + km / distance * 1200,
        )
        self.assertEqual(nb_niveaux, 2)
        self.assertEqual([placement["niveau"] for placement in placements], [0, 1, 0])
        self.assertEqual(placements[0]["lignes"], ["SEINE"])
        self.assertEqual(placements[1]["lignes"], ["SEINE-", "ET-OISE"])

        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        groupe = next(
            element for element in root.iter()
            if element.attrib.get("id") == "territoires-traverses"
        )
        textes = [element for element in groupe.iter() if element.tag.endswith("text")]
        self.assertEqual(
            ["".join(texte.itertext()) for texte in textes],
            ["SEINE", "SEINE-", "ET-OISE", "OISE"],
        )
        self.assertEqual(
            [float(texte.attrib["y"]) for texte in textes],
            [bas + 63, bas + 88, bas + 102, bas + 63],
        )
        frontieres = [
            element for element in groupe.iter()
            if element.attrib.get("class") == "frontiere-territoire"
        ]
        self.assertEqual(len(frontieres), 2)
        attendus = [(bas + 74, bas + 106), (bas + 42, bas + 74)]
        for frontiere, (y1, y2) in zip(frontieres, attendus):
            self.assertEqual(float(frontiere.attrib["y1"]), y1)
            self.assertEqual(float(frontiere.attrib["y2"]), y2)
        bornes_attendues = bas + 42 + 2 * rendu.HAUTEUR_TERRITOIRES + 28
        self.assertEqual(float(root.attrib["height"]), bornes_attendues + 25)
        zero = next(
            element for element in root.iter()
            if element.tag.endswith("text") and "".join(element.itertext()) == "0"
        )
        self.assertEqual(float(zero.attrib["y"]), bornes_attendues)

    def test_les_frontieres_invalides_omettent_le_bandeau_des_territoires(self):
        cas = (
            ("", "50", ""),
            ("49.1, 2.4", "50", ""),
            ("50", "20", ""),
            ("500", "60", ""),
        )
        for frontiere_isere, frontiere_savoie, frontiere_alpes in cas:
            with self.subTest(
                frontiere_isere=frontiere_isere,
                frontiere_savoie=frontiere_savoie,
            ):
                fiche = self._fiche()
                fiche["territoires"] = [
                    {"nom": "Isère", "km_gpx_frontiere": frontiere_isere},
                    {"nom": "Savoie", "km_gpx_frontiere": frontiere_savoie},
                    {"nom": "Hautes-Alpes", "km_gpx_frontiere": frontiere_alpes},
                ]
                profil = construire_profil(self._points(), [], [], fiche)
                self.assertEqual(profil["territoires"], [])
                self.assertTrue(profil["diagnostic"]["territoires"]["avertissements"])
                self.assertNotIn('id="territoires-traverses"', generer_svg(profil))

    def test_les_graduations_orange_sont_limitees_au_relief(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        svg = generer_svg(profil)
        root = ET.fromstring(svg)
        groupe = next(
            element for element in root.iter()
            if element.attrib.get("id") == "graduations-altitude"
        )
        clip = next(
            element for element in root.iter()
            if element.attrib.get("id") == "zone-relief"
        )
        silhouette = next(
            element for element in root.iter()
            if element.attrib.get("id") == "silhouette-relief"
        )
        lignes = [element for element in list(groupe) if element.tag.endswith("line")]
        self.assertEqual(groupe.attrib["clip-path"], "url(#zone-relief)")
        self.assertEqual(groupe.attrib["stroke"], "#D5A800")
        self.assertEqual(clip.attrib["clipPathUnits"], "userSpaceOnUse")
        self.assertEqual(list(clip)[0].attrib["d"], silhouette.attrib["d"])
        self.assertEqual(silhouette.attrib["fill"], "#FFC61E")
        self.assertGreater(len(lignes), 0)
        self.assertEqual(len(list(groupe)), len(lignes))
        self.assertNotIn("#D9D9D9", svg)

    def test_le_zero_est_au_bandeau_et_les_graduations_sont_compactees(self):
        plat = calculer_mise_en_page([15, 168])
        montagne = calculer_mise_en_page([500, 2600])
        for mise_en_page in (plat, montagne):
            self.assertEqual(mise_en_page["pas_altitude"], 100)
            self.assertEqual(mise_en_page["pixels_par_100m"], 12)
            self.assertEqual(mise_en_page["y_min"], 0)
            y_bas = altitude_vers_y(0, mise_en_page["y_min"], mise_en_page["bas"])
            y_haut = altitude_vers_y(100, mise_en_page["y_min"], mise_en_page["bas"])
            self.assertEqual(y_bas, mise_en_page["bas"])
            self.assertEqual(y_bas - y_haut, 12)
        self.assertEqual(plat["bas"], 600)
        self.assertGreater(montagne["hauteur"], plat["hauteur"])

    def test_le_zero_altitude_reste_sur_le_bandeau_sans_label_lateral(self):
        points = [
            moteur.Point(45, 6 + i * 0.01, 500 + i * 10)
            for i in range(101)
        ]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[]):
            profil = construire_profil(points, [], [], self._fiche())
        root = ET.fromstring(generer_svg(profil))
        bandeau = next(
            element for element in root.iter()
            if element.tag.endswith("rect") and element.attrib.get("fill") == "#111111"
        )
        bas = float(bandeau.attrib["y"])
        textes = [element for element in root.iter() if element.tag.endswith("text")]
        self.assertFalse(any(
            "".join(texte.itertext()) == "0" and float(texte.attrib["x"]) == 88
            for texte in textes
        ))
        self.assertTrue(any(
            "".join(texte.itertext()) == "0"
            and float(texte.attrib["x"]) == 100
            and float(texte.attrib["y"]) == bas + 105
            for texte in textes
        ))
        self.assertFalse(any("".join(texte.itertext()) == "0 m" for texte in textes))
        groupe = next(
            element for element in root.iter()
            if element.attrib.get("id") == "graduations-altitude"
        )
        self.assertTrue(any(
            float(ligne.attrib["y1"]) == bas
            for ligne in list(groupe) if ligne.tag.endswith("line")
        ))

    def test_le_pictogramme_est_au_dessus_de_l_etiquette_du_col(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        profil["marqueurs"].append({
            "km": profil["trace"].longueur / 2,
            "altitude": 100,
            "nom": "Col du Test",
            "type": "col",
            "detail": "",
            "categorie_col": "HC",
        })
        root = ET.fromstring(generer_svg(profil))
        donnees = base64.b64encode(
            (Path(__file__).resolve().parents[1] / "icones" / "HC.png").read_bytes(),
        ).decode("ascii")
        image = next(
            element for element in root.iter()
            if element.tag.endswith("image")
            and element.attrib.get("{http://www.w3.org/1999/xlink}href")
            == f"data:image/png;base64,{donnees}"
        )
        groupe = next(
            element for element in root.iter()
            if element.tag.endswith("g")
            and "rotate(-90)" in element.attrib.get("transform", "")
            and "COL DU TEST" in "".join(element.itertext())
        )
        transformation = groupe.attrib["transform"].split()
        label_x = float(transformation[0].replace("translate(", ""))
        label_y = float(transformation[1].rstrip(")"))
        centre_image = float(image.attrib["x"]) + rendu.LARGEUR_PICTO / 2
        centre_texte = label_x - rendu.TAILLE_NOM_ETIQUETTE * rendu.RATIO_CENTRE_TEXTE_VERTICAL
        self.assertAlmostEqual(centre_image, centre_texte, delta=0.11)
        texte_nom = next(
            texte for texte in groupe.iter()
            if texte.tag.endswith("text") and "".join(texte.itertext()) == "COL DU TEST"
        )
        nom = "".join(texte_nom.itertext())
        longueur_nom = rendu._largeur_texte(nom, rendu.TAILLE_NOM_ETIQUETTE)
        fin_nom = label_y - (float(texte_nom.attrib["x"]) + longueur_nom)
        bas_picto = float(image.attrib["y"]) + rendu.HAUTEUR_PICTO
        self.assertEqual(rendu.ECART_PICTO_LABEL, 2)
        self.assertAlmostEqual(
            rendu._largeur_texte("COL DE LA CROIX-DE-FER", 17), 170.85, delta=0.01,
        )
        self.assertAlmostEqual(
            rendu._largeur_texte("COL DU GLANDON", 17), 124.1, delta=0.01,
        )
        self.assertAlmostEqual(
            bas_picto, fin_nom - rendu.ECART_PICTO_LABEL, delta=0.11,
        )
        self.assertLess(bas_picto, label_y - 20)
        self.assertGreaterEqual(float(image.attrib["y"]), 0)
        connecteurs = [
            element for element in root.iter()
            if element.attrib.get("class") in {
                "decroche-etiquette", "liaison-etiquette", "liaison-point",
            }
        ]
        self.assertEqual(len(connecteurs), 2)
        self.assertTrue(all(
            connecteur.attrib["stroke"] == "#777777" for connecteur in connecteurs
        ))
        self.assertTrue(all(
            float(connecteur.attrib["stroke-width"]) == rendu.EPAISSEUR_LIAISON
            for connecteur in connecteurs
        ))
        solide = next(
            connecteur for connecteur in connecteurs
            if connecteur.attrib["class"] == "liaison-etiquette"
        )
        morceaux = solide.attrib["d"].split()
        self.assertAlmostEqual(
            float(morceaux[3]) - float(morceaux[1]),
            rendu.ECART_LABEL_PROFIL - 4,
            delta=0.11,
        )

    def test_un_col_coche_dans_la_bdd_est_associe_au_sommet_gpx(self):
        points = self._points()
        cum = self._cum(points)
        index = min(range(len(cum)), key=lambda i: abs(cum[i] - 40))
        km_sommet = cum[index]
        col = moteur.Col(
            None, km_sommet - 1, km_sommet, 1, 100, 5, 6, 100, 200,
            lat_sommet=points[index].lat, lon_sommet=points[index].lon,
            km_sommet_gpx=km_sommet,
        )
        lieux = [{
            "km": 38, "ville": "Col du Test", "lieu_passage": "Le Test",
            "intro": False, "col_montagne": True, "carte": True, "categorie_col": "HC",
            "lat": points[index].lat, "lon": points[index].lon,
        }]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[col]):
            profil = construire_profil(points, [], lieux, self._fiche())
        marqueurs_col = [m for m in profil["marqueurs"] if m["type"] == "col"]
        self.assertEqual(len(marqueurs_col), 1)
        self.assertEqual(marqueurs_col[0]["nom"], "Col du Test")
        self.assertEqual(marqueurs_col[0]["categorie_col"], "HC")
        self.assertAlmostEqual(marqueurs_col[0]["km"], km_sommet)
        self.assertEqual(profil["diagnostic"]["cols_sans_nom_bdd"], [])
        self.assertEqual(profil["diagnostic"]["cols_bdd_non_associes"], [])

    def test_un_sommet_sans_double_selection_n_est_pas_affiche(self):
        points = self._points()
        cum = self._cum(points)
        index = min(range(len(cum)), key=lambda i: abs(cum[i] - 40))
        km_sommet = cum[index]
        col = moteur.Col(
            None, km_sommet - 1, km_sommet, 1, 100, 5, 6, 100, 200,
            lat_sommet=points[index].lat, lon_sommet=points[index].lon,
            km_sommet_gpx=km_sommet,
        )
        lieux = [{
            "km": 38, "ville": "Col non sélectionné", "lieu_passage": "Col non sélectionné",
            "col_montagne": True, "carte": False, "categorie_col": "1",
            "lat": points[index].lat, "lon": points[index].lon,
        }]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[col]):
            profil = construire_profil(points, [], lieux, self._fiche())
        self.assertFalse([m for m in profil["marqueurs"] if m["type"] == "col"])
        self.assertNotIn(
            "Sommet non nommé", [m["nom"] for m in profil["marqueurs"]],
        )
        self.assertEqual(
            profil["diagnostic"]["cols_sans_nom_bdd"], [round(km_sommet, 3)],
        )

    def test_le_champ_col_montagne_identifie_les_cols_sans_le_nom(self):
        lieux = [
            {
                "ville": "Col sans indicateur", "lieu_passage": "",
                "carte": True, "col_montagne": False,
            },
            {
                "ville": "Lieu ordinaire", "lieu_passage": "",
                "carte": True, "col_montagne": True,
            },
        ]
        selection, _ = profil_module._selectionner_lieux_principaux(lieux)
        self.assertEqual([lieu["ville"] for lieu in selection], ["Col sans indicateur"])

    def test_un_col_doit_cumuler_les_deux_cases_de_selection(self):
        self.assertFalse(profil_module._est_col_selectionne({
            "col_montagne": True, "carte": False,
        }))
        self.assertFalse(profil_module._est_col_selectionne({
            "col_montagne": False, "carte": True,
        }))
        self.assertTrue(profil_module._est_col_selectionne({
            "col_montagne": True, "carte": True,
        }))

    def test_les_categories_de_col_sont_normalisees(self):
        cas = (
            ("HC", "HC"),
            ("hors catégorie", "HC"),
            ("H.C.", "HC"),
            ("1", "1"),
            ("2.0", "2"),
            ("categorie 2", "2"),
            ("1ère catégorie", "1"),
            ("3e catégorie", "3"),
            ("3eme categorie", "3"),
            ("4", "4"),
            ("", ""),
            ("non catégorisé", ""),
            (None, ""),
        )
        for brut, attendu in cas:
            with self.subTest(categorie=brut):
                self.assertEqual(
                    profil_module._categorie_col({"categorie_col": brut}), attendu,
                )

    def test_chaque_categorie_de_col_utilise_son_pictogramme(self):
        profil = construire_profil(self._points(), [], [], self._fiche())
        distance = profil["trace"].longueur
        categories = ("HC", "1", "2", "3", "4", "", "inconnue")
        noms_fichiers = ("HC", "1", "2", "3", "4", "Montagne", "Montagne")
        for index, categorie in enumerate(categories, start=1):
            profil["marqueurs"].append({
                "km": distance * index / (len(categories) + 1),
                "altitude": 100,
                "nom": f"Col {index}",
                "type": "col",
                "detail": "",
                "categorie_col": categorie,
            })
        root = ET.fromstring(generer_svg(profil))
        hrefs = [
            element.attrib["{http://www.w3.org/1999/xlink}href"]
            for element in root.iter() if element.tag.endswith("image")
        ]
        for nom in dict.fromkeys(noms_fichiers):
            donnees = base64.b64encode(
                (Path(__file__).resolve().parents[1] / "icones" / f"{nom}.png").read_bytes(),
            ).decode("ascii")
            self.assertEqual(
                hrefs.count(f"data:image/png;base64,{donnees}"),
                noms_fichiers.count(nom),
            )

    def test_une_arrivee_au_sommet_conserve_le_col_et_l_arrivee(self):
        points = self._points()
        cum = self._cum(points)
        km_sommet = cum[-1]
        col = moteur.Col(
            None, km_sommet - 1, km_sommet, 1, 100, 5, 6, 100, 200,
            lat_sommet=points[-1].lat, lon_sommet=points[-1].lon,
            km_sommet_gpx=km_sommet,
        )
        lieux = [{
            "km": 100, "ville": "Col final", "lieu_passage": "Col final",
            "col_montagne": True, "carte": True, "categorie_col": "2",
            "lat": points[-1].lat, "lon": points[-1].lon,
        }]
        with mock.patch.object(profil_module, "detecter_montees", return_value=[col]):
            profil = construire_profil(points, [], lieux, self._fiche())
        finaux = [m for m in profil["marqueurs"] if abs(m["km"] - km_sommet) < 0.001]
        self.assertEqual({m["type"] for m in finaux}, {"col", "arrivee"})

    def test_seuls_les_lieux_coches_pour_la_carte_sont_retenus(self):
        lieux = [
            {
                "ville": f"Lieu {i}", "km_gpx": float(i * 10),
                "intro": True, "carte": i in (3, 7),
            }
            for i in range(12)
        ]
        selection, methode = profil_module._selectionner_lieux_principaux(lieux)
        self.assertEqual(methode, "selection_lieux_carte")
        self.assertEqual([lieu["ville"] for lieu in selection], ["Lieu 3", "Lieu 7"])
        aucun, methode = profil_module._selectionner_lieux_principaux(
            [dict(lieu, carte=False) for lieu in lieux]
        )
        self.assertEqual(methode, "aucun_lieu_carte_coche")
        self.assertEqual(aucun, [])

    def test_le_nom_complet_est_privilegie_pour_un_lieu_principal(self):
        self.assertEqual(
            profil_module._nom_lieu({
                "ville": "Livet-et-Gavet",
                "lieu_passage": "Gavet",
                "nom_complet": "Gavet (Livet-et-Gavet)",
            }),
            "Gavet (Livet-et-Gavet)",
        )

    def test_un_nom_complet_vide_replie_sur_la_commune_pas_sur_le_lieu_de_passage(self):
        self.assertEqual(
            profil_module._nom_lieu({
                "ville": "Éleu-dit-Leauwette",
                "lieu_passage": "Éleu",
                "nom_complet": "",
            }),
            "Éleu-dit-Leauwette",
        )

    def test_les_extremites_utilisent_le_nom_complet_de_la_feuille3(self):
        fiche = self._fiche()
        fiche["longueur_officielle_km"] = 236
        fiche["depart"] = {
            "ville": "Paris",
            "lieu_reel": {
                "ville": "Pierrefitte-sur-Seine",
                "page": "Pierrefitte-sur-Seine",
            },
        }
        fiche["arrivee"] = {
            "ville": "Lille",
            "lieu_reel": {
                "ville": "l'Hippodrome Serge-Charles de Marcq-en-Barœul",
                "page": "Marcq-en-Barœul",
            },
        }
        lieux = [
            {
                "km": 0,
                "ville": "Pierrefitte-sur-Seine",
                "nom_complet": "Pierrefitte-sur-Seine",
                "carte": False,
                "col_montagne": False,
            },
            {
                "km": 236,
                "ville": "Marcq-en-Barœul",
                "nom_complet": "Marcq-en-Barœul - Hippodrome Croisé-Laroche",
                "carte": False,
                "col_montagne": False,
            },
        ]
        profil = construire_profil(self._points(), [], lieux, fiche)
        self.assertEqual(profil["marqueurs"][0]["nom"], "Pierrefitte-sur-Seine")
        self.assertEqual(
            profil["marqueurs"][-1]["nom"],
            "Marcq-en-Barœul - Hippodrome Croisé-Laroche",
        )
        root = ET.fromstring(generer_svg(profil))
        elements = [
            element for element in root.iter()
            if element.tag.endswith("text")
            and element.attrib.get("font-size") in ("40", "25")
        ]
        lignes = ["".join(element.itertext()) for element in elements]
        self.assertEqual(lignes, [
            "PIERREFITTE-SUR-SEINE",
            "MARCQ-EN-BARŒUL",
            "Hippodrome Croisé-Laroche",
        ])
        self.assertEqual(
            [element.attrib["font-size"] for element in elements],
            ["40", "40", "25"],
        )
        self.assertEqual(
            [float(element.attrib["y"]) for element in elements],
            [42, 42, 74],
        )
        altitude_arrivee = next(
            element for element in root.iter()
            if element.tag.endswith("text")
            and element.attrib.get("font-size") == "22"
            and float(element.attrib["x"]) == 1290
        )
        self.assertEqual(
            float(altitude_arrivee.attrib["y"]) - float(elements[-1].attrib["y"]),
            rendu.ECART_ALTITUDE_EXTREMITE,
        )
        self.assertNotIn("Serge-Charles", generer_svg(profil))

    def test_le_fichier_svg_est_genere_sans_geocodage_reseau(self):
        points = self._points(11)
        with tempfile.TemporaryDirectory() as dossier:
            gpx = Path(dossier) / "trace.gpx"
            sortie = Path(dossier) / "profil.svg"
            corps = "\n".join(
                f'<trkpt lat="{point.lat}" lon="{point.lon}"><ele>{point.ele}</ele></trkpt>'
                for point in points
            )
            gpx.write_text(
                '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                + corps + '</trkseg></trk></gpx>',
                encoding="utf-8",
            )
            diagnostic = generer_fichier_profil(
                gpx, self._fiche(), sortie, geocodage=False,
            )
            self.assertTrue(sortie.is_file())
            ET.fromstring(sortie.read_text(encoding="utf-8"))
        self.assertEqual(diagnostic["kilometrage"], "GPX")
        self.assertGreater(diagnostic["distance_gpx_km"], 0)

    def test_le_diagnostic_du_profil_conserve_la_geolocalisation_manuelle(self):
        points = self._points()
        cum = self._cum(points)
        lieux = [{
            "km": 40,
            "ville": "Le Bourg-d'Oisans",
            "nom_complet": "Rochetaillée (Le Bourg-d'Oisans)",
            "carte": True,
            "lat": points[40].lat,
            "lon": points[40].lon,
            "source_geocodage": "BDD",
            "statut_geocodage": "geolocalisation_manuelle",
        }]
        profil = construire_profil(
            points, [], lieux, self._fiche(),
            {"geolocalisations_manuelles": [{
                "ville": "Rochetaillée",
                "lat": points[40].lat,
                "lon": points[40].lon,
            }]},
        )
        manuelles = profil["diagnostic"]["geolocalisations_manuelles"]
        self.assertEqual(len(manuelles), 1)
        self.assertEqual(manuelles[0]["nom"], "Rochetaillée (Le Bourg-d'Oisans)")
        self.assertEqual(manuelles[0]["lat"], points[40].lat)
        self.assertEqual(manuelles[0]["lon"], points[40].lon)
        self.assertAlmostEqual(manuelles[0]["km_gpx"], cum[40])
        ancre = profil["diagnostic"]["association"]["ancres"][0]
        self.assertTrue(ancre["geolocalisation_manuelle"])
        self.assertEqual(ancre["source_geocodage"], "BDD")


if __name__ == "__main__":
    unittest.main()
