import unittest

import pandas as pd

import generateur_wikicode_etape as article
import moteur_parcours as moteur


class TerritoiresTest(unittest.TestCase):
    def test_la_preposition_est_deduite_sans_colonne_bdd(self):
        lignes = [
            ("1", "Seine", "département", "[[Seine (département)|Seine]]"),
            ("2", "Nord", "département", "[[Nord (département français)|Nord]]"),
            ("3", "Ardennes", "département", "[[Ardennes (département)|Ardennes]]"),
            ("4", "Oise", "département", "[[Oise (département)|Oise]]"),
            ("5", "Hainaut", "province", "[[Province de Hainaut|Hainaut]] (Belgique)"),
            ("6", "Brabant wallon", "province", "[[Province du Brabant wallon|Brabant wallon]] (Belgique)"),
            ("7", "Luxembourg (pays)", "/", "[[Luxembourg]]"),
        ]
        df = pd.DataFrame([
            {
                "{{id.etape}}": "0602",
                "{{ordre.territoire}}": ordre,
                "{{nom.territoire}}": nom,
                "{{validite.nom.territoire}}": "✅",
                "{{type.territoire}}": type_territoire,
                "{{wikicode.territoire}}": wikicode,
            }
            for ordre, nom, type_territoire, wikicode in lignes
        ])
        territoires = article.get_territoires_for_stage(df, "0602")
        self.assertEqual(
            [territoire["preposition"] for territoire in territoires],
            ["de la", "du", "des", "de l'", "de", "du", "du"],
        )

    def test_les_regles_couvrent_les_exceptions_linguistiques(self):
        cas = (
            ("Paris", "département", "de"),
            ("La Réunion", "département", "de"),
            ("Mayotte", "département", "de"),
            ("Alava", "province", "de l'"),
            ("East Lothian", "comté", "de l'"),
            ("Aberdeenshire", "comté", "de"),
            ("Hérault", "département", "de l'"),
            ("Haute-Savoie", "département", "de la"),
            ("Yonne", "département", "de l'"),
            ("Asturies", "province", "des"),
            ("Brabant wallon", "province", "du"),
            ("Luxembourg (pays)", "/", "du"),
            ("Monaco", "principauté", "de"),
            ("Jura", "canton", "du"),
            ("Argovie", "canton", "d'"),
            ("Grisons", "canton", "des"),
            ("Bruxelles-Capitale", "region", "de"),
        )
        for nom, type_territoire, attendu in cas:
            with self.subTest(territoire=nom):
                self.assertEqual(
                    moteur._preposition_territoire(nom, type_territoire), attendu,
                )

    def test_les_frontieres_gpx_sont_conservees_pour_le_profil(self):
        df = pd.DataFrame([
            {
                "{{id.etape}}": "0609",
                "{{ordre.territoire}}": ordre,
                "{{nom.territoire}}": nom,
                "{{validite.nom.territoire}}": "✅",
                "{{type.territoire}}": "département",
                "{{wikicode.territoire}}": f"[[{nom}]]",
                "{{km.gpx.frontière}}": frontiere,
            }
            for ordre, nom, frontiere in (
                (1, "Isère", "62,7"),
                (2, "Savoie", "145,8"),
                (3, "Hautes-Alpes", ""),
            )
        ])
        territoires = moteur.get_territoires_for_stage(df, "0609")
        self.assertEqual(
            [territoire["km_gpx_frontiere"] for territoire in territoires],
            ["62,7", "145,8", ""],
        )

    def test_les_phrases_generes_restent_inchangees(self):
        territoires = [
            {
                "nom": "Seine",
                "type": "département",
                "preposition": moteur._preposition_territoire("Seine", "département"),
                "wikicode": "[[Seine (département)|Seine]]",
            },
            {
                "nom": "Nord",
                "type": "département",
                "preposition": moteur._preposition_territoire("Nord", "département"),
                "wikicode": "[[Nord (département français)|Nord]]",
            },
        ]
        self.assertEqual(
            article.build_territoires_phrase(territoires),
            "des départements de la [[Seine (département)|Seine]] "
            "et du [[Nord (département français)|Nord]]",
        )
        luxembourg = [{
            "nom": "Luxembourg (pays)",
            "type": "/",
            "preposition": moteur._preposition_territoire("Luxembourg (pays)", "/"),
            "wikicode": "[[Luxembourg]]",
        }]
        self.assertEqual(article.build_territoires_phrase(luxembourg), "du [[Luxembourg]]")
        hainaut = [{
            "nom": "Hainaut",
            "type": "province",
            "preposition": moteur._preposition_territoire("Hainaut", "province"),
            "wikicode": "[[Province de Hainaut|Hainaut]] (Belgique)",
        }]
        self.assertEqual(
            article.build_territoires_phrase(hainaut),
            "de la province de [[Province de Hainaut|Hainaut]] (Belgique)",
        )


if __name__ == "__main__":
    unittest.main()
