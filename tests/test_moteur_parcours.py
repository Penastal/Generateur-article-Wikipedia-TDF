import contextlib
import inspect
import io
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
        }, 236)
        self.assertIn(f"inférieure de 10{moteur.NBSP}%", texte)
        self.assertIn("la moyenne des étapes des éditions précédentes", texte)
        self.assertIn(f"262{moteur.NBSP}km", texte)
        self.assertNotIn("moyennes connues", texte)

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
