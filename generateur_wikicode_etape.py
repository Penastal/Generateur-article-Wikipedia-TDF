# -*- coding: utf-8 -*-
"""
Générateur de wikicode pour les articles d'étape du Tour de France.

Ce script lit la base de données Google Sheets "BDD_etapes_TDF" et génère,
à partir d'un id.etape (ex: "0602"), le début du wikicode de l'article :
- le bandeau de titre
- {{Article général}}
- {{Cycling race/stageinfobox}}
- le premier paragraphe d'introduction (lieux de départ/arrivée)
- le second paragraphe (distance, type d'étape, profil, territoires
  traversés, principaux lieux de passage)
- le troisième paragraphe ("Il s'agit de la Xe étape des N prévues de cette
  Ne édition...", contexte de départ de l'édition, leaders des classements
  au départ de l'étape)
- la section « Parcours de l'étape » : analyse du fichier GPX de l'étape
  (colonne {{emplacement.fichier.gpx}} de la base) -> typologie (plaine,
  vallonnée, moyenne montagne, montagne), profil, côtes, final, texte détaillé
  en plusieurs parties. Le type d'étape et la description synthétique du profil
  sont aussi calculés d'après le GPX quand ils sont vides dans la base.

Le moteur GPX est mutualisé dans `moteur_parcours.py`.

La logique conditionnelle reprend les règles indiquées dans les commentaires
du document Word fourni, complétées par les précisions données en
conversation pour les territoires et lieux traversés.

Installation :
    pip install pandas requests

Utilisation :
    python generateur_wikicode_etape.py
    (puis entrer l'id de l'étape quand demandé, ex: 0602 ; on peut en enchaîner
    plusieurs sans relancer le script. Commandes : "maj" = recharger la base
    depuis Google Sheets, "q" = quitter)

Rapidité : les onglets sont téléchargés en parallèle puis gardés dans le
dossier "cache_bdd" (à côté du script) pendant CACHE_DUREE_MIN minutes.

    ou en important la fonction :
        from generateur_wikicode_etape import generate_article_wikicode, load_data
        df, df_terr, df_lieux, df_ed, df_eng = load_data()
        print(generate_article_wikicode(df, df_terr, df_lieux, df_ed, "0602", df_eng))
"""

from __future__ import annotations

import re
import sys
import unicodedata

import pandas as pd

from moteur_parcours import (
    CACHE_DUREE_MIN,
    DIAGNOSTIC,
    _a_lieu,
    _clean,
    _elision,
    _genre_lieu,
    _get,
    _is_checked,
    _is_na,
    _norm_txt,
    _resolve_col,
    _to_int,
    _warn,
    chercher_gpx,
    get_stage_row,
    load_data,
    nombre_en_lettres_feminin,
    normalize_id,
    preparer_parcours,
    section_parcours,
    type_pour_base,
)

# Noms des colonnes de l'onglet #6. La colonne contenant l'année de l'édition
# est cherchée parmi les candidats ci-dessous (ajustez si besoin).
COL_EDITION_ANNEE_CANDIDATES = ["{{annee.edition.tour}}", "Edition", "{{annee.edition}}", "Année", "Annee"]

COL_EDITION_POSITION = "{{position.edition.tour.numerique}}"   # ex: 39

COL_EDITION_NB_ETAPES = "{{nb.etape.litteral}}"                # ex: vingt-trois

COL_EDITION_NB_ETAPES_NUM = "{{nb.etape.numérique}}"           # ex: 23 (secours si la colonne littérale est vide)

COL_EDITION_CONTEXTE = "{{contexte.depart.edition}}"           # texte "dont X a pris le départ..."

# Onglet #1 : texte du résumé court de la course (inséré après l'introduction).
COL_RESUME_COURSE = "{{resume.court.course}}"

# Onglet #1 : colonne valant "Départ" sur la 1re étape de l'édition et
# "Arrivée" sur la dernière.
# (la BDD contient actuellement "{{depart.arriveetour}}", sans point : les deux
# graphies sont acceptées)
COL_DEPART_ARRIVEE_TOUR_CANDIDATES = ["{{depart.arrivee.tour}}", "{{depart.arriveetour}}"]

COL_ENGAGES_ANNEE_CANDIDATES = ["Edition", "{{annee.edition.tour}}", "{{annee.edition}}",
                                "{{edition}}", "Année", "Annee", "{{annee}}"]

COL_ENGAGES_COUREUR = "{{coureur}}"

COL_ENGAGES_ARTICLE_CANDIDATES = ["{{article.wikipédia}}", "{{article.wikipedia}}"]

MOIS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril",
    5: "mai", 6: "juin", 7: "juillet", 8: "août",
    9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}

# Mots-groupes utilisés pour lister plusieurs territoires du même type
# ("le département" / "les départements", etc.). À compléter si de
# nouveaux types de territoires apparaissent dans la BDD (ex: "district",
# "comté"...).
TYPE_SINGULAR_PREFIX = {
    "département": "du département",
    "province": "de la province",
    "canton": "du canton",
    "principauté": "de la principauté",
    "région": "de la région",
    "region": "de la région",
}

TYPE_PLURAL_PREFIX = {
    "département": "des départements",
    "province": "des provinces",
    "canton": "des cantons",
    "principauté": "des principautés",
    "région": "des régions",
    "region": "des régions",
}

TERRITOIRES_PLURIELS = {
    "alpes-de-haute-provence", "alpes-maritimes", "ardennes", "asturies",
    "basses-alpes", "basses-pyrenees", "bouches-du-rhone", "cotes-d'armor",
    "cotes-du-nord", "deux-sevres", "grisons", "hautes-alpes",
    "hautes-pyrenees", "hauts-de-seine", "iles baleares", "landes",
    "pyrenees-atlantiques", "pyrenees-orientales", "vosges", "west midlands",
    "yvelines",
}

TERRITOIRES_MASCULINS = {
    "bas-rhin", "brabant flamand", "brabant wallon", "calvados", "cantal",
    "cher", "danemark du nord", "doubs", "finistere", "gard", "gers",
    "haut-rhin", "jura", "jutland central", "jutland du sud", "loir-et-cher",
    "loiret", "lot", "lot-et-garonne", "morbihan", "nord", "north yorkshire",
    "pas-de-calais", "puy-de-dome", "rhone", "south yorkshire", "sud sardaigne",
    "tarn", "tarn-et-garonne", "territoire de belfort", "tessin", "val-d'oise",
    "val-de-marne", "valais", "var", "vaucluse", "west sussex", "west yorkshire",
}

TERRITOIRES_SANS_ELISION = {
    "aberdeenshire", "anglesey (ynys mon)", "angus", "argyll and bute",
    "ascoli piceno", "ayrshire (divise en 3)", "east riding of yorkshire",
    "inverness-shire", "isernia", "oristano", "udine",
}

PREPOSITIONS_TERRITOIRES_EXCEPTIONS = {
    "paris": "de",
    "la reunion": "de",
    "mayotte": "de",
    "alava": "de l'",
    "east lothian": "de l'",
    "east sussex": "de l'",
    "luxembourg (pays)": "du",
}


def _elision_territoire(nom_normalise: str) -> bool:
    premier_mot = nom_normalise.split(" ")[0] if nom_normalise else ""
    if not premier_mot:
        return False
    if premier_mot.startswith("h"):
        return nom_normalise == "herault"
    return premier_mot[0] in "aeiouyœæ"


def _preposition_territoire(nom: str, type_territoire: str) -> str:
    cle = _norm_txt(nom)
    type_normalise = _norm_txt(type_territoire)
    if cle in PREPOSITIONS_TERRITOIRES_EXCEPTIONS:
        return PREPOSITIONS_TERRITOIRES_EXCEPTIONS[cle]
    if cle in TERRITOIRES_PLURIELS:
        return "des"
    if cle in TERRITOIRES_MASCULINS:
        return "du"
    if cle not in TERRITOIRES_SANS_ELISION and _elision_territoire(cle):
        return "de l'" if type_normalise == "departement" else "d'"
    return "de la" if type_normalise == "departement" else "de"


# Classements mentionnés dans la phrase "Au départ de l'étape, ...", dans
# l'ordre d'apparition. Pour chacun : colonne du leader, de sa nationalité
# et de son équipe (None = non applicable), et le libellé de la mention.
CLASSEMENTS_DEPART = [
    {"cle": "general", "arrivee": "{{leader.classement.general.arrivee}}", "libelle": "mène le classement général",
     "leader": "{{leader.classement.general.départ}}",
     "nat": "{{nationalite.leader.classement.general.depart}}",
     "equipe": "{{equipe.leader.classement.general.depart}}"},
    {"cle": "montagne", "arrivee": "{{leader.classement.montagne.arrivee}}", "libelle": "celui de la montagne",
     "leader": "{{leader.classement.montagne.depart}}",
     "nat": "{{nationalite.leader.classement.montagne.depart}}",
     "equipe": "{{equipe.leader.classement.montagne.depart}}"},
    {"cle": "points", "arrivee": "{{leader.classement.points.arrivee}}", "libelle": "celui par points",
     "leader": "{{leader.classement.points.depart}}",
     "nat": "{{nationalite.leader.classement.points.depart}}",
     "equipe": "{{equipe.leader.classement.points.depart}}"},
    {"cle": "jeune", "arrivee": "{{leader.classement.jeune.arrivee}}", "libelle": "celui du meilleur jeune",
     "leader": "{{leader.classement.jeune.depart}}",
     "nat": "{{nationalite.leader.classement.jeune.depart}}",
     "equipe": "{{equipe.leader.classement.jeune.depart}}"},
    {"cle": "combine", "arrivee": "{{leader.classement.combine.arrivee}}", "libelle": "celui du combiné",
     "leader": "{{leader.classement.combine.depart}}",
     "nat": "{{nationalite.leader.classement.combine.depart}}",
     "equipe": "{{equipe.leader.classement.combine.depart}}"},
    {"cle": "equipe", "arrivee": "{{leader.classement.meilleure.equipe.arrivee}}", "libelle": "celui de la meilleure équipe",
     "leader": "{{leader.classement.meilleure.equipe.depart}}",
     "nat": None, "equipe": None},
]

# Nationalités commençant par un "h" aspiré (pas d'élision : "le Hongrois").
NATIONALITES_H_ASPIRE = {"hongrois", "hongroise", "haïtien", "haïtienne"}

def get_territoires_for_stage(df: pd.DataFrame, id_etape: str) -> list:
    """
    Retourne la liste des territoires traversés par l'étape, triée par
    {{ordre.territoire}}, sous forme de dicts {nom, type, preposition,
    wikicode}. Ne garde que les lignes marquées valides
    ({{validite.nom.territoire}} coché).
    """
    id_etape = normalize_id(id_etape)
    subset = df[df["{{id.etape}}"] == id_etape].copy()
    if subset.empty:
        return []

    subset = subset[subset["{{validite.nom.territoire}}"].apply(_is_checked)]
    subset["_ordre"] = subset["{{ordre.territoire}}"].apply(lambda v: int(_clean(v)))
    subset = subset.sort_values("_ordre")

    territoires = []
    for _, r in subset.iterrows():
        nom = _clean(r["{{nom.territoire}}"])
        type_territoire = _clean(r["{{type.territoire}}"])
        territoires.append({
            "nom": nom,
            "type": type_territoire,
            "preposition": _preposition_territoire(nom, type_territoire),
            "wikicode": _clean(r["{{wikicode.territoire}}"]),
        })
    return territoires

def get_lieux_for_stage(df: pd.DataFrame, id_etape: str) -> list:
    """
    Retourne la liste (dans l'ordre du parcours, via {{kilometrage}}) des
    wikicodes des lieux de passage sélectionnés pour l'intro
    ({{selection.lieu.intro}} coché).
    """
    id_etape = normalize_id(id_etape)
    subset = df[df["{{id.étape}}"] == id_etape].copy()
    if subset.empty:
        return []

    subset = subset[subset["{{selection.lieu.intro}}"].apply(_is_checked)]
    subset["_km"] = subset["{{kilometrage}}"].apply(_parse_km)
    subset = subset.sort_values("_km")

    return [_clean(r["{{wikicode.lieu.passage}}"]) for _, r in subset.iterrows()]

def _is_nd(value) -> bool:
    """Vrai si la valeur vaut 'ND' : le classement n'est pas encore actif à ce stade."""
    return _clean(value).upper() in ("ND", "N/D")

def _parse_km(value) -> float:
    """Extrait la valeur numérique d'un champ kilométrage type '128 km'."""
    v = _clean(value)
    match = re.search(r"[\d.,]+", v)
    if not match:
        return 0.0
    return float(match.group(0).replace(",", "."))

def build_date_wikicode(date_str: str) -> str:
    """
    Convertit une date "jj/mm/aaaa" (colonne {{date.etape}}) en
    "{{Date|jj|mois|aaaa}}".
    """
    date_str = _clean(date_str)
    jour, mois, annee = date_str.split("/")
    mois_nom = MOIS_FR[int(mois)]
    return f"{{{{Date|{int(jour)}|{mois_nom}|{annee}}}}}"

def build_ordinal_template(position_num: int) -> str:
    """
    Construit le template d'ordinal wikipédia ({{1re|...}}, {{2e|...}}, etc.)
    en fonction du numéro d'étape.

    Hypothèse (non explicitement précisée dans les commentaires du docx,
    mais nécessaire pour un wikicode correct) : la 1re étape utilise le
    template féminin "1re" (accord avec "étape"), les suivantes utilisent
    "Ne" (2e, 3e, 4e...).
    """
    if position_num == 1:
        return "1re"
    return f"{position_num}e"

_CARD_UNITES = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit",
                "neuf", "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize"]

_CARD_DIZAINES = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}

def _cardinal_tirets(n: int) -> str:
    """Nombre de 1 à 999 en lettres, avec traits d'union (orthographe rectifiée) :
    21 -> 'vingt-et-un', 80 -> 'quatre-vingts', 101 -> 'cent-un'."""
    if n < 17:
        return _CARD_UNITES[n]
    if n < 20:
        return "dix-" + _CARD_UNITES[n - 10]
    if n < 70:
        d, u = divmod(n, 10)
        if u == 0:
            return _CARD_DIZAINES[d]
        return f"{_CARD_DIZAINES[d]}-et-un" if u == 1 else f"{_CARD_DIZAINES[d]}-{_CARD_UNITES[u]}"
    if n < 80:
        reste = n - 60
        return "soixante-et-onze" if reste == 11 else "soixante-" + _cardinal_tirets(reste)
    if n < 100:
        return "quatre-vingts" if n == 80 else "quatre-vingt-" + _cardinal_tirets(n - 80)
    centaines, reste = divmod(n, 100)
    if reste == 0:
        return "cent" if centaines == 1 else f"{_CARD_UNITES[centaines]}-cents"
    tete = "cent" if centaines == 1 else f"{_CARD_UNITES[centaines]}-cent"
    return f"{tete}-{_cardinal_tirets(reste)}"

def ordinal_feminin(n: int) -> str:
    """3 -> 'troisième', 1 -> 'première', 21 -> 'vingt-et-unième', 59 -> 'cinquante-neuvième'."""
    if n <= 0:
        return ""
    if n == 1:
        return "première"
    if n >= 1000:
        return f"{n}e"
    mot = _cardinal_tirets(n)
    if mot.endswith("cinq"):
        return mot + "uième"
    if mot.endswith("neuf"):
        return mot[:-1] + "vième"
    if mot.endswith("trois"):             # le "s" de "trois" se conserve : troisième
        return mot + "ième"
    if mot.endswith(("e", "s")):          # quatre, onze, trente... / trois, vingts, cents
        return mot[:-1] + "ième"
    return mot + "ième"

def occurrence_en_lettres(valeur) -> str:
    """
    Convertit le nombre d'accueils du Tour par une ville en texte :
    3 -> 'troisième fois'. Une valeur déjà écrite en lettres
    (ancien format, ex: 'troisième fois') est conservée telle quelle.
    Retourne '' si la valeur est vide / N/A.
    """
    v = _clean(valeur)
    if _is_na(v):
        return ""
    try:
        n = _to_int(v)
    except ValueError:
        return v
    return f"{ordinal_feminin(n)} fois" if n > 0 else ""

def _join_liste(items: list, sep: str = ", ", last_sep: str = " et ") -> str:
    """Joint une liste de textes avec une virgule, et 'et' avant le dernier."""
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return sep.join(items[:-1]) + last_sep + items[-1]

def _prep_join(preposition: str, wikicode: str) -> str:
    """Colle une préposition à son wikicode, sans espace après une apostrophe
    ("de l'" + "[[Oise]]" -> "de l'[[Oise]]", pas "de l' [[Oise]]")."""
    preposition = preposition.strip()
    if preposition.endswith("'") or preposition.endswith("’"):
        return f"{preposition}{wikicode}"
    return f"{preposition} {wikicode}"

def _decap(s: str) -> str:
    """Met en minuscule la première lettre d'une chaîne (garde le reste tel quel)."""
    return s[0].lower() + s[1:] if s else s

def _avec_article(nom: str) -> str:
    """
    Ajoute l'article défini à un nom de lieu qui n'en a pas ("Bois de la
    Cambre" -> "le Bois de la Cambre"), pour une construction directe type
    "avant de rejoindre ...". Les noms propres (villes) restent inchangés.
    """
    nom = nom.strip()
    if nom.lower().startswith(("l'", "l’", "la ", "le ", "les ")):
        return nom
    genre = _genre_lieu(nom)
    if genre is None:
        return nom
    if genre == "pl":
        return f"les {nom}"
    if _elision(nom):
        return f"l'{nom}"
    return f"le {nom}" if genre == "m" else f"la {nom}"

def build_territoires_phrase(territoires: list) -> str:
    """
    Construit la liste des territoires traversés, dans l'ordre
    chronologique, en respectant :
    - le regroupement des territoires consécutifs de même type
      ("les départements de la Sarthe, de l'Orne, de l'Eure et de la
      Seine-Inférieure") ;
    - les territoires étrangers, dont le pays est déjà intégré dans
      {{wikicode.territoire}} (ex: "(Belgique)") ;
    - les territoires mentionnés directement sans mot-groupe (type "/",
      ex : un pays entier comme le Luxembourg) ;
    - les cas de retour sur un territoire déjà traversé plus tôt dans
      l'étape (marqué par "puis de nouveau").

    NB : c'est une implémentation heuristique — les commentaires du docx ne
    couvrent pas ce cas, la logique ci-dessous reprend les exemples donnés
    en conversation. À tester/ajuster sur des cas réels un peu tordus.
    """
    if not territoires:
        return ""

    # 1) Regroupement des lignes consécutives de même type
    segments = []
    current_type = None
    current_items = []
    for t in territoires:
        if t["type"] == current_type:
            current_items.append(t)
        else:
            if current_items:
                segments.append((current_type, current_items))
            current_type = t["type"]
            current_items = [t]
    if current_items:
        segments.append((current_type, current_items))

    # 2) Une "pièce" de texte par territoire. Le mot-groupe ("du département",
    #    "des provinces"...) est collé à la première pièce de chaque segment.
    #    On repère aussi les "retours" sur un territoire déjà traversé.
    seen = set()
    pieces = []          # liste de (texte, est_debut_de_retour)
    for seg_type, items in segments:
        is_revisit = any((it["nom"], it["type"]) in seen for it in items)
        for it in items:
            seen.add((it["nom"], it["type"]))

        for k, it in enumerate(items):
            if seg_type == "/":
                # Territoire mentionné directement (ex: un pays entier), sans
                # mot-groupe type "département".
                texte = _prep_join(it["preposition"], it["wikicode"])
            else:
                texte = _prep_join(it["preposition"], it["wikicode"])
                if k == 0:
                    if len(items) == 1:
                        prefix = TYPE_SINGULAR_PREFIX.get(seg_type, f"du {seg_type}")
                    else:
                        prefix = TYPE_PLURAL_PREFIX.get(seg_type, f"des {seg_type}s")
                    texte = f"{prefix} {texte}"
            pieces.append((texte, is_revisit and k == 0))

    # 3) Assemblage : des virgules partout, et un seul "et" avant le tout
    #    dernier territoire évoqué (sauf s'il s'agit d'un retour : ", puis de
    #    nouveau ...").
    result = pieces[0][0]
    n = len(pieces)
    for i in range(1, n):
        texte, debut_retour = pieces[i]
        if debut_retour:
            connector = ", puis de nouveau "
        elif i == n - 1:
            connector = " et "
        else:
            connector = ", "
        result += connector + texte

    return result

def build_lieux_phrase(lieux_wikicodes: list) -> str:
    """Construit la liste des principaux lieux de passage ('A, B et C')."""
    return _join_liste(lieux_wikicodes)

# --------------------------------------------------------------------------
# PARAGRAPHE "IL S'AGIT ..." (contexte de l'étape et leaders au départ)
# --------------------------------------------------------------------------
def get_edition_row(df_editions: pd.DataFrame, annee: str) -> pd.Series:
    """Retourne la ligne de l'onglet #6 correspondant à l'année de l'édition."""
    col_annee = next((c for c in COL_EDITION_ANNEE_CANDIDATES if c in df_editions.columns), None)
    if col_annee is None:
        raise ValueError(
            "Colonne d'année introuvable dans l'onglet des éditions. "
            f"Colonnes disponibles : {list(df_editions.columns)}"
        )

    def _norm(v):
        try:
            return _to_int(v)
        except ValueError:
            return None

    matches = df_editions[df_editions[col_annee].apply(_norm) == _norm(annee)]
    if matches.empty:
        raise ValueError(f"Aucune édition trouvée pour l'année {annee!r} dans l'onglet des éditions")
    return matches.iloc[0]

def _edition_positions(df_etapes: pd.DataFrame, annee: str) -> list:
    """Liste des positions d'étape (0 = prologue, 1, 2...) de l'édition."""
    subset = df_etapes[df_etapes["Edition"].astype(str).str.strip() == annee]
    positions = []
    for v in subset["{{position.etape}}"]:
        try:
            positions.append(_to_int(v))
        except ValueError:
            pass
    return positions

# Gentilés (forme nominale, masculin singulier) des pays de provenance des
# coureurs. La BDD contient le NOM DU PAYS ("Italie", "Pays-Bas"...) ; on en
# tire "l'Italien", "le Néerlandais". Les clés sont comparées sans accents ni
# majuscules. Un gentilé déjà écrit tel quel dans la BDD ("Belge") est aussi
# accepté. À compléter si un pays manque (le script l'indiquera).
_GENTILES_BRUT = [
    (("France",), "Français"), (("Belgique",), "Belge"), (("Italie",), "Italien"),
    (("Suisse",), "Suisse"), (("Pays-Bas", "Hollande"), "Néerlandais"),
    (("Luxembourg",), "Luxembourgeois"), (("Espagne",), "Espagnol"),
    (("Allemagne",), "Allemand"), (("Allemagne de l'Ouest", "RFA"), "Ouest-Allemand"),
    (("Allemagne de l'Est", "RDA"), "Est-Allemand"), (("Autriche",), "Autrichien"),
    (("Danemark",), "Danois"), (("Norvège",), "Norvégien"), (("Suède",), "Suédois"),
    (("Finlande",), "Finlandais"), (("Islande",), "Islandais"),
    (("Royaume-Uni", "Grande-Bretagne", "Angleterre"), "Britannique"),
    (("Irlande",), "Irlandais"), (("Portugal",), "Portugais"), (("Pologne",), "Polonais"),
    (("Tchécoslovaquie",), "Tchécoslovaque"), (("République tchèque", "Tchéquie"), "Tchèque"),
    (("Slovaquie",), "Slovaque"), (("Slovénie",), "Slovène"), (("Croatie",), "Croate"),
    (("Serbie",), "Serbe"), (("Yougoslavie",), "Yougoslave"), (("Hongrie",), "Hongrois"),
    (("Roumanie",), "Roumain"), (("Bulgarie",), "Bulgare"), (("Russie",), "Russe"),
    (("URSS", "Union soviétique"), "Soviétique"), (("Ukraine",), "Ukrainien"),
    (("Biélorussie",), "Biélorusse"), (("Lituanie",), "Lituanien"), (("Lettonie",), "Letton"),
    (("Estonie",), "Estonien"), (("Kazakhstan",), "Kazakh"), (("Ouzbékistan",), "Ouzbek"),
    (("Moldavie",), "Moldave"), (("Grèce",), "Grec"), (("Turquie",), "Turc"),
    (("Monaco",), "Monégasque"), (("Andorre",), "Andorran"),
    (("Australie",), "Australien"), (("Nouvelle-Zélande",), "Néo-Zélandais"),
    (("États-Unis", "Etats-Unis", "USA"), "Américain"), (("Canada",), "Canadien"),
    (("Colombie",), "Colombien"), (("Venezuela",), "Vénézuélien"), (("Mexique",), "Mexicain"),
    (("Argentine",), "Argentin"), (("Brésil",), "Brésilien"), (("Chili",), "Chilien"),
    (("Équateur",), "Équatorien"), (("Pérou",), "Péruvien"), (("Costa Rica",), "Costaricien"),
    (("Cuba",), "Cubain"), (("Afrique du Sud",), "Sud-Africain"), (("Érythrée",), "Érythréen"),
    (("Éthiopie",), "Éthiopien"), (("Rwanda",), "Rwandais"), (("Maroc",), "Marocain"),
    (("Algérie",), "Algérien"), (("Tunisie",), "Tunisien"), (("Japon",), "Japonais"),
    (("Chine",), "Chinois"), (("Corée du Sud",), "Sud-Coréen"), (("Iran",), "Iranien"),
    (("Israël",), "Israélien"),
]

def _cle_nat(valeur: str) -> str:
    return _norm_txt(valeur).replace("-", " ").replace("’", "'")

_GENTILE_PAR_CLE = {}

for _noms, _gentile in _GENTILES_BRUT:
    for _nom in _noms:
        _GENTILE_PAR_CLE[_cle_nat(_nom)] = _gentile
    _GENTILE_PAR_CLE[_cle_nat(_gentile)] = _gentile   # déjà un gentilé

_NAT_INCONNUES_SIGNALEES = set()

def _gentile(nat: str):
    """'Italie' -> 'Italien' ; 'Belge' -> 'Belge' ; None si le pays est inconnu."""
    return _GENTILE_PAR_CLE.get(_cle_nat(nat))

def _nationalite_avec_article(nat: str) -> str:
    """
    'Italie' -> "l'Italien" ; 'Belgique' -> 'le Belge' ; 'Hongrie' -> 'le Hongrois'.
    Pays inconnu : "le coureur" (avec un avertissement), pour ne jamais écrire
    "le France René Vietto".
    """
    nat = nat.strip()
    if not nat:
        return ""
    gentile = _gentile(nat)
    if gentile is None:
        if nat not in _NAT_INCONNUES_SIGNALEES:
            _NAT_INCONNUES_SIGNALEES.add(nat)
            _warn(f"Nationalité inconnue : {nat!r} (à ajouter à _GENTILES_BRUT). "
                  "Formulation 'le coureur ...' utilisée.")
        return "le coureur"
    premiere = gentile[0].lower()
    voyelles = "aeiouyàâäéèêëîïôöûùüœæ"
    if premiere in voyelles or (premiere == "h" and gentile.lower() not in NATIONALITES_H_ASPIRE):
        return f"l'{gentile}"
    return f"le {gentile}"

def _edition_rows(df_etapes: pd.DataFrame, annee: str) -> list:
    """Lignes (pd.Series) de toutes les étapes de l'édition, dans l'ordre des id."""
    subset = df_etapes[df_etapes["Edition"].astype(str).str.strip() == annee]

    def cle(r):
        try:
            return int(_clean(r["{{id.etape}}"]))
        except ValueError:
            return 0

    return sorted((r for _, r in subset.iterrows()), key=cle)

def _flag_tour(row: pd.Series) -> str:
    """'depart', 'arrivee' ou '' d'après la colonne {{depart.arrivee.tour}}."""
    col = next((c for c in COL_DEPART_ARRIVEE_TOUR_CANDIDATES if c in row.index), None)
    v = _norm_txt(row[col]) if col else ""
    if v.startswith("depart"):
        return "depart"
    if v.startswith("arriv"):
        return "arrivee"
    return ""

def _position_dans_tour(rows_edition: list, row: pd.Series, position_num: int,
                         positions: list):
    """
    Retourne (est_premiere_etape, est_derniere_etape) de l'édition.
    S'appuie sur {{depart.arrivee.tour}} ; si l'édition n'a aucune étape
    marquée "Départ" (resp. "Arrivée"), se rabat sur la position des étapes.
    """
    flags = [_flag_tour(r) for r in rows_edition]
    if "arrivee" in flags:
        derniere = _flag_tour(row) == "arrivee"
    else:
        derniere = bool(positions) and position_num == max(positions)
    if "depart" in flags:
        premiere = _flag_tour(row) == "depart"
    else:
        premiere = position_num == 0 or (position_num == 1 and 0 not in positions)
    return premiere, derniere

def _leader_apres_etape(rows: list, i: int, c: dict):
    """
    Leader du classement `c` à l'ARRIVÉE de l'étape rows[i] : colonne
    d'arrivée ou, à défaut, colonne de départ de l'étape suivante.
    None si inconnu ou si le classement n'est pas encore actif (ND).
    """
    val = _get(rows[i], c["arrivee"])
    if _is_na(val) and i + 1 < len(rows):
        val = _get(rows[i + 1], c["leader"])
    return None if _is_na(val) else val

def _etape_de_prise_de_tete(rows: list, idx: int, c: dict, leader: str):
    """
    Remonte les étapes précédentes tant que le même leader était en tête à
    l'arrivée ; retourne la ligne de l'étape à l'arrivée de laquelle il a pris
    la tête (None si on ne peut pas le déterminer).
    """
    cible = _norm_txt(leader)
    debut = None
    for i in range(idx - 1, -1, -1):
        apres = _leader_apres_etape(rows, i, c)
        if apres is not None and _norm_txt(apres) == cible:
            debut = i
        else:
            break
    return rows[debut] if debut is not None else None

def _libelle_depuis(stage_row: pd.Series) -> str:
    """'depuis la neuvième étape' / 'depuis le prologue' / 'depuis la section a de la ...'."""
    litterale = _clean(stage_row["{{position.etape.litterale}}"])
    try:
        position = _to_int(stage_row["{{position.etape}}"])
    except ValueError:
        position = None
    if position == 0 or litterale.lower() == "prologue":
        return "depuis le prologue"
    if not litterale:
        return ""
    section = _clean(stage_row["{{section.etape}}"])
    if _is_checked(stage_row["{{demie-etape}}"]) and section and not _is_na(section):
        return f"depuis la section {section} de la {litterale} étape"
    return f"depuis la {litterale} étape"

def build_leaders_depart_phrase(row: pd.Series, rows_edition: list = None) -> str:
    """
    Construit la phrase "Au départ de l'étape, le Belge X (Belgique) mène le
    classement général, le Français Y (France) celui de la montagne, ..., et
    Z celui de la meilleure équipe."

    - un classement dont le leader vaut N/A, ND (classement pas encore actif)
      ou est vide n'est pas mentionné ;
    - chaque mention précise depuis quelle étape le leader occupe la tête
      (calculé à partir des étapes précédentes de l'édition) ;
    - "et" est placé avant la dernière mention.
    Si le leader du classement général est inconnu, la phrase est omise.
    """
    missing = set()
    mentions = []

    # Position de l'étape courante dans l'édition (pour le "depuis la Xe étape")
    idx = None
    if rows_edition:
        id_courant = _clean(row["{{id.etape}}"])
        for k, r in enumerate(rows_edition):
            if _clean(r["{{id.etape}}"]) == id_courant:
                idx = k
                break

    for c in CLASSEMENTS_DEPART:
        leader = _get(row, c["leader"], missing)
        if _is_na(leader):
            if c["cle"] == "general":
                _warn("Leader du classement général au départ introuvable : "
                      "phrase 'Au départ de l'étape...' omise.")
                return ""
            if c["cle"] == "equipe" and not _is_nd(leader):
                # Ce classement existe sur toutes les éditions : une cellule vide
                # (et pas "ND") est probablement un oubli dans la base.
                _warn("Leader du classement par équipes au départ vide "
                      f"({c['leader']}) : mention omise.")
            continue

        nat = _get(row, c["nat"], missing) if c["nat"] else ""
        equipe = _get(row, c["equipe"], missing) if c["equipe"] else ""

        mention = leader
        if c["cle"] == "equipe":
            mention = f"l'équipe {leader}"
        if nat and not _is_na(nat):
            mention = f"{_nationalite_avec_article(nat)} {leader}"
        if equipe and not _is_na(equipe):
            mention += f" ({equipe})"
        depuis = ""
        if idx is not None:
            etape_tete = _etape_de_prise_de_tete(rows_edition, idx, c, leader)
            if etape_tete is not None:
                # Prise de tête à l'arrivée de l'étape juste avant : "depuis
                # l'étape précédente" plutôt que "depuis la douzième étape".
                if idx > 0 and _clean(etape_tete["{{id.etape}}"]) == _clean(rows_edition[idx - 1]["{{id.etape}}"]):
                    depuis = "depuis l'étape précédente"
                else:
                    depuis = _libelle_depuis(etape_tete)
        mentions.append(f"{mention} {c['libelle']}" + (f" {depuis}" if depuis else ""))

    if missing:
        _warn("Colonnes absentes de l'onglet des étapes (mentions correspondantes "
              f"omises) : {sorted(missing)}")

    if not mentions:
        return ""
    if len(mentions) == 1:
        corps = mentions[0]
    else:
        # cf. commentaire c47 : "et" avant la dernière mention
        corps = ", ".join(mentions[:-1]) + ", et " + mentions[-1]
    return f"Au départ de l'étape, {corps}."

# Libellés utilisés dans la phrase sur l'évolution des classements
# ("... prend la tête du classement de la montagne ...").
LIBELLE_TETE = {
    "general": "du classement général",
    "montagne": "du classement de la montagne",
    "points": "du classement par points",
    "jeune": "du classement du meilleur jeune",
    "combine": "du classement du combiné",
    "equipe": "du classement par équipes",
}

# Libellés utilisés sur la DERNIÈRE étape de l'édition ("X remporte le Tour de France").
LIBELLE_VICTOIRE = {
    "general": "le Tour de France",
    "montagne": "le classement de la montagne",
    "points": "le classement par points",
    "jeune": "le classement du meilleur jeune",
    "combine": "le classement du combiné",
    "equipe": "le classement par équipes",
}

def _joindre_mentions(mentions: list) -> str:
    """Joint des mentions : virgules, puis ", et" avant la dernière (cf. c47)."""
    if len(mentions) == 1:
        return mentions[0]
    return ", ".join(mentions[:-1]) + ", et " + mentions[-1]

def _col_arrivee(col):
    """'{{nationalite.leader.montagne.depart}}' -> '{{nationalite.leader.montagne.arrivee}}'."""
    return col.replace(".depart}}", ".arrivee}}") if col else None

def _triplet(row: pd.Series, c: dict, moment: str):
    """(leader, nationalité, équipe) d'un classement, au départ ou à l'arrivée d'une étape."""
    if moment == "arrivee":
        col_leader, col_nat, col_eq = c["arrivee"], _col_arrivee(c["nat"]), _col_arrivee(c["equipe"])
    else:
        col_leader, col_nat, col_eq = c["leader"], c["nat"], c["equipe"]
    return (_get(row, col_leader),
            _get(row, col_nat) if col_nat else "",
            _get(row, col_eq) if col_eq else "")

def _contracter(prep: str, groupe: str) -> str:
    """Contracte la préposition ("de" ou "a") avec un groupe nominal : "le Belge" -> "du Belge" / "au Belge"."""
    if groupe.startswith("le "):
        return ("du " if prep == "de" else "au ") + groupe[3:]
    return ("de " if prep == "de" else "à ") + groupe

def _format_leader(c: dict, leader: str, nat: str, equipe: str, prep: str = None) -> str:
    """
    Mention complète d'un leader : "le Suisse Ferdi Kübler (Suisse / Luxembourg)".
    prep="de" -> "du Suisse Ferdi Kübler (...)", "de l'Italien ...", "de l'équipe Ouest"
    prep="a"  -> "au Suisse Ferdi Kübler (...)", "à l'Italien ...", "à l'équipe Ouest"
    """
    if c["cle"] == "equipe":
        base = f"l'équipe {leader}"
        return {"de": f"de {base}", "a": f"à {base}"}.get(prep, base)

    if nat and not _is_na(nat):
        article = _nationalite_avec_article(nat)           # "le Suisse" / "l'Italien"
        texte = f"{_contracter(prep, article) if prep else article} {leader}"
    elif prep == "de":
        premiere = leader.strip()[:1].lower()
        elide = bool(premiere) and premiere in "aeiouyàâäéèêëîïôöûùüœæh"
        texte = f"d'{leader}" if elide else f"de {leader}"
    elif prep == "a":
        texte = f"à {leader}"
    else:
        texte = leader

    if equipe and not _is_na(equipe):
        texte += f" ({equipe})"
    return texte

# Formules pour varier le texte (toutes exactes quel que soit le classement) :
# {S} = nouveau leader, {L} = "du classement ...", {DE} = "de/du ... ancien leader",
# {A} = "à/au ... ancien leader". Elles sont utilisées dans l'ordre, une par une,
# pour éviter de répéter deux fois la même d'affilée ; la première reste la
# formule de référence ("prend la tête ... aux dépens de ...").
FORMULES_NOUVEAU_LEADER = [
    "{S} prend la tête {L} aux dépens {DE}",
    "{S} succède {A} en tête {L}",
    "{S} s'empare de la tête {L} au détriment {DE}",
    "{S} devient le nouveau leader {L} à la place {DE}",
]

FORMULES_NOUVEAU_LEADER_SANS_PRECEDENT = [
    "{S} prend la tête {L}",
    "{S} s'empare de la tête {L}",
    "{S} s'installe en tête {L}",
]

FORMULES_LEADER_CONSERVE = [
    "{S} conserve la tête {L}",
    "{S} reste en tête {L}",
    "{S} demeure leader {L}",
]

def build_evolution_classements_phrase(row: pd.Series, rows_edition: list) -> str:
    """
    Fait le point sur l'évolution des classements à l'arrivée de l'étape, en
    comparant le leader à l'arrivée à celui du départ :
      - même leader        : "X conserve la tête du classement général" (formules variées)
      - leader différent   : "Y prend la tête du classement ... aux dépens de X" (formules variées)
      - pas de leader avant (classement pas encore actif / 1re étape) :
                             "Y prend la tête du classement ..."
    Chaque leader est cité avec sa nationalité (gentilé), son nom complet et son
    équipe entre parenthèses. Un classement sans leader à l'arrivée (vide, N/A,
    ND) n'est pas mentionné.

    Sur la DERNIÈRE étape de l'édition (colonne {{depart.arriveetour}} = "Arrivée"),
    la phrase annonce les vainqueurs finaux : "X remporte le Tour de France,
    Y le classement de la montagne, Z le classement par points, ...".
    """
    missing = set()
    idx = None
    if rows_edition:
        id_courant = _clean(row["{{id.etape}}"])
        for k, r in enumerate(rows_edition):
            if _clean(r["{{id.etape}}"]) == id_courant:
                idx = k
                break

    # Dernière étape de l'édition ? (colonne Départ/Arrivée, à défaut position max)
    positions = []
    for r in rows_edition or []:
        try:
            positions.append(_to_int(r["{{position.etape}}"]))
        except ValueError:
            pass
    try:
        position_num = _to_int(row["{{position.etape}}"])
    except ValueError:
        position_num = -1
    _, est_derniere = _position_dans_tour(rows_edition or [], row, position_num, positions)

    compteurs = {"nouveau": 0, "sans": 0, "garde": 0}

    def formule(cle: str, liste: list) -> str:
        f = liste[compteurs[cle] % len(liste)]
        compteurs[cle] += 1
        return f

    clauses = []
    for c in CLASSEMENTS_DEPART:
        # Leader à l'arrivée : colonnes d'arrivée, à défaut départ de l'étape suivante
        if _resolve_col(row, c["arrivee"]) is None:
            missing.add(c["arrivee"])
        arr = _triplet(row, c, "arrivee")
        if _is_na(arr[0]) and idx is not None and idx + 1 < len(rows_edition):
            arr = _triplet(rows_edition[idx + 1], c, "depart")
        if _is_na(arr[0]):
            continue

        # Leader au départ : colonnes de départ, à défaut arrivée de l'étape précédente
        dep = _triplet(row, c, "depart")
        if _is_na(dep[0]) and idx is not None and idx > 0:
            dep = _triplet(rows_edition[idx - 1], c, "arrivee")

        meme_leader = (not _is_na(dep[0])) and _norm_txt(dep[0]) == _norm_txt(arr[0])
        if meme_leader:
            # nationalité / équipe : à défaut d'arrivée, on reprend celles du départ
            nat_arr = arr[1] if not _is_na(arr[1]) else dep[1]
            eq_arr = arr[2] if not _is_na(arr[2]) else dep[2]
            arr = (arr[0], nat_arr, eq_arr)

        sujet = _format_leader(c, *arr)
        libelle = LIBELLE_TETE[c["cle"]]

        if est_derniere:
            # Dernière étape : on annonce les vainqueurs finaux. Le verbe n'est
            # écrit qu'une fois, les mentions suivantes sont elliptiques.
            victoire = LIBELLE_VICTOIRE[c["cle"]]
            clauses.append(f"{sujet} remporte {victoire}" if not clauses else f"{sujet} {victoire}")
            continue

        if meme_leader:
            modele = formule("garde", FORMULES_LEADER_CONSERVE)
            clauses.append(modele.format(S=sujet, L=libelle))
        elif _is_na(dep[0]):
            modele = formule("sans", FORMULES_NOUVEAU_LEADER_SANS_PRECEDENT)
            clauses.append(modele.format(S=sujet, L=libelle))
            if not _is_nd(dep[0]) and idx not in (None, 0):
                _warn(f"Leader au départ vide pour {c['cle']} (étape {_clean(row['{{id.etape}}'])}) : "
                      "formulé sans mention de l'ancien leader.")
        else:
            modele = formule("nouveau", FORMULES_NOUVEAU_LEADER)
            clauses.append(modele.format(
                S=sujet, L=libelle,
                DE=_format_leader(c, *dep, prep="de"),
                A=_format_leader(c, *dep, prep="a")))

    if missing:
        _warn("Colonnes absentes de l'onglet des étapes (évolution des classements) : "
              f"{sorted(missing)}")
    if not clauses:
        return ""
    intro = "À l'issue de cette dernière étape" if est_derniere else "À l'issue de l'étape"
    return f"{intro}, {_joindre_mentions(clauses)}."

def build_paragraphe_contexte(row: pd.Series, df_etapes: pd.DataFrame,
                               df_editions) -> str:
    """
    Construit le paragraphe "Il s'agit de la troisième étape des vingt-trois
    prévues de cette {{39e}} édition du [[Tour de France]], dont ...", suivi
    (sauf exceptions) de la phrase "Au départ de l'étape, ...".
    """
    annee = _clean(row["Edition"])
    position_num = _to_int(row["{{position.etape}}"])
    litterale = _clean(row["{{position.etape.litterale}}"])
    demie_etape = _is_checked(row["{{demie-etape}}"])
    section = _clean(row["{{section.etape}}"])

    positions = _edition_positions(df_etapes, annee)
    rows_edition = _edition_rows(df_etapes, annee)
    est_prologue = position_num == 0 or litterale.lower() == "prologue"
    # Première / dernière étape de l'édition d'après {{depart.arrivee.tour}}
    est_premiere_tour, est_derniere_tour = _position_dans_tour(
        rows_edition, row, position_num, positions)
    est_derniere = (not est_prologue) and est_derniere_tour

    # ---- Données de l'édition (onglet #6) ------------------------------
    nb_etapes = position_edition = contexte = ""
    nb_etapes_num = ""
    if df_editions is not None:
        try:
            edition = get_edition_row(df_editions, annee)
            missing = set()
            nb_etapes = _get(edition, COL_EDITION_NB_ETAPES, missing)
            nb_etapes_num = _get(edition, COL_EDITION_NB_ETAPES_NUM)
            position_edition = _get(edition, COL_EDITION_POSITION, missing)
            contexte = _get(edition, COL_EDITION_CONTEXTE, missing)
            if missing:
                _warn(f"Colonnes absentes de l'onglet des éditions : {sorted(missing)}")

            # Nombre d'étapes prévues : colonne littérale ; à défaut, colonne
            # numérique convertie en lettres ; à défaut, nombre de positions
            # d'étape distinctes de l'édition (onglet #1, prologue compris).
            if _is_na(nb_etapes):
                try:
                    if not _is_na(nb_etapes_num):
                        nb_etapes = nombre_en_lettres_feminin(_to_int(nb_etapes_num))
                    elif positions:
                        nb_etapes = nombre_en_lettres_feminin(len(set(positions)))
                    if nb_etapes:
                        _warn(f"{COL_EDITION_NB_ETAPES} est vide pour l'édition {annee} : "
                              f"valeur de secours utilisée ({nb_etapes}). "
                              "Renseignez la colonne dans l'onglet #6 pour la fiabiliser.")
                except ValueError:
                    pass
        except ValueError as e:
            _warn(str(e))
    else:
        _warn("Onglet des éditions non chargé : nombre d'étapes, numéro d'édition "
              "et contexte de départ omis.")

    # ---- "Il s'agit de la [section a de la] troisième étape" ------------
    if est_prologue:
        # cf. c20 ("du" si prologue) / c22 (litterale) / c23 (pas de "étape")
        debut = "Il s'agit du prologue"
    else:
        # cf. c22 : "dernière" si c'est la dernière étape de l'édition
        mot_position = "dernière" if est_derniere else litterale
        debut = "Il s'agit de la "
        if demie_etape and section and not _is_na(section):
            # cf. c21
            debut += f"section {section} de la "
        debut += f"{mot_position} étape"

    if nb_etapes and not _is_na(nb_etapes):
        debut += f" des {nb_etapes} prévues"  # cf. c24

    if position_edition and not _is_na(position_edition):
        ordinal = build_ordinal_template(_to_int(position_edition))
        debut += f" de cette {{{{{ordinal}}}}} édition"  # cf. c25
    else:
        debut += " de cette édition"

    phrase = f"{debut} du [[Tour de France]]"

    # ---- Contexte de départ de l'édition (cf. c26) ----------------------
    contexte = contexte.strip()
    if contexte and not _is_na(contexte):
        if not contexte.startswith(","):
            contexte = ", " + contexte
        phrase += contexte
        if not phrase.endswith((".", "!", "?")):
            phrase += "."
    else:
        phrase += "."

    # ---- "Au départ de l'étape..." (cf. c27) ----------------------------
    # Omis pour le prologue, et pour l'étape 1 s'il n'y a pas de prologue
    # dans cette édition.
    sans_leaders = est_premiere_tour
    if not sans_leaders:
        leaders = build_leaders_depart_phrase(row, rows_edition)
        if leaders:
            phrase += " " + leaders

    return phrase

# --------------------------------------------------------------------------
# LIENS VERS LES ARTICLES DES COUREURS (1re mention uniquement)
# --------------------------------------------------------------------------
def _plier(texte: str) -> str:
    """
    Texte sans accents, en minuscules, apostrophes et espaces normalisés,
    en gardant EXACTEMENT la même longueur que l'original (pour retrouver les
    positions) : "Kübler" -> "kubler".
    """
    sortie = []
    for ch in texte:
        if ch in "’‘`´":
            sortie.append("'")
        elif ch.isspace():
            sortie.append(" ")
        else:
            d = unicodedata.normalize("NFD", ch)
            sortie.append((d[0] if d else ch).lower()[:1])
    return "".join(sortie)

def _find_col(df: pd.DataFrame, candidats: list):
    return next((c for c in candidats if c in df.columns), None)

def build_index_coureurs(df_engages, annee: str) -> list:
    """
    Liste des coureurs engagés l'année `annee` (onglet "DATA/Engagés par
    année"), triée du nom le plus long au plus court :
    [{"nom": "Ferdi Kübler", "article": "Ferdi Kübler", "cle": "ferdi kubler"}, ...]
    """
    if df_engages is None:
        return []
    col_annee = _find_col(df_engages, COL_ENGAGES_ANNEE_CANDIDATES)
    if col_annee is None or COL_ENGAGES_COUREUR not in df_engages.columns:
        _warn("Onglet des engagés : colonne d'année ou "
              f"{COL_ENGAGES_COUREUR} introuvable (liens vers les coureurs omis). "
              f"Colonnes disponibles : {list(df_engages.columns)}")
        return []
    col_article = _find_col(df_engages, COL_ENGAGES_ARTICLE_CANDIDATES)
    if col_article is None:
        _warn("Onglet des engagés : colonne de l'article Wikipédia introuvable "
              f"(liens omis). Colonnes disponibles : {list(df_engages.columns)}")
        return []

    def _annee(v):
        try:
            return _to_int(v)
        except ValueError:
            return None

    cible = _annee(annee)
    index = []
    for _, r in df_engages.iterrows():
        if _annee(r[col_annee]) != cible:
            continue
        nom = _clean(r[COL_ENGAGES_COUREUR])
        article = _clean(r[col_article])
        if not nom:
            continue
        if _is_na(article):
            article = ""          # pas d'article : le coureur ne sera pas lié
        index.append({"nom": nom, "article": article, "cle": _plier(nom)})

    if not index:
        _warn(f"Aucun coureur trouvé pour l'édition {annee} dans l'onglet des engagés.")
    index.sort(key=lambda r: len(r["cle"]), reverse=True)
    return index

def lier_coureurs(texte: str, index: list, deja_lies: set) -> str:
    """
    Lie à son article Wikipédia chaque coureur de `index` à sa PREMIÈRE
    mention (pas aux suivantes). `deja_lies` est partagé entre les paragraphes
    successifs d'un même article : il mémorise les coureurs déjà liés.

      article différent du nom : [[Bernard Gauthier (cyclisme)|Bernard Gauthier]]
      article identique        : [[Bernard Gauthier]]
      pas d'article            : nom laissé tel quel

    La recherche ignore accents et majuscules ("Kubler" retrouve "Kübler"), le
    texte affiché reste celui du paragraphe. Les liens [[...]] et modèles
    {{...}} déjà présents sont respectés (et comptent comme première mention).
    """
    if not texte or not index:
        return texte

    plie = _plier(texte)
    protegees = [(m.start(), m.end())
                 for m in re.finditer(r"\[\[.*?\]\]|\{\{.*?\}\}", texte, flags=re.S)]

    # Coureurs déjà liés à la main dans le texte : comptés comme déjà évoqués
    for a, b in protegees:
        morceau = plie[a:b]
        for r in index:
            if r["cle"] not in deja_lies and r["cle"] in morceau:
                deja_lies.add(r["cle"])

    # Première occurrence (hors zones protégées) de chaque coureur pas encore lié
    candidats = []
    for r in index:
        if r["cle"] in deja_lies or not r["article"]:
            continue
        motif = re.compile(r"(?<!\w)" + re.escape(r["cle"]) + r"(?!\w)")
        for m in motif.finditer(plie):
            if any(a < m.end() and m.start() < b for a, b in protegees):
                continue
            candidats.append((m.start(), m.end(), r))
            break

    # Écarte les chevauchements (on garde le nom le plus long)
    candidats.sort(key=lambda t: (t[0], -(t[1] - t[0])))
    retenus, fin = [], -1
    for deb, fin_c, r in candidats:
        if deb >= fin:
            retenus.append((deb, fin_c, r))
            fin = fin_c

    # Remplacement de la fin vers le début (les positions restent valides)
    for deb, fin_c, r in sorted(retenus, key=lambda t: t[0], reverse=True):
        affiche = texte[deb:fin_c]
        lien = f"[[{affiche}]]" if r["article"] == affiche else f"[[{r['article']}|{affiche}]]"
        texte = texte[:deb] + lien + texte[fin_c:]
        deja_lies.add(r["cle"])
    return texte

def _verifier_leaders_dans_index(row: pd.Series, index: list) -> None:
    """Avertit si un leader cité n'est pas dans la liste des engagés (nom différent ?)."""
    cles = {r["cle"] for r in index}
    absents = set()
    for c in CLASSEMENTS_DEPART:
        if c["cle"] == "equipe":
            continue
        for col in (c["leader"], c["arrivee"]):
            nom = _get(row, col)
            if not _is_na(nom) and _plier(nom) not in cles:
                absents.add(nom)
    if absents:
        _warn("Leaders absents de l'onglet des engagés (nom écrit différemment ?), "
              f"donc non liés : {sorted(absents)}")

def generate_article_wikicode(df_etapes: pd.DataFrame, df_territoires: pd.DataFrame,
                               df_lieux: pd.DataFrame, df_editions, id_etape: str,
                               df_engages=None, gpx_override=None) -> str:
    row = get_stage_row(df_etapes, id_etape)

    position_num = int(_clean(row["{{position.etape}}"]))
    annee = _clean(row["Edition"])  # {{annee.edition.tour}}
    id_wikidata = _clean(row["{{id.wikidata.etape}}"])
    date_etape = _clean(row["{{date.etape}}"])

    section_etape = _clean(row["{{section.etape}}"])
    demie_etape = _is_checked(row["{{demie-etape}}"])

    lieu_depart = _clean(row["{{lieu.depart}}"])
    pays_depart = _clean(row["{{pays.lieu.depart}}"])
    ville_diff_depart = _clean(row["{{ville.étape.different.lieu.depart}}"]) == "Oui"
    wikicode_lieu_depart = _clean(row["{{wikicode.lieu.départ}}"])
    wikicode_ville_etape_depart = _clean(row["{{wikicode.ville.etape.depart}}"])
    occurence_depart = occurrence_en_lettres(row["{{occurence.accueil.ville.etape.depart}}"])

    lieu_arrivee = _clean(row["{{lieu.arrivee}}"])
    pays_arrivee = _clean(row["{{pays.lieu.arrivee}}"])
    ville_diff_arrivee = _clean(row["{{ville.étape.different.lieu.arrivée}}"]) == "Oui"
    wikicode_lieu_arrivee = _clean(row["{{wikicode.lieu.arrivée}}"])
    wikicode_ville_etape_arrivee = _clean(row["{{wikicode.ville.etape.arrivée}}"])
    occurence_arrivee = occurrence_en_lettres(row["{{occurence.accueil.ville.etape.arrivee}}"])

    distance_etape = _clean(row["{{distance.etape}}"])
    type_etape = _clean(row["{{type.etape}}"])
    description_profil = _clean(row["{{description.synthetique.profil.parcours}}"])

    # ---- Analyse du parcours (GPX). Règle : une valeur renseignée dans la base l'emporte
    # sur l'analyse du GPX (type d'étape, profil, relief, route, arrivée).
    parcours = preparer_parcours(row, df_etapes, df_lieux, id_etape, gpx_override)
    if _is_na(type_etape) and parcours["typologie"]:
        type_etape = parcours["typologie"]
    if parcours.get("description_synthetique"):
        description_profil = parcours["description_synthetique"]

    # ---- Bandeau de titre --------------------------------------------
    ordinal_titre = build_ordinal_template(position_num)
    if position_num == 0:
        titre = f"{{{{Titre mis en forme|Prologue du Tour de France {annee}}}}}"
    else:
        titre = (
            f"{{{{Titre mis en forme|{{{{{ordinal_titre}|étape}}}} "
            f"du Tour de France {annee}}}}}"
        )

    article_general = f"{{{{Article général|Tour de France {annee}}}}}"
    infobox = f"{{{{Cycling race/stageinfobox|{id_wikidata}}}}}"

    # ---- Premier paragraphe : sujet + lieux ---------------------------
    if position_num == 0:
        # cf. commentaire c4 : "Le prologue" remplace "La Ne étape"
        sujet = "Le '''prologue"
    else:
        sujet = f"La '''{{{{{ordinal_titre}|étape}}}}"

    if demie_etape and section_etape:
        # cf. commentaire c6 : ne pas oublier les parenthèses
        sujet += f" ({section_etape})"

    sujet += f" du [[Tour de France {annee}]]'''"

    date_wikicode = build_date_wikicode(date_etape)

    depart_affiche = wikicode_ville_etape_depart if ville_diff_depart else wikicode_lieu_depart
    depart_precision = f" (départ réel donné {_a_lieu(wikicode_lieu_depart)})" if ville_diff_depart else ""
    depart_pays = f" ({pays_depart})" if pays_depart and pays_depart != "France" else ""

    arrivee_affichee = wikicode_ville_etape_arrivee if ville_diff_arrivee else wikicode_lieu_arrivee
    arrivee_precision = f" (arrivée réelle jugée {_a_lieu(wikicode_lieu_arrivee)})" if ville_diff_arrivee else ""
    arrivee_pays = f" ({pays_arrivee})" if pays_arrivee and pays_arrivee != "France" else ""

    # cf. commentaire c9 : départ = arrivée -> "au départ et à l'arrivée de"
    # La précision "départ réel/arrivée réelle" se place après la mention de
    # l'occurrence d'accueil (et non juste après le nom du lieu).
    if not occurence_depart or not occurence_arrivee:
        _warn(f"Nombre d'accueils du Tour manquant pour l'étape {id_etape} "
              "(colonnes occurence.accueil.ville.etape.*) : mention omise.")
    clause_depart = f", qui accueille le Tour pour la {occurence_depart}" if occurence_depart else ""
    clause_arrivee = f", qui reçoit l'épreuve pour la {occurence_arrivee}" if occurence_arrivee else ""

    if lieu_depart == lieu_arrivee:
        phrase_lieu = (
            f" au départ et à l'arrivée de {depart_affiche}{depart_pays}"
            f"{clause_depart}{depart_precision}"
        )
    else:
        phrase_lieu = (
            f" entre {depart_affiche}{depart_pays}"
            f"{clause_depart}{depart_precision}"
            f", et {arrivee_affichee}{arrivee_pays}"
            f"{clause_arrivee}{arrivee_precision}"
        )

    paragraphe_1 = f"{sujet} se déroule le {date_wikicode}{phrase_lieu}."

    # ---- Second paragraphe : distance, profil, territoires, lieux -----
    territoires = get_territoires_for_stage(df_territoires, id_etape)
    territoires_phrase = build_territoires_phrase(territoires)

    lieux = get_lieux_for_stage(df_lieux, id_etape)
    lieux_phrase = build_lieux_phrase(lieux)

    # nom en clair (déjà lié au paragraphe 1), avec son article si besoin :
    # "avant de rejoindre le Bois de la Cambre"
    ville_arrivee_nom = _avec_article(lieu_arrivee)

    # {{type.etape}} contient déjà le mot "étape" (ex: "Étape de plaine") et
    # {{description.synthetique.profil.parcours}} contient déjà "un parcours" :
    # on ne les répète donc pas dans le texte fixe, et on met la 1re lettre de
    # {{type.etape}} en minuscule pour l'insérer après "cette".
    description_profil_propre = description_profil.rstrip(" .")
    if not description_profil_propre:
        _warn(f"{{{{description.synthetique.profil.parcours}}}} est vide pour l'étape {id_etape} : "
              "la fin de la phrase ('sur un parcours...') est omise.")
    suite_profil = f" sur {description_profil_propre}" if description_profil_propre else ""
    phrase_distance_profil = (
        f"Longue de {{{{Nombre|{distance_etape}|km}}}}, cette {_decap(type_etape)} "
        f"emprunte les routes {territoires_phrase}{suite_profil}."
    )

    # Cas d'un contre-la-montre court, sans autre ville traversée que le
    # départ et l'arrivée : on ne génère pas la phrase des lieux de passage.
    if lieux_phrase:
        paragraphe_2 = (
            f"{phrase_distance_profil} "
            f"L'itinéraire passe notamment par {lieux_phrase} avant de rejoindre {ville_arrivee_nom}."
        )
    else:
        paragraphe_2 = phrase_distance_profil

    # ---- Troisième paragraphe : "Il s'agit de..." ---------------------
    paragraphe_3 = build_paragraphe_contexte(row, df_etapes, df_editions)

    # ---- Quatrième paragraphe : résumé court de la course -------------
    missing_resume = set()
    resume = _get(row, COL_RESUME_COURSE, missing_resume)
    if missing_resume:
        _warn(f"Colonne {COL_RESUME_COURSE} absente de l'onglet des étapes : résumé omis.")
        resume = ""
    elif _is_na(resume):
        _warn(f"{COL_RESUME_COURSE} est vide pour l'étape {id_etape} : résumé omis.")
        resume = ""

    # ---- Cinquième paragraphe : évolution des classements -------------
    rows_edition = _edition_rows(df_etapes, annee)
    paragraphe_classements = build_evolution_classements_phrase(row, rows_edition)

    # ---- Liens vers les articles des coureurs : 1re mention seulement ---
    # (dans l'ordre de lecture : "Au départ...", résumé, évolution des classements)
    index_coureurs = build_index_coureurs(df_engages, annee)
    if index_coureurs:
        _verifier_leaders_dans_index(row, index_coureurs)
        deja_lies = set()
        paragraphe_3 = lier_coureurs(paragraphe_3, index_coureurs, deja_lies)
        resume = lier_coureurs(resume, index_coureurs, deja_lies)
        paragraphe_classements = lier_coureurs(paragraphe_classements, index_coureurs, deja_lies)

    paragraphes = [titre, article_general, infobox, paragraphe_1, paragraphe_2,
                   paragraphe_3, resume, paragraphe_classements,
                   section_parcours(parcours)]
    return "\n\n".join(p for p in paragraphes if p)

# --------------------------------------------------------------------------
# POINT D'ENTRÉE
# --------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        data = load_data()
    except RuntimeError as e:
        print(f"Erreur : {e}")
        sys.exit(1)

    print(f"(Copies locales valables {CACHE_DUREE_MIN} min. Commandes : un id d'étape, "
          "'maj' pour recharger la base, 'q' pour quitter.)")
    while True:
        saisie = input("\nId de l'étape (ex: 0602) : ").strip()
        if not saisie:
            continue
        if saisie.lower() in ("q", "quit", "exit"):
            break
        if saisie.lower() in ("maj", "m", "r"):
            try:
                data = load_data(forcer=True)
            except RuntimeError as e:
                print(f"Erreur : {e}")
            continue

        df_etapes, df_territoires, df_lieux, df_editions, df_engages = data
        try:
            # GPX : si la base n'en indique pas, on propose de saisir un chemin
            gpx_override = None
            chemin, raison = chercher_gpx(get_stage_row(df_etapes, saisie))
            if chemin is None:
                rep = input(f"Pas de GPX dans la base ({raison}).\n"
                            "Chemin du fichier GPX (Entrée = sans analyse du parcours) : ").strip().strip('"')
                gpx_override = rep or None
            wikicode = generate_article_wikicode(df_etapes, df_territoires, df_lieux,
                                                 df_editions, saisie, df_engages, gpx_override)
            print("\n" + wikicode + "\n")
            if DIAGNOSTIC:
                print("--- Valeurs utilisées pour le 2e paragraphe de l'introduction ---")
                print(f"GPX analysé : {DIAGNOSTIC.get('gpx') or 'aucun'}")
                type_diagnostic, source_type = type_pour_base(DIAGNOSTIC)
                print(f"{{{{type.etape}}}} : {type_diagnostic or '(vide)'}  [{source_type}]")
                for cle in ("caracteristique.profil", "caracteristique.relief", "caracteristique.route",
                            "caracteristique.arrivee"):
                    print(f"{{{{{cle}}}}} : {DIAGNOSTIC['fragments'].get(cle) or '(vide)'}  [{DIAGNOSTIC['sources'].get(cle)}]")
                print(f"=> {DIAGNOSTIC.get('description_synthetique')}")
                if DIAGNOSTIC.get("motifs"):
                    print("Motifs du classement GPX :")
                    for m in DIAGNOSTIC["motifs"]:
                        print(f"  · {m}")
        except ValueError as e:
            print(f"Erreur : {e}")
