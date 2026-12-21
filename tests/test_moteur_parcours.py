import inspect
import tempfile
import unittest
from pathlib import Path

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
