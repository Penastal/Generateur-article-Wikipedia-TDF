import unittest
from unittest import mock

import pandas as pd

import moteur_parcours as moteur


class TableauParcoursTest(unittest.TestCase):
    @staticmethod
    def _fiche():
        territoires = [
            ("Sarthe", "département", "[[Sarthe (département)|Sarthe]]"),
            ("Orne", "département", "[[Orne (département)|Orne]]"),
            (
                "Brabant wallon",
                "province",
                "[[Province du Brabant wallon|Brabant wallon]] (Belgique)",
            ),
        ]
        return {
            "position_etape": 3,
            "reference_parcours": '<ref name=":0">{{Article|titre=Itinéraire}}</ref>',
            "territoires": [
                {
                    "nom": nom,
                    "type": type_territoire,
                    "preposition": moteur._preposition_territoire(nom, type_territoire),
                    "wikicode": wikicode,
                }
                for nom, type_territoire, wikicode in territoires
            ],
            "lieux": [
                {"km": 0, "ville": "Le Mans", "wikicode": "[[Le Mans]]", "departement": "Sarthe"},
                {
                    "km": 9,
                    "ville": "La Bazoge",
                    "wikicode": "[[La Bazoge (Sarthe)|La Bazoge]]",
                    "departement": "Sarthe",
                },
                {"km": 47, "ville": "Alençon", "wikicode": "[[Alençon]]", "departement": "Orne"},
                {
                    "km": 51,
                    "ville": "Valframbert",
                    "wikicode": "[[Valframbert]]",
                    "departement": "Orne",
                },
                {
                    "km": 60,
                    "ville": "Brabant",
                    "wikicode": "[[Brabant]]",
                    "departement": "Brabant wallon (Belgique)",
                },
                {"km": 189, "ville": "Rouen", "wikicode": "[[Rouen]]", "departement": "Orne"},
            ],
        }

    def test_le_wikitable_reprend_la_structure_et_les_liens_demandes(self):
        table = moteur.tableau_parcours(self._fiche())
        self.assertTrue(table.startswith(
            '{| class="wikitable" style="line-height:1.3; font-size:90%;"\n'
            '|+Détail du parcours de la {{3e}} étape<ref name=":0" />\n'
            '! Territoire !! Lieu !! km'
        ))
        self.assertIn("'''[[Sarthe (département)|Département de la Sarthe]]'''", table)
        self.assertIn("'''[[Orne (département)|Département de l'Orne]]'''", table)
        self.assertIn(
            "'''[[Province du Brabant wallon|Province du Brabant wallon]] (Belgique)'''",
            table,
        )
        self.assertIn("| '''[[Le Mans]]'''<br>[[La Bazoge (Sarthe)|La Bazoge]]", table)
        self.assertIn('| align="right" | \'\'\'0\'\'\'<br>9', table)
        self.assertIn("'''[[Rouen]]'''", table)
        self.assertIn("'''189'''", table)
        self.assertEqual(table.count("|-"), 3)
        self.assertTrue(table.endswith("|}"))

    def test_le_tableau_est_place_a_la_fin_de_la_section(self):
        table = moteur.tableau_parcours(self._fiche())
        section = moteur.section_parcours({
            "texte_detaille": "Texte du parcours",
            "raison_sans_gpx": "",
            "alertes": [],
            "tableau_parcours": table,
        })
        self.assertTrue(section.startswith("== Parcours de l'étape ==\nTexte du parcours"))
        self.assertTrue(section.endswith(table))

    def test_un_territoire_inconnu_reste_en_texte_brut_avec_avertissement(self):
        fiche = self._fiche()
        fiche["lieux"] = [{
            "km": 0,
            "ville": "Le Mans",
            "wikicode": "[[Le Mans]]",
            "departement": "Commune inconnue",
        }]
        with mock.patch.object(moteur, "_warn") as avertissement:
            table = moteur.tableau_parcours(fiche)
        self.assertIn("| '''Commune inconnue'''", table)
        self.assertNotIn("Département de la Commune inconnue", table)
        avertissement.assert_called_once()
        self.assertIn("Commune inconnue", avertissement.call_args.args[0])

    def test_les_captions_prologue_premiere_etape_et_sans_position(self):
        for position, attendu in (
            (0, "Détail du parcours du prologue"),
            (1, "Détail du parcours de la {{1re}} étape"),
            (None, "Détail du parcours de l'étape"),
        ):
            with self.subTest(position=position):
                fiche = self._fiche()
                fiche["position_etape"] = position
                fiche["reference_parcours"] = None
                table = moteur.tableau_parcours(fiche)
                self.assertIn("|+" + attendu + "\n", table)
                self.assertNotIn("<ref", table)

    def test_aucun_tableau_sans_lieu(self):
        fiche = self._fiche()
        fiche["lieux"] = []
        self.assertEqual(moteur.tableau_parcours(fiche), "")

    def test_la_fiche_conserve_la_position_et_les_territoires(self):
        row = pd.Series({
            "{{id.etape}}": "0713",
            "Edition": "1952",
            "{{position.etape}}": "3",
            "{{distance.etape}}": "189",
            "{{lien.article.reference.parcours}}": "",
        })
        etapes = pd.DataFrame([row])
        lieux = pd.DataFrame(columns=["{{id.étape}}"])
        territoires = pd.DataFrame([{
            "{{id.etape}}": "0713",
            "{{ordre.territoire}}": "1",
            "{{nom.territoire}}": "Sarthe",
            "{{validite.nom.territoire}}": "✅",
            "{{type.territoire}}": "département",
            "{{wikicode.territoire}}": "[[Sarthe (département)|Sarthe]]",
        }])
        fiche = moteur.construire_fiche(row, etapes, lieux, "0713", territoires)
        self.assertEqual(fiche["position_etape"], 3)
        self.assertEqual([territoire["nom"] for territoire in fiche["territoires"]], ["Sarthe"])


if __name__ == "__main__":
    unittest.main()
