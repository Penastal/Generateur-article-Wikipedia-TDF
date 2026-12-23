import contextlib
import inspect
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

import generateur_parcours_etape as generateur_parcours
import generateur_wikicode_etape as generateur_article
import moteur_parcours as moteur


class MoteurCommunTest(unittest.TestCase):
    def test_les_points_d_entree_utilisent_le_moteur_commun(self):
        self.assertIs(generateur_parcours.generer_section_parcours, moteur.generer_section_parcours)
        self.assertIs(generateur_parcours.load_data, moteur.load_data)
        self.assertIs(generateur_article.load_data, moteur.load_data)
        self.assertIs(generateur_article.preparer_parcours, moteur.preparer_parcours)
        self.assertIs(generateur_article.DIAGNOSTIC, moteur.DIAGNOSTIC)
        self.assertIs(generateur_article.type_pour_base, moteur.type_pour_base)
        self.assertTrue(callable(generateur_article.generate_article_wikicode))

    def test_la_phrase_de_relief_est_celle_de_la_version_autonome(self):
        phrase = moteur.phrase_relief_partie(
            "La première partie", "", "vallonnée", 12.0, 0.0,
            (20.0, 12.0, 0.0, 5.0, 0.0),
        )
        self.assertIn("le relief se concentrant sur les vingt premiers kilomètres", phrase)
        self.assertNotIn("avec un relief vallonné", phrase)
        self.assertIn(
            "phrases.append(phrase_relief_partie(",
            inspect.getsource(moteur.paragraphe_partie),
        )

    def test_les_valeurs_de_la_base_restent_prioritaires(self):
        with tempfile.TemporaryDirectory() as dossier:
            gpx = self._creer_gpx_montagneux(dossier)
            resultat = moteur.presenter(
                str(gpx),
                self._fiche(),
                {
                    "type_etape": "Étape de plaine",
                    "profil": "un profil manuel",
                    "relief": "un relief manuel",
                    "route": "une route manuelle",
                    "arrivee": "une arrivée manuelle",
                },
            )
        self.assertEqual(resultat["typologie"], "Étape de plaine")
        self.assertEqual(resultat["fragments"]["caracteristique.profil"], "un profil manuel")
        self.assertEqual(resultat["fragments"]["caracteristique.relief"], "un relief manuel")
        self.assertEqual(resultat["fragments"]["caracteristique.route"], "une route manuelle")
        self.assertEqual(resultat["fragments"]["caracteristique.arrivee"], "une arrivée manuelle")
        self.assertTrue(all(source == "BDD" for source in resultat["sources"].values()))
        self.assertEqual(resultat["alertes"], [])

    def test_un_clm_utilise_le_profil_libre_et_documente_ce_choix(self):
        with tempfile.TemporaryDirectory() as dossier:
            gpx = self._creer_gpx_montagneux(dossier)
            points, waypoints = moteur.parse_gpx(str(gpx))
            analyse = moteur.analyser(points, waypoints)
            typologie_libre, motifs_libres = moteur.classifier_detail(analyse, None)
            typologie_clm, motifs_clm = moteur.classifier_detail(analyse, "clm-individuel")
            resultat = moteur.presenter(
                str(gpx),
                self._fiche(),
                {"type_etape": "Étape de contre-la-montre individuel"},
                "clm-individuel",
            )
        self.assertEqual(typologie_libre, "Étape de montagne")
        self.assertEqual(typologie_clm, "Étape de contre-la-montre individuel")
        self.assertTrue(any("type imposé par la base" in motif for motif in motifs_clm))
        self.assertTrue(any("profil décrit" in motif for motif in motifs_clm))
        self.assertTrue(motifs_libres)
        self.assertEqual(
            resultat["fragments"]["caracteristique.profil"],
            moteur.choisir_profil(analyse, typologie_libre),
        )
        self.assertEqual(resultat["fragments"]["caracteristique.profil"], "un parcours de montagne")
        self.assertIn("Le dénivelé positif cumulé", resultat["texte_detaille"])
        self.assertNotIn("Le dénivelé cumulé total", resultat["texte_detaille"])
        chapeau, corps = resultat["texte_detaille"].split("\n\n", 1)
        self.assertEqual(chapeau.count("."), 3)
        self.assertFalse(corps.startswith("L'étape est"))

    def test_la_cote_indique_sa_longueur_et_sa_pente(self):
        cote = moteur.Col(None, 21.9, 23.2, 1.24, 54.3, 4.37, 6.5, 35.0, 89.0)
        texte = moteur.decrire_cote(cote, [])
        attendu = f"une côte (km{moteur.NBSP}23) : 1,2{moteur.NBSP}km à 4,4{moteur.NBSP}%"
        self.assertEqual(texte, attendu)
        self.assertNotIn("dénivelé moyen", texte)

    def test_le_chapeau_chiffre_la_comparaison_de_distance(self):
        texte = moteur.chapeau_parcours({
            "depart": None,
            "arrivee": None,
            "longueur_moyenne_editions_precedentes_km": 262,
            "distance_comparaison_complete": True,
            "distance_comparaison_type": "Étape de plaine",
        }, 236)
        self.assertIn(f"inférieure de 10{moteur.NBSP}%", texte)
        self.assertIn("la moyenne des étapes de plaine des cinq éditions précédentes", texte)
        self.assertIn(f"262{moteur.NBSP}km", texte)
        self.assertNotIn("moyennes connues", texte)

    def test_la_distance_compare_les_types_similaires_sur_cinq_editions(self):
        lignes = []
        for annee in range(2015, 2021):
            lignes.append({
                "Edition": str(annee),
                "{{type.etape}}": "Étape de plaine",
                "{{distance.etape}}": str(100 + (annee - 2015) * 10),
            })
            lignes.append({
                "Edition": str(annee),
                "{{type.etape}}": "Étape de montagne",
                "{{distance.etape}}": "300",
            })
            if annee < 2020:
                type_clm = ("Étape de contre-la-montre individuel" if annee % 2
                            else "Étape de contre-la-montre par équipes")
                lignes.append({
                    "Edition": str(annee),
                    "{{type.etape}}": type_clm,
                    "{{distance.etape}}": str(60 + (annee - 2015) * 5),
                })
        lignes.append({
            "Edition": "2014",
            "{{type.etape}}": "Étape de plaine",
            "{{distance.etape}}": "999",
        })
        etapes = pd.DataFrame(lignes)

        plaine = moteur._statistiques_distance_similarites(etapes, 2020, "Étape de plaine")
        self.assertTrue(plaine["distance_comparaison_complete"])
        self.assertEqual(plaine["longueur_moyenne_editions_precedentes_km"], 120)
        self.assertEqual(plaine["distance_comparaison_nb_etapes"], 5)
        self.assertEqual(plaine["distance_comparaison_editions"], [2019, 2018, 2017, 2016, 2015])
        self.assertEqual(plaine["distance_comparaison_editions_manquantes"], [])

        clm = moteur._statistiques_distance_similarites(
            etapes, 2020, "Étape de contre-la-montre par équipes",
        )
        self.assertTrue(clm["distance_comparaison_complete"])
        self.assertEqual(clm["distance_comparaison_type"], "clm")
        self.assertEqual(clm["longueur_moyenne_editions_precedentes_km"], 70)
        self.assertEqual(clm["distance_comparaison_nb_etapes"], 5)

    def test_la_distance_est_omise_si_une_edition_manque_le_type(self):
        lignes = []
        for annee in range(2015, 2020):
            lignes.append({
                "Edition": str(annee),
                "{{type.etape}}": "Étape de plaine" if annee != 2017 else "",
                "{{distance.etape}}": "200",
            })
        etapes = pd.DataFrame(lignes)
        statistiques = moteur._statistiques_distance_similarites(etapes, 2020, "Étape de plaine")
        self.assertFalse(statistiques["distance_comparaison_complete"])
        self.assertIsNone(statistiques["longueur_moyenne_editions_precedentes_km"])
        self.assertEqual(statistiques["distance_comparaison_editions_manquantes"], [2017])

        fiche = self._fiche()
        fiche.update(statistiques)
        fiche["depart"] = {"ville": "Paris", "page": "Paris"}
        fiche["arrivee"] = {"ville": "Lille", "page": "Lille"}
        phrase = moteur._phrase_routes_chapeau(fiche, 200, {"caracteristique.route": ""})
        self.assertEqual(phrase, "Le tracé relie [[Paris]] à [[Lille]].")
        self.assertNotIn("distance", phrase)

    def test_un_type_vide_exporte_comme_nan_est_ignore(self):
        self.assertIsNone(moteur.type_canonique(float("nan")))
        lignes = [
            {
                "Edition": str(annee),
                "{{type.etape}}": float("nan") if annee == 2017 else "Étape de plaine",
                "{{distance.etape}}": "200",
            }
            for annee in range(2015, 2020)
        ]
        statistiques = moteur._statistiques_distance_similarites(
            pd.DataFrame(lignes), 2020, "Étape de plaine",
        )
        self.assertFalse(statistiques["distance_comparaison_complete"])
        self.assertEqual(statistiques["distance_comparaison_editions_manquantes"], [2017])

    def test_le_chapeau_comporte_trois_phrases(self):
        fiche = self._fiche()
        fiche["longueur_moyenne_editions_precedentes_km"] = 262
        fiche["distance_comparaison_complete"] = True
        fiche["distance_comparaison_type"] = "Étape de plaine"
        texte = moteur.chapeau_parcours(
            fiche,
            236,
            typologie="Étape de plaine",
            fragments={"caracteristique.profil": "un parcours globalement plat"},
            base={"difficultes_repertoriees": 0},
            texte_decoupage="Le parcours forme un ensemble homogène.",
        )
        self.assertEqual(texte.count("."), 3)
        self.assertTrue(texte.startswith(
            "Cette étape de plaine présente un profil globalement plat sans difficulté répertoriée."
        ))
        self.assertIn(f"Sa distance est inférieure de 10{moteur.NBSP}%", texte)
        self.assertNotIn("pavé", texte)
        self.assertNotIn("Hors Catégorie", texte)
        self.assertNotIn("dénivelé positif total", texte)

    def test_le_chapeau_indique_le_denivele_positif_total_sans_ajouter_de_phrase(self):
        analyse = mock.Mock(grandes_ascensions=[], cols=[], denivele_pos_m=1234)
        texte = moteur.chapeau_parcours(
            self._fiche(),
            236,
            typologie="Étape de plaine",
            fragments={"caracteristique.profil": "un parcours globalement plat"},
            analyse=analyse,
            montees=[],
            base={},
            texte_decoupage="Le parcours forme un ensemble homogène.",
        )
        self.assertIn(
            f"sans difficulté majeure, pour un dénivelé positif total d’environ "
            f"1{moteur.NBSP}250{moteur.NBSP}mètres.",
            texte,
        )
        self.assertEqual(texte.count("."), 3)

    def test_la_reference_gallica_est_extraite_et_ajoutee_au_chapeau(self):
        row = pd.Series({
            "{{id.etape}}": "0602",
            "Edition": "1952",
            "{{date.etape}}": "27/06/1952",
            "{{lien.article.reference.parcours}}":
                "https://gallica.bnf.fr/ark:/12148/bd6t51013071/f4.item",
        })
        reference = moteur._reference_parcours(row, pd.DataFrame([row]))
        attendu = (
            "<ref name=\":0\">{{Article|langue=fr|titre=Itinéraire de l'étape.|"
            "périodique=L'Équipe : le stade, l'air, la route|pages=4|date=27 juin 1952|"
            "lire en ligne={{Gallica|id=bd6t51013071/f4}}|accès url=libre}}</ref>"
        )
        self.assertEqual(reference, attendu)

        fiche = self._fiche()
        fiche["reference_parcours"] = reference
        texte = moteur.chapeau_parcours(
            fiche,
            100,
            typologie="Étape de plaine",
            fragments={"caracteristique.profil": "un parcours globalement plat"},
            base={"difficultes_repertoriees": 0},
            texte_decoupage="Le parcours forme un ensemble homogène.",
        )
        self.assertTrue(texte.endswith(" " + reference + "."))
        self.assertIn("Le parcours forme un ensemble homogène " + reference + ".", texte)
        self.assertNotIn("homogène. " + reference, texte)
        self.assertNotIn(".</ref>", texte)
        self.assertEqual(texte.replace(reference, "").count("."), 3)

    def test_la_reference_reprend_le_lien_et_la_date_de_l_etape_precedente(self):
        precedente = pd.Series({
            "{{id.etape}}": "0608",
            "Edition": "1947",
            "{{date.etape}}": "1947-07-02 00:00:00",
            "{{lien.article.reference.parcours}}":
                "https://gallica.bnf.fr/ark:/12148/bd6t599472z/f2.item",
        })
        courante = pd.Series({
            "{{id.etape}}": "0609",
            "Edition": "1947",
            "{{date.etape}}": "1947-07-03 00:00:00",
            "{{lien.article.reference.parcours}}": "",
        })
        reference = moteur._reference_parcours(courante, pd.DataFrame([precedente, courante]))
        self.assertIn("pages=2|date=2 juillet 1947", reference)
        self.assertIn("{{Gallica|id=bd6t599472z/f2}}", reference)
        self.assertNotIn("3 juillet 1947", reference)

    def test_le_chapeau_compte_les_difficultes_detectees(self):
        cotes = [
            moteur.Col(None, 10, 11, 1, 50, 4.5, 6, 0, 50),
            moteur.Col(None, 20, 21, 1, 60, 5, 6, 0, 60),
        ]
        analyse_cotes = mock.Mock(grandes_ascensions=[], cols=cotes)
        texte_cotes = moteur.chapeau_parcours(
            self._fiche(), 100, typologie="Étape vallonnée",
            fragments={"caracteristique.profil": "un parcours vallonné"},
            analyse=analyse_cotes, montees=cotes, base={},
        )
        self.assertIn("avec deux côtes.", texte_cotes)

        grandes = [
            moteur.Col(None, 10, 20, 10, 1000, 7, 9, 0, 1000),
            moteur.Col(None, 30, 40, 10, 1100, 7, 9, 0, 1100),
        ]
        analyse_grandes = mock.Mock(grandes_ascensions=grandes, cols=grandes)
        texte_grandes = moteur.chapeau_parcours(
            self._fiche(), 100, typologie="Étape de montagne",
            fragments={"caracteristique.profil": "un parcours de montagne"},
            analyse=analyse_grandes, montees=grandes, base={},
        )
        self.assertIn("avec un enchaînement de deux grandes ascensions.", texte_grandes)
        self.assertNotIn("Hors Catégorie", texte_grandes)

    def test_la_route_et_l_inedit_tiennent_dans_la_deuxieme_phrase(self):
        fiche = self._fiche()
        fiche["depart"] = {"ville": "Newtown", "page": "Newtown", "departs_avant": 0}
        fiche["arrivee"] = {"ville": "Lille", "page": "Lille", "arrivees_avant": 8}
        texte = moteur.chapeau_parcours(
            fiche,
            100,
            typologie="Étape de plaine",
            fragments={
                "caracteristique.profil": "un parcours globalement plat",
                "caracteristique.route": "sur des secteurs pavés",
            },
            base={"difficultes_repertoriees": 0},
            texte_decoupage="Le parcours forme un ensemble homogène.",
        )
        self.assertEqual(texte.count("."), 3)
        self.assertIn(
            "le parcours emprunte des secteurs pavés ; le parcours est inédit "
            "puisqu'aucune étape du Tour de France n'est encore partie de [[Newtown]]",
            texte,
        )

    def test_les_lieux_reels_et_la_distance_sont_affiches_sans_route(self):
        fiche = self._fiche()
        fiche["depart"] = {
            "ville": "Paris",
            "page": "Paris",
            "lieu_reel": {"ville": "Pierrefitte-sur-Seine", "page": "Pierrefitte-sur-Seine"},
        }
        fiche["arrivee"] = {
            "ville": "Lille",
            "page": "Lille",
            "lieu_reel": {
                "ville": "l'Hippodrome Serge-Charles de Marcq-en-Barœul",
                "page": "Marcq-en-Barœul",
            },
        }
        fiche.update({
            "longueur_moyenne_editions_precedentes_km": 262,
            "distance_comparaison_complete": True,
            "distance_comparaison_type": "Étape de plaine",
        })
        phrase = moteur._phrase_routes_chapeau(fiche, 236, {"caracteristique.route": ""})
        self.assertTrue(phrase.startswith(
            "Le tracé relie [[Paris]] à [[Lille]], avec un départ réel donné "
            "à [[Pierrefitte-sur-Seine]] et une arrivée jugée "
            "à [[Marcq-en-Barœul|l'Hippodrome Serge-Charles de Marcq-en-Barœul]]"
        ))
        self.assertIn(f"; sa distance est inférieure de 10{moteur.NBSP}%", phrase)
        self.assertNotIn("emprunte", phrase)

    def test_une_boucle_bdd_utilise_les_lieux_reels(self):
        reel = {"ville": "Stade municipal", "page": "Stade municipal"}
        fiche = self._fiche()
        fiche["depart"] = {"ville": "Paris", "page": "Paris", "lieu_reel": reel}
        fiche["arrivee"] = {"ville": "Paris", "page": "Paris", "lieu_reel": dict(reel)}
        self.assertTrue(moteur._est_boucle(fiche))
        phrase = moteur._phrase_routes_chapeau(fiche, 20, {"caracteristique.route": ""})
        self.assertTrue(phrase.startswith(
            "Le parcours forme une boucle avec un départ et une arrivée réels à [[Stade municipal]]."
        ))

    def test_une_boucle_gpx_est_detectee_et_ecrite_dans_le_corps(self):
        fiche = self._fiche()
        fiche["depart"] = {
            "ville": "Paris",
            "page": "Paris",
            "lieu_reel": {"ville": "Stade municipal", "page": "Stade municipal"},
        }
        fiche["arrivee"] = {
            "ville": "Paris",
            "page": "Paris",
            "lieu_reel": {"ville": "Vélodrome municipal", "page": "Vélodrome municipal"},
        }
        self.assertFalse(moteur._est_boucle(
            fiche,
            [moteur.Point(45, 6, 100), moteur.Point(46, 7, 100)],
            200,
        ))
        with tempfile.TemporaryDirectory() as dossier:
            gpx = self._creer_gpx_boucle(dossier)
            resultat = moteur.presenter(
                str(gpx),
                fiche,
                {"type_etape": "Étape de contre-la-montre individuel"},
                "clm-individuel",
            )
        texte = resultat["texte_detaille"]
        self.assertIn(
            "Le parcours forme une boucle avec un départ réel à [[Stade municipal]] "
            "et une arrivée réelle à [[Vélodrome municipal]]",
            texte,
        )
        self.assertIn(
            "L'étape forme une boucle avec un départ réel à [[Stade municipal]] "
            "et une arrivée réelle à [[Vélodrome municipal]]",
            texte,
        )
        self.assertNotIn(" va de ", texte)

    def test_le_decoupage_annonce_les_parties_et_leurs_bornes(self):
        trace = mock.Mock()
        trace.dplus_entre.side_effect = lambda km0, km1: 800 if km0 == 0 else 3200
        trace.pente_nette.return_value = 0
        fiche = self._fiche()
        fiche["depart"] = {"ville": "Paris", "page": "Paris"}
        fiche["arrivee"] = {"ville": "Lille", "page": "Lille"}
        lieux = [{"km": 80, "ville": "Amiens", "page": "Amiens"}]
        texte = moteur.phrase_decoupage(trace, [(0, 80), (80, 160)], [], lieux, fiche)
        self.assertTrue(texte.startswith("Le parcours pourrait se décomposer en deux parties :"))
        self.assertIn("un tronçon vallonné de [[Paris]] à [[Amiens]]", texte)
        self.assertIn("un tronçon très accidenté d'[[Amiens]] à [[Lille]]", texte)
        unique = moteur.phrase_decoupage(None, [(0, 235.1)], [], [], self._fiche())
        self.assertIn("d'un seul tenant", unique)
        indisponible = moteur.phrase_decoupage(None, [], [], [], self._fiche())
        self.assertIn("nécessite l'analyse du tracé GPX", indisponible)

    def test_le_depart_reel_est_rappelle(self):
        texte = moteur.depart_avec_precision({
            "ville": "Paris",
            "page": "Paris",
            "lieu_reel": {"ville": "Pierrefitte-sur-Seine", "page": "Pierrefitte-sur-Seine"},
        })
        self.assertEqual(texte, "de [[Paris]] (départ réel à [[Pierrefitte-sur-Seine]])")

    def test_un_type_inconnu_est_signale_sans_etre_remplace(self):
        with tempfile.TemporaryDirectory() as dossier:
            gpx = self._creer_gpx_montagneux(dossier)
            erreurs = io.StringIO()
            with contextlib.redirect_stderr(erreurs):
                resultat = moteur.presenter(
                    str(gpx), self._fiche(), {"type_etape": "Étape acccidentée"},
                )
        self.assertEqual(resultat["typologie"], "Étape acccidentée")
        self.assertEqual(moteur.type_pour_base(resultat), ("Étape de montagne", "analyse GPX"))
        self.assertTrue(any("non reconnu" in alerte for alerte in resultat["alertes"]))
        self.assertIn("non reconnu", erreurs.getvalue())
        section = moteur.section_parcours({**resultat, "raison_sans_gpx": ""})
        self.assertIn("type d'étape non reconnu", section)

    def test_les_altitudes_manquantes_sont_interpolees(self):
        points = [
            moteur.Point(45, 6, None),
            moteur.Point(45, 6, 100.0),
            moteur.Point(45, 6, None),
            moteur.Point(45, 6, 200.0),
            moteur.Point(45, 6, None),
        ]
        self.assertEqual(moteur.lisser_altitudes(points, fenetre=1), [100.0, 100.0, 150.0, 200.0, 200.0])

    def test_un_gpx_trop_pauvre_leve_une_value_error(self):
        points = [moteur.Point(45 + i * 0.0001, 6, 100.0) for i in range(9)]
        with self.assertRaisesRegex(ValueError, "moins de 10 points"):
            moteur.analyser(points, [])

    def test_un_gpx_sans_altitude_declenche_le_secours(self):
        with tempfile.TemporaryDirectory() as dossier:
            points = "\n".join(
                f'      <trkpt lat="{45 + i * 0.0001:.7f}" lon="6"/>'
                for i in range(10)
            )
            gpx = Path(dossier) / "sans_altitude.gpx"
            gpx.write_text(
                '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                + points
                + '</trkseg></trk></gpx>',
                encoding="utf-8",
            )
            etapes = pd.DataFrame([{
                "{{id.etape}}": "0602",
                "Edition": "1947",
                "{{distance.etape}}": "236",
            }])
            lieux = pd.DataFrame(columns=["{{id.étape}}"])
            erreurs = io.StringIO()
            with contextlib.redirect_stderr(erreurs):
                resultat = moteur.preparer_parcours(
                    etapes.iloc[0], etapes, lieux, "0602", str(gpx),
                )
        self.assertIsNone(resultat["gpx"])
        self.assertIn("sans altitude", resultat["raison_sans_gpx"])
        self.assertIn("sans altitude", erreurs.getvalue())

    def test_un_ecart_de_distance_important_ajoute_une_alerte(self):
        with tempfile.TemporaryDirectory() as dossier:
            gpx = self._creer_gpx_montagneux(dossier)
            fiche = self._fiche()
            fiche["longueur_officielle_km"] = 1000.0
            erreurs = io.StringIO()
            with contextlib.redirect_stderr(erreurs):
                resultat = moteur.presenter(str(gpx), fiche)
        self.assertEqual(len(resultat["alertes"]), 1)
        self.assertIn("distance GPX", resultat["alertes"][0])
        self.assertIn("distance GPX", erreurs.getvalue())
        section = moteur.section_parcours({**resultat, "raison_sans_gpx": ""})
        self.assertIn("<!-- Alerte parcours : distance GPX", section)

    def test_les_chemins_gpx_absolus_windows_et_relatifs_sont_resolus(self):
        with tempfile.TemporaryDirectory() as dossier:
            racine = Path(dossier)
            dossier_gpx = racine / "gpx"
            dossier_gpx.mkdir()
            windows = dossier_gpx / "etape_0602.gpx"
            windows.write_text("<gpx/>", encoding="utf-8")
            relatif = dossier_gpx / "1947" / "etape_0603.gpx"
            relatif.parent.mkdir()
            relatif.write_text("<gpx/>", encoding="utf-8")
            with mock.patch.object(moteur, "DOSSIER_SCRIPT", racine), mock.patch.object(moteur, "DOSSIER_GPX", dossier_gpx):
                row_windows = pd.Series({
                    moteur.COL_GPX: r"C:\Users\killi\etape_0602.gpx",
                    "{{id.etape}}": "0602",
                    "Edition": "1947",
                    "{{position.etape}}": "1",
                })
                row_relatif = pd.Series({
                    moteur.COL_GPX: "1947/etape_0603.gpx",
                    "{{id.etape}}": "0603",
                    "Edition": "1947",
                    "{{position.etape}}": "2",
                })
                chemin_windows, raison_windows = moteur.chercher_gpx(row_windows)
                chemin_relatif, raison_relatif = moteur.chercher_gpx(row_relatif)
        self.assertEqual(chemin_windows, windows)
        self.assertEqual(raison_windows, "")
        self.assertEqual(chemin_relatif, relatif)
        self.assertEqual(raison_relatif, "")

    def test_le_geocodage_valide_le_nom_et_utilise_son_cache(self):
        lieu = {
            "km": 22,
            "ville": "La Chapelle-en-Serval",
            "page": "La Chapelle-en-Serval",
            "code_insee": "60145",
        }

        def telecharger(url):
            if "/communes/60145?" in url:
                return json.dumps({
                    "nom": "Chelles", "code": "60145",
                    "centre": {"coordinates": [3.0407, 49.3455]},
                }).encode()
            if "communes?nom=" in url:
                return json.dumps([{
                    "nom": "La Chapelle-en-Serval", "code": "60142",
                    "centre": {"coordinates": [2.5261, 49.1226]},
                }]).encode()
            raise AssertionError(url)

        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier) / "geocodage.json"
            with contextlib.redirect_stderr(io.StringIO()):
                lieux, diagnostic = moteur.geocoder_lieux(
                    [lieu], cache_path=cache, telechargeur=telecharger,
                )
                def interdit(url):
                    raise AssertionError("le cache devrait éviter cet appel")
                cachés, _ = moteur.geocoder_lieux(
                    [lieu], cache_path=cache, telechargeur=interdit,
                )
        self.assertEqual(lieux[0]["code_insee"], "60145")
        self.assertEqual(lieux[0]["code_geocodage"], "60142")
        self.assertEqual(lieux[0]["lat"], 49.1226)
        self.assertEqual(cachés[0]["lon"], 2.5261)
        self.assertIn("Chelles", diagnostic["avertissements"][0])

    def test_le_geocodage_departage_les_homonymes_par_le_gpx(self):
        lieu = {"km": 50, "ville": "Clermont", "page": "Clermont", "code_insee": "60166"}
        points = [moteur.Point(49.0, 2.5, 100)]

        def telecharger(url):
            if "/communes/60166?" in url:
                return json.dumps({
                    "nom": "Coudun", "code": "60166",
                    "centre": {"coordinates": [2.8, 49.4]},
                }).encode()
            return json.dumps([
                {"nom": "Clermont", "code": "09097", "centre": {"coordinates": [1.0, 44.0]}},
                {"nom": "Clermont", "code": "60157", "centre": {"coordinates": [2.5, 49.0]}},
            ]).encode()

        with tempfile.TemporaryDirectory() as dossier:
            with contextlib.redirect_stderr(io.StringIO()):
                lieux, _ = moteur.geocoder_lieux(
                    [lieu], cache_path=Path(dossier) / "cache.json",
                    telechargeur=telecharger, points=points,
                )
        self.assertEqual(lieux[0]["code_geocodage"], "60157")
        self.assertEqual(lieux[0]["statut_geocodage"], "nom_apres_divergence_code_et_trace")

    def test_le_secours_wikidata_resout_une_commune_absente_de_l_api(self):
        lieu = {
            "km": 0, "ville": "Pierrefitte-sur-Seine",
            "page": "Pierrefitte-sur-Seine", "code_insee": "93059",
        }
        points = [moteur.Point(48.965, 2.361, 100)]

        def telecharger(url):
            if "action=wbsearchentities" in url:
                return json.dumps({"search": [
                    {"id": "Q253939", "label": "Pierrefitte-sur-Seine"},
                    {"id": "Q1543301", "label": "canton de Pierrefitte-sur-Seine",
                     "aliases": ["Pierrefitte-sur-Seine"]},
                ]}).encode()
            if "action=wbgetentities" in url:
                return json.dumps({"entities": {
                    "Q253939": {
                        "labels": {"fr": {"value": "Pierrefitte-sur-Seine"}},
                        "claims": {"P625": [{"mainsnak": {"datavalue": {"value": {
                            "latitude": 48.9647, "longitude": 2.3608,
                            "globe": "http://www.wikidata.org/entity/Q2",
                        }}}}]},
                    },
                    "Q1543301": {
                        "labels": {"fr": {"value": "canton de Pierrefitte-sur-Seine"}},
                        "claims": {"P625": [{"mainsnak": {"datavalue": {"value": {
                            "latitude": 48.0, "longitude": 2.0,
                            "globe": "http://www.wikidata.org/entity/Q2",
                        }}}}]},
                    },
                }}).encode()
            if "/communes/93059?" in url:
                return b"{}"
            return b"[]"

        with tempfile.TemporaryDirectory() as dossier:
            with contextlib.redirect_stderr(io.StringIO()):
                lieux, _ = moteur.geocoder_lieux(
                    [lieu], cache_path=Path(dossier) / "cache.json",
                    telechargeur=telecharger, points=points,
                )
        self.assertEqual(lieux[0]["qid_wikidata"], "Q253939")
        self.assertEqual(lieux[0]["source_geocodage"], "wikidata.org")
        self.assertAlmostEqual(lieux[0]["lat"], 48.9647)

    def test_le_geocodage_reessaie_une_limitation_de_debit(self):
        lieu = {"km": 0, "ville": "Paris", "page": "Paris", "code_insee": "75056"}
        appels = []

        def telecharger(url):
            appels.append(url)
            if len(appels) == 1:
                erreur = Exception("429")
                erreur.code = 429
                raise erreur
            return json.dumps({
                "nom": "Paris", "code": "75056",
                "centre": {"coordinates": [2.347, 48.8589]},
            }).encode()

        with tempfile.TemporaryDirectory() as dossier:
            with mock.patch.object(moteur.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
                lieux, _ = moteur.geocoder_lieux(
                    [lieu], cache_path=Path(dossier) / "cache.json", telechargeur=telecharger,
                )
        self.assertEqual(len(appels), 2)
        self.assertEqual(lieux[0]["statut_geocodage"], "code_insee_valide")

    def test_le_recalage_interpole_par_morceaux_entre_les_ancres(self):
        points = [moteur.Point(45, 6 + i * 0.01, 100) for i in range(101)]
        cum = [0.0]
        for i in range(1, len(points)):
            cum.append(cum[-1] + moteur.haversine_km(points[i - 1], points[i]))
        lieux = [
            {"km": 20, "ville": "A", "page": "A", "lat": points[10].lat, "lon": points[10].lon},
            {"km": 50, "ville": "B", "page": "B", "lat": points[40].lat, "lon": points[40].lon},
            {"km": 80, "ville": "C", "page": "C", "lat": points[70].lat, "lon": points[70].lon},
        ]
        recalage = moteur.construire_recalage(points, cum, lieux, 100)
        self.assertEqual(recalage.methode, "ancres_geographiees")
        self.assertEqual(recalage.diagnostic["nb_ancres_interieures"], 3)
        self.assertAlmostEqual(recalage.vers_officiel(cum[40]), 50)
        self.assertAlmostEqual(recalage.vers_gpx(50), cum[40])
        milieu = (cum[10] + cum[40]) / 2
        self.assertAlmostEqual(recalage.vers_officiel(milieu), 35)
        longueur_gpx = cum[40] - cum[10]
        col = moteur.Col(None, cum[10], cum[40], longueur_gpx, 100, 5, 6, 0, 100,
                         lat_sommet=points[40].lat, lon_sommet=points[40].lon,
                         km_sommet_gpx=cum[40])
        recalage.appliquer_montees([col])
        self.assertAlmostEqual(col.km_debut, 20)
        self.assertAlmostEqual(col.km_sommet, 50)
        self.assertEqual(col.longueur_km, longueur_gpx)
        self.assertEqual(col.pente_moyenne, 5)
        self.assertEqual(col.km_sommet_gpx, cum[40])
        trace = moteur.Trace(points, [])
        recalage.appliquer_trace(trace)
        self.assertAlmostEqual(trace.longueur, 100)
        self.assertAlmostEqual(trace.cum[40], 50)

    def test_le_recalage_respecte_les_deux_passages_d_une_boucle(self):
        points = [moteur.Point(45, 6 + i * 0.01, 100) for i in range(51)]
        points += [moteur.Point(45, 6 + (100 - i) * 0.01, 100) for i in range(51, 101)]
        cum = [0.0]
        for i in range(1, len(points)):
            cum.append(cum[-1] + moteur.haversine_km(points[i - 1], points[i]))
        lieux = [
            {"km": 20, "ville": "Boucle", "page": "Boucle",
             "lat": points[30].lat, "lon": points[30].lon},
            {"km": 80, "ville": "Boucle", "page": "Boucle",
             "lat": points[70].lat, "lon": points[70].lon},
        ]
        recalage = moteur.construire_recalage(points, cum, lieux, 100)
        self.assertAlmostEqual(lieux[0]["km_gpx"], cum[30])
        self.assertAlmostEqual(lieux[1]["km_gpx"], cum[70])
        self.assertLess(lieux[0]["km_gpx"], lieux[1]["km_gpx"])
        self.assertEqual(recalage.diagnostic["nb_ancres_interieures"], 2)

    def test_la_difficulte_distingue_lieu_exact_alentours_et_repli(self):
        cote = moteur.Col(
            None, 19, 20, 1, 50, 5, 6, 0, 50,
            lat_sommet=45, lon_sommet=4, km_sommet_gpx=20,
        )
        exact = {"km": 20, "km_gpx": 20, "ville": "Villefranche-sur-Saône",
                 "page": "Villefranche-sur-Saône", "lat": 45, "lon": 4}
        alentour = dict(exact, km=23, km_gpx=23, lat=45.03)
        loin = dict(exact, lat=46)
        self.assertIn("une côte à [[Villefranche-sur-Saône]]", moteur.decrire_cote(cote, [exact]))
        self.assertIn(
            "une côte aux alentours de [[Villefranche-sur-Saône]]",
            moteur.decrire_cote(cote, [alentour]),
        )
        self.assertEqual(
            moteur.decrire_cote(cote, [loin]),
            f"une côte (km{moteur.NBSP}20) : 1{moteur.NBSP}km à 5{moteur.NBSP}%",
        )

    def test_les_lieux_repetes_a_des_km_differents_sont_conserves(self):
        colonnes = {
            "{{id.étape}}": ["0602", "0602", "0602"],
            "{{kilometrage}}": ["20", "20", "80"],
            "{{nom.commune}}": ["Boucle", "Boucle", "Boucle"],
            "{{nom.complet.lieu}}": ["Nom complet", "Nom complet", "Nom complet"],
            "{{departement.commune}}": ["Boucle", "Boucle", "Boucle"],
            "{{article.wikipédia.lieu.traversee}}": ["Boucle", "Boucle", "Boucle"],
            "{{selection.lieu.intro}}": ["", "", ""],
            "{{selection.lieux.carte}}": ["TRUE", "", "FALSE"],
            "{{col.montagne}}": ["TRUE", "", "FALSE"],
            "{{categorie.col}}": ["HC", "", "4"],
            "{{code.insee.commune}}": ["12345", "12345", "12345"],
        }
        lieux = moteur.get_tous_lieux_for_stage(pd.DataFrame(colonnes), "0602")
        self.assertEqual([lieu["km"] for lieu in lieux], [20, 80])
        self.assertEqual(lieux[0]["code_insee"], "12345")
        self.assertEqual(lieux[0]["departement"], "Boucle")
        self.assertEqual(lieux[0]["nom_complet"], "Nom complet")
        self.assertTrue(lieux[0]["carte"])
        self.assertFalse(lieux[1]["carte"])
        self.assertTrue(lieux[0]["col_montagne"])
        self.assertEqual(lieux[0]["categorie_col"], "HC")
        self.assertFalse(lieux[1]["col_montagne"])
        self.assertEqual(lieux[1]["categorie_col"], "4")

    def test_la_geolocalisation_manuelle_lit_les_coordonnees_et_ignore_les_booleens(self):
        self.assertEqual(
            moteur._coordonnees_manuelles("45.114035, 6.005920"),
            (45.114035, 6.00592),
        )
        for valeur in (None, "", float("nan"), False, True, "FALSE", "TRUE"):
            with self.subTest(valeur=valeur):
                self.assertIsNone(moteur._coordonnees_manuelles(valeur))
        for valeur in ("45.114035", "91, 6", "abc, 6", "45, 6, 7"):
            with self.subTest(valeur=valeur):
                self.assertIsNone(moteur._coordonnees_manuelles(valeur))

    def test_la_colonne_geolocalisation_manuelle_est_lue_dans_les_lieux(self):
        colonnes = {
            "{{id.étape}}": ["0609", "0609"],
            "{{kilometrage}}": ["42", "43"],
            "{{nom.commune}}": ["Le Bourg-d'Oisans", "Le Bourg-d'Oisans"],
            "{{geolocalisation.manuelle}}": ["45.114035, 6.005920", "FALSE"],
        }
        lieux = moteur.get_tous_lieux_for_stage(pd.DataFrame(colonnes), "0609")
        self.assertEqual(
            [lieu["geolocalisation_manuelle"] for lieu in lieux],
            ["45.114035, 6.005920", "FALSE"],
        )

    def test_la_geolocalisation_manuelle_evite_le_reseau_et_alimente_le_diagnostic(self):
        lieu = {
            "km": 42,
            "ville": "Rochetaillée",
            "page": "Le Bourg-d'Oisans",
            "nom_complet": "Rochetaillée (Le Bourg-d'Oisans)",
            "code_insee": "38052",
            "geolocalisation_manuelle": "45.114035, 6.005920",
        }

        def interdit(url):
            raise AssertionError("une coordonnée manuelle ne doit pas appeler le réseau")

        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier) / "geocodage.json"
            with contextlib.redirect_stderr(io.StringIO()):
                lieux, diagnostic = moteur.geocoder_lieux(
                    [lieu], cache_path=cache, telechargeur=interdit,
                )
            self.assertFalse(cache.exists())
        self.assertEqual(lieux[0]["lat"], 45.114035)
        self.assertEqual(lieux[0]["lon"], 6.00592)
        self.assertEqual(lieux[0]["source_geocodage"], "BDD")
        self.assertEqual(lieux[0]["statut_geocodage"], "geolocalisation_manuelle")
        self.assertEqual(diagnostic["nb_geolocalisations_manuelles"], 1)
        self.assertEqual(diagnostic["geolocalisations_manuelles"], [{
            "ville": "Rochetaillée", "lat": 45.114035, "lon": 6.00592,
        }])
        self.assertEqual(diagnostic["avertissements"], [])

    def test_une_geolocalisation_invalide_avertit_mais_un_false_reste_ignore(self):
        lieux = [
            {
                "km": 42, "ville": "Invalide", "page": "Invalide",
                "geolocalisation_manuelle": "45.114035",
            },
            {
                "km": 50, "ville": "Sans coordonnée", "page": "Sans coordonnée",
                "geolocalisation_manuelle": "FALSE",
            },
        ]

        def telecharger(url):
            nom = "Invalide" if "Invalide" in url else "Sans coordonnée"
            lat = 45.0 if nom == "Invalide" else 46.0
            return json.dumps([{
                "nom": nom, "code": "",
                "centre": {"coordinates": [6.0, lat]},
            }]).encode()

        with tempfile.TemporaryDirectory() as dossier:
            with contextlib.redirect_stderr(io.StringIO()):
                resolus, diagnostic = moteur.geocoder_lieux(
                    lieux, cache_path=Path(dossier) / "cache.json",
                    telechargeur=telecharger,
                )
        self.assertEqual([lieu["lat"] for lieu in resolus], [45.0, 46.0])
        self.assertTrue(all(
            lieu["statut_geocodage"] == "nom_seul" for lieu in resolus
        ))
        self.assertEqual(diagnostic["nb_geolocalisations_manuelles"], 0)
        self.assertEqual(len(diagnostic["avertissements"]), 1)
        self.assertIn("Invalide", diagnostic["avertissements"][0])
        self.assertIn("invalide", diagnostic["avertissements"][0])
        self.assertNotIn("Sans coordonnée", diagnostic["avertissements"][0])

    def test_une_ancre_manuelle_conserve_sa_source_dans_le_recalage(self):
        points = [moteur.Point(45, 6 + i * 0.01, 100) for i in range(101)]
        cum = [0.0]
        for i in range(1, len(points)):
            cum.append(cum[-1] + moteur.haversine_km(points[i - 1], points[i]))
        lieux = [
            {
                "km": 20, "ville": "Automatique", "page": "Automatique",
                "lat": points[20].lat, "lon": points[20].lon,
                "source_geocodage": "geo.api.gouv.fr",
                "statut_geocodage": "code_insee_valide",
            },
            {
                "km": 60, "ville": "Rochetaillée", "page": "Rochetaillée",
                "lat": points[60].lat, "lon": points[60].lon,
                "source_geocodage": "BDD",
                "statut_geocodage": "geolocalisation_manuelle",
            },
        ]
        recalage = moteur.construire_recalage(points, cum, lieux, 100)
        self.assertEqual(recalage.diagnostic["nb_ancres_manuelles"], 1)
        manuelle = recalage.diagnostic["ancres_manuelles"][0]
        self.assertEqual(manuelle["ville"], "Rochetaillée")
        self.assertTrue(manuelle["geolocalisation_manuelle"])
        self.assertEqual(manuelle["source_geocodage"], "BDD")
        self.assertEqual(manuelle["lat"], points[60].lat)
        self.assertEqual(manuelle["lon"], points[60].lon)
        automatique = next(
            ancre for ancre in recalage.ancres if ancre["ville"] == "Automatique"
        )
        self.assertFalse(automatique.get("geolocalisation_manuelle", False))
        self.assertAlmostEqual(recalage.vers_gpx(20), cum[20])
        self.assertAlmostEqual(recalage.vers_gpx(60), cum[60])

    @staticmethod
    def _fiche():
        return {
            "depart": None,
            "arrivee": None,
            "lieux": [],
            "longueur_officielle_km": None,
            "longueur_moyenne_editions_precedentes_km": None,
        }

    @staticmethod
    def _creer_gpx_boucle(dossier):
        points = []
        for i in range(41):
            angle = 2 * math.pi * i / 40
            lat = 45 + 0.001 * math.cos(angle)
            lon = 6 + 0.001 * math.sin(angle)
            points.append(
                f'      <trkpt lat="{lat:.7f}" lon="{lon:.7f}"><ele>100</ele></trkpt>'
            )
        contenu = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">\n'
            '  <trk><trkseg>\n'
            + "\n".join(points)
            + '\n  </trkseg></trk>\n</gpx>\n'
        )
        chemin = Path(dossier) / "boucle.gpx"
        chemin.write_text(contenu, encoding="utf-8")
        return chemin

    @staticmethod
    def _creer_gpx_montagneux(dossier):
        points = []
        for i in range(40):
            points.append(
                f'      <trkpt lat="{45 + i * 0.0001:.7f}" lon="6">'
                f'<ele>{i * 25}</ele></trkpt>'
            )
        contenu = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">\n'
            '  <trk><trkseg>\n'
            + "\n".join(points)
            + '\n  </trkseg></trk>\n</gpx>\n'
        )
        chemin = Path(dossier) / "montagneux.gpx"
        chemin.write_text(contenu, encoding="utf-8")
        return chemin


if __name__ == "__main__":
    unittest.main()
