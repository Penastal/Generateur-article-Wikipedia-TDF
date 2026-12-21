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

import bisect
import json
import math
import re
import statistics
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd

# --------------------------------------------------------------------------
# CONFIGURATION
# --------------------------------------------------------------------------

# Id du classeur Google Sheets (dans l'URL, entre /d/ et /edit)
SPREADSHEET_ID = "1YR085RW3biFmAlEqVgx2l8kAD7scg13DoDk2wo8iPLM"

# Gid des différents onglets utilisés (visibles dans l'URL après "gid=").
SHEET_GID_ETAPES = "575442074"        # #1-Liste-etapes
SHEET_GID_TERRITOIRES = "1959028"     # #2-Territoires-traverses-etapes
SHEET_GID_LIEUX = "1787886630"        # #3-Liste-lieux-traverses-etapes

# L'onglet "#6 - Liste des éditions" est chargé via son NOM (pas son gid).
SHEET_NAME_EDITIONS = "#6 - Liste des éditions"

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

# Onglet "DATA/Engagés par année" : liste des coureurs de chaque édition, avec
# le nom de leur article Wikipédia (sert à lier un coureur à sa 1re mention).
SHEET_NAME_ENGAGES = "DATA/Engagés par année"
COL_ENGAGES_ANNEE_CANDIDATES = ["Edition", "{{annee.edition.tour}}", "{{annee.edition}}",
                                "{{edition}}", "Année", "Annee", "{{annee}}"]
COL_ENGAGES_COUREUR = "{{coureur}}"
COL_ENGAGES_ARTICLE_CANDIDATES = ["{{article.wikipédia}}", "{{article.wikipedia}}"]


# Cache local des onglets Google Sheets : évite de tout re-télécharger à chaque
# lancement. Tapez "maj" dans le script pour forcer le rechargement.
DOSSIER_CACHE = Path(__file__).resolve().parent / "cache_bdd"
CACHE_DUREE_MIN = 30


def _csv_url(gid: str) -> str:
    return (
        f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}"
        f"/export?format=csv&gid={gid}"
    )


def _csv_url_by_name(sheet_name: str) -> str:
    return (
        f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}"
        f"/gviz/tq?tqx=out:csv&headers=1&sheet={quote(sheet_name, safe="")}"
    )


def _warn(message: str) -> None:
    """Affiche un avertissement (n'interrompt pas la génération)."""
    print(f"⚠️  {message}", file=sys.stderr)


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


# --------------------------------------------------------------------------
# CHARGEMENT DES DONNÉES
# --------------------------------------------------------------------------

def normalize_id(id_etape: str) -> str:
    """Uniformise un id d'étape saisi ("602" ou "0602") sur 4 chiffres."""
    id_etape = str(id_etape).strip()
    if id_etape.isdigit():
        id_etape = id_etape.zfill(4)
    return id_etape


def _telecharger(url: str, timeout: int = 90) -> bytes:
    requete = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(requete, timeout=timeout) as reponse:
        return reponse.read()


def _lire_onglet(cle: str, url: str, forcer: bool = False):
    """
    Lit un onglet en DataFrame : depuis la copie locale si elle date de moins
    de CACHE_DUREE_MIN minutes, sinon en le téléchargeant (et en mettant la
    copie à jour). Si le téléchargement échoue mais qu'une ancienne copie
    existe, elle est utilisée avec un avertissement.
    Retourne (DataFrame, origine, durée en secondes).
    """
    DOSSIER_CACHE.mkdir(exist_ok=True)
    fichier = DOSSIER_CACHE / f"{cle}.csv"
    debut = time.time()

    recent = fichier.exists() and (time.time() - fichier.stat().st_mtime) < CACHE_DUREE_MIN * 60
    if recent and not forcer:
        origine = "cache"
    else:
        try:
            fichier.write_bytes(_telecharger(url))
            origine = "téléchargé"
        except Exception as e:
            if not fichier.exists():
                raise
            _warn(f"Téléchargement de l'onglet '{cle}' impossible ({e}) : "
                  "ancienne copie locale utilisée.")
            origine = "cache ancien"
    return pd.read_csv(fichier, dtype=str), origine, time.time() - debut


def load_data(forcer: bool = False):
    """
    Charge les onglets nécessaires en DataFrames pandas (téléchargés en
    parallèle, avec cache local : voir CACHE_DUREE_MIN). forcer=True ignore le
    cache et re-télécharge tout.

    IMPORTANT : pour que le téléchargement fonctionne sans authentification,
    le classeur doit être partagé en "Tous les utilisateurs disposant du
    lien peuvent afficher". Si ce n'est pas le cas, utilisez plutôt gspread
    avec un compte de service, ou exportez chaque feuille en CSV manuellement
    et chargez-la avec pd.read_csv("mon_fichier.csv").

    Retourne un tuple (df_etapes, df_territoires, df_lieux, df_editions, df_engages).
    df_editions vaut None si l'onglet "#6 - Liste des éditions" n'a pas pu
    être chargé (le paragraphe "Il s'agit..." est alors omis) ; df_engages vaut
    None si l'onglet "DATA/Engagés par année" n'a pas pu être chargé (les
    coureurs ne sont alors pas liés à leur article).
    """
    debut = time.time()
    onglets = {
        "etapes": _csv_url(SHEET_GID_ETAPES),
        "territoires": _csv_url(SHEET_GID_TERRITOIRES),
        "lieux": _csv_url(SHEET_GID_LIEUX),
        "editions": _csv_url_by_name(SHEET_NAME_EDITIONS),
        "engages": _csv_url_by_name(SHEET_NAME_ENGAGES),
    }
    with ThreadPoolExecutor(max_workers=len(onglets)) as pool:
        futurs = {cle: pool.submit(_lire_onglet, cle, url, forcer) for cle, url in onglets.items()}
    resultats = {}
    for cle, futur in futurs.items():
        try:
            resultats[cle] = futur.result()
        except Exception as e:  # réseau, nom d'onglet, partage...
            resultats[cle] = e

    # Onglets indispensables
    for cle in ("etapes", "territoires", "lieux"):
        if isinstance(resultats[cle], Exception):
            raise RuntimeError(f"Impossible de charger l'onglet '{cle}' : {resultats[cle]}")

    # Onglets facultatifs
    optionnels = {"editions": ("#6 - Liste des éditions", "Le paragraphe 'Il s'agit...' sera omis."),
                  "engages": (SHEET_NAME_ENGAGES, "Les coureurs ne seront pas liés à leur article.")}
    for cle, (nom, consequence) in optionnels.items():
        if isinstance(resultats[cle], Exception):
            _warn(f"Impossible de charger l'onglet {nom!r} ({resultats[cle]}). {consequence}")

    def df(cle):
        r = resultats[cle]
        return None if isinstance(r, Exception) else r[0]

    df_etapes, df_territoires, df_lieux = df("etapes"), df("territoires"), df("lieux")
    df_etapes["{{id.etape}}"] = df_etapes["{{id.etape}}"].astype(str).str.strip()
    df_territoires["{{id.etape}}"] = df_territoires["{{id.etape}}"].astype(str).str.strip()
    # NB : sur l'onglet des lieux, la colonne s'appelle "{{id.étape}}" (avec accent),
    # contrairement aux deux autres onglets qui utilisent "{{id.etape}}".
    df_lieux["{{id.étape}}"] = df_lieux["{{id.étape}}"].astype(str).str.strip()

    detail = ", ".join(f"{cle} : {r[1]} ({r[2]:.1f} s)" for cle, r in resultats.items()
                       if not isinstance(r, Exception))
    print(f"Base chargée en {time.time() - debut:.1f} s — {detail}")

    return df_etapes, df_territoires, df_lieux, df("editions"), df("engages")


def get_stage_row(df: pd.DataFrame, id_etape: str) -> pd.Series:
    """Retourne la ligne de l'onglet étapes correspondant à l'id.etape demandé."""
    id_etape = normalize_id(id_etape)
    matches = df[df["{{id.etape}}"] == id_etape]
    if matches.empty:
        raise ValueError(f"Aucune étape trouvée pour id.etape = {id_etape!r}")
    return matches.iloc[0]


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
        territoires.append({
            "nom": _clean(r["{{nom.territoire}}"]),
            "type": _clean(r["{{type.territoire}}"]),
            "preposition": _clean(r["{{preposition.territoire}}"]),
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


# --------------------------------------------------------------------------
# OUTILS DE FORMATAGE
# --------------------------------------------------------------------------

def _clean(value) -> str:
    """Nettoie une valeur de cellule (NaN, espaces insécables, etc.)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    # Supprime aussi les espaces de largeur nulle présents dans certaines cellules.
    return str(value).replace("\u200b", "").strip()


def _is_nd(value) -> bool:
    """Vrai si la valeur vaut 'ND' : le classement n'est pas encore actif à ce stade."""
    return _clean(value).upper() in ("ND", "N/D")


def _is_na(value) -> bool:
    """Vrai si la valeur est vide, 'N/A' (non applicable) ou 'ND' (non disponible
    / classement pas encore actif)."""
    return _clean(value).upper() in ("", "N/A", "NA", "ND", "N/D")


def _norm_txt(value) -> str:
    """Texte normalisé pour comparer (sans accents, minuscules, espaces simplifiés)."""
    t = unicodedata.normalize("NFD", _clean(value))
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", t).strip().lower()


def _variantes_colonne(col: str) -> list:
    """
    Variantes possibles d'un intitulé de colonne, pour rester compatible avec
    les anciens noms de la BDD :
      - "{{nationalite.leader.classement.points.depart}}" <-> "{{nationalite.leader.points.depart}}"
        (idem pour "equipe") ;
      - ".depart" <-> ".départ" (accent).
    """
    bases = [col]
    m = re.match(r"^\{\{(nationalite|equipe)\.leader\.classement\.(.+)\}\}$", col)
    if m:
        bases.append("{{%s.leader.%s}}" % m.groups())
    m = re.match(r"^\{\{(nationalite|equipe)\.leader\.(?!classement\.)(.+)\}\}$", col)
    if m:
        bases.append("{{%s.leader.classement.%s}}" % m.groups())

    variantes = []
    for b in bases:
        for v in (b, b.replace(".départ}}", ".depart}}"), b.replace(".depart}}", ".départ}}")):
            if v not in variantes:
                variantes.append(v)
    return variantes


def _resolve_col(row, col: str):
    """Retourne le nom de colonne réellement présent (parmi ses variantes), ou None."""
    for v in _variantes_colonne(col):
        if v in row.index:
            return v
    return None


def _get(row, col: str, missing: set = None) -> str:
    """Lit une colonne d'une ligne ; renvoie '' si la colonne n'existe pas
    (et la note dans `missing` pour pouvoir avertir l'utilisateur)."""
    reel = _resolve_col(row, col)
    if reel is None:
        if missing is not None:
            missing.add(col)
        return ""
    return _clean(row[reel])


def _to_int(value) -> int:
    """Convertit '39', '39.0' ou '1,947' en entier (ValueError si impossible)."""
    v = re.sub(r"\.0+$", "", _clean(value))
    v = re.sub(r"[^\d]", "", v)
    return int(v)


def _is_checked(value) -> bool:
    """
    Interprète une valeur de case à cocher Google Sheets, quel que soit son
    format d'export (TRUE/FALSE, Oui/Non, ✅, etc.).
    """
    v = _clean(value).upper()
    return v in ("TRUE", "VRAI", "OUI", "1", "X", "✅")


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


_UNITES = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit",
           "neuf", "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize"]
_DIZAINES = {20: "vingt", 30: "trente", 40: "quarante", 50: "cinquante", 60: "soixante"}


def _nombre_en_lettres(n: int) -> str:
    """Écrit un entier de 0 à 99 en toutes lettres (masculin)."""
    if n < 17:
        return _UNITES[n]
    if n < 20:
        return "dix-" + _UNITES[n - 10]
    if n < 70:
        dizaine, unite = (n // 10) * 10, n % 10
        if unite == 0:
            return _DIZAINES[dizaine]
        if unite == 1:
            return f"{_DIZAINES[dizaine]} et un"
        return f"{_DIZAINES[dizaine]}-{_UNITES[unite]}"
    if n < 80:
        reste = n - 60
        return "soixante et onze" if reste == 11 else "soixante-" + _nombre_en_lettres(reste)
    if n == 80:
        return "quatre-vingts"
    if n < 100:
        return "quatre-vingt-" + _nombre_en_lettres(n - 80)
    return str(n)


def nombre_en_lettres_feminin(n: int) -> str:
    """Comme _nombre_en_lettres, accordé au féminin ("vingt et une étapes")."""
    texte = _nombre_en_lettres(n)
    if texte == "un" or texte.endswith(" un") or texte.endswith("-un"):
        texte += "e"
    return texte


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


def _contract_de(article: str) -> str:
    """Contracte 'de' + article ('le'->'du', 'la'->'de la', 'l\\''->'de l\\'', 'les'->'des')."""
    a = article.strip().lower()
    if a == "le":
        return "du"
    if a == "la":
        return "de la"
    if a in ("l'", "l’"):
        return "de l'"
    if a == "les":
        return "des"
    return f"de {article}"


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


# --------------------------------------------------------------------------
# ACCORD DE "À" (et de l'article) AVEC LE NOM DU LIEU
# --------------------------------------------------------------------------

_LIEN_WIKI = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]")

# Noms communs de lieux (premier mot du texte affiché) servant à deviner le
# genre quand le nom ne commence pas par un article ("Bois de la Cambre").
# À compléter au fil des cas rencontrés. Le premier mot est comparé en
# minuscules, tel quel : "Château-Thierry" (avec trait d'union) n'est donc
# pas confondu avec "Château".
LIEUX_MASCULINS = {
    "bois", "parc", "stade", "vélodrome", "velodrome", "circuit", "champ",
    "hippodrome", "palais", "château", "jardin", "pont", "col", "port", "mont",
    "lac", "casino", "musée", "théâtre", "centre", "quartier", "boulevard",
    "cimetière", "cirque", "domaine", "aérodrome", "autodrome", "aéroport",
    "camp", "fort", "pavillon", "monument", "square", "village", "hôtel",
    "golf", "marché", "canal", "quai", "bassin", "carrefour", "lycée",
    "collège", "sommet", "plateau", "massif", "barrage", "viaduc", "tunnel",
    "terrain", "complexe", "site", "boulodrome", "parvis", "faubourg",
}
LIEUX_FEMININS = {
    "place", "rue", "avenue", "esplanade", "plaine", "promenade", "gare",
    "cité", "citadelle", "piste", "route", "forêt", "prairie", "plage",
    "digue", "abbaye", "église", "cathédrale", "basilique", "usine",
    "université", "île", "base", "zone", "cour", "colline", "côte", "vallée",
    "station", "mairie", "préfecture", "caserne", "chapelle", "arène",
    "corniche", "pelouse", "passerelle", "halle",
}
LIEUX_PLURIELS = {"champs-élysées", "arènes", "halles", "jardins", "quais", "champs"}
# Mots à "h" aspiré (pas d'élision : "la Halle", "le Hall").
LIEUX_H_ASPIRE = {"halle", "halles", "hall", "hangar"}


def _texte_affiche(wikicode: str) -> str:
    """Texte réellement affiché d'un wikilien : [[A|B]] -> B ; [[A]] -> A."""
    m = _LIEN_WIKI.search(wikicode)
    if not m:
        return wikicode.strip()
    return (m.group(2) if m.group(2) is not None else m.group(1)).strip()


def _genre_lieu(texte: str):
    """
    Devine l'article d'un nom de lieu SANS article, d'après son premier mot.
    Retourne "m", "f", "pl" ou None (nom propre : ville, village... -> pas d'article).
    """
    mot = texte.strip().split(" ")[0].lower() if texte.strip() else ""
    if mot in LIEUX_PLURIELS:
        return "pl"
    if mot in LIEUX_MASCULINS:
        return "m"
    if mot in LIEUX_FEMININS:
        return "f"
    return None


def _elision(texte: str) -> bool:
    """Vrai si l'article s'élide devant ce nom (voyelle ou h muet)."""
    mot = texte.strip().split(" ")[0].lower()
    if not mot:
        return False
    if mot[0] in "aeiouyàâäéèêëîïôöûùüœæ":
        return True
    return mot[0] == "h" and mot not in LIEUX_H_ASPIRE


def _a_lieu(wikicode: str) -> str:
    """
    Fait précéder un lieu de la bonne préposition : "à", "au", "aux", "à la",
    "à l'", selon le texte AFFICHÉ du wikilien (la 2e partie de [[A|B]] s'il y
    en a deux) :
      [[Bois de la Cambre]]                  -> au [[Bois de la Cambre]]
      [[Marcq-en-Barœul|l'Hippodrome ...]]   -> à [[Marcq-en-Barœul|l'Hippodrome ...]]
      [[Pierrefitte-sur-Seine]]              -> à [[Pierrefitte-sur-Seine]]
      [[Le Mans]]                            -> au [[Le Mans|Mans]]
      [[Hippodrome de Longchamp]]            -> à l'[[Hippodrome de Longchamp]]
    """
    wikicode = wikicode.strip()
    m = _LIEN_WIKI.search(wikicode)
    affiche = _texte_affiche(wikicode)
    bas = affiche.lower()

    # 1) Un article est déjà dans le texte affiché
    if bas.startswith(("l'", "l’", "la ")):
        return f"à {wikicode}"
    for article, contracte in (("les ", "aux"), ("le ", "au")):
        if bas.startswith(article):
            reste = affiche[len(article):]
            if m:
                cible = m.group(1)
                wikicode = wikicode[:m.start()] + f"[[{cible}|{reste}]]" + wikicode[m.end():]
            else:
                wikicode = reste
            return f"{contracte} {wikicode}"

    # 2) Pas d'article : on devine d'après le nom commun initial
    genre = _genre_lieu(affiche)
    if genre == "pl":
        return f"aux {wikicode}"
    if genre in ("m", "f"):
        if _elision(affiche):
            return f"à l'{wikicode}"
        return f"au {wikicode}" if genre == "m" else f"à la {wikicode}"

    # 3) Nom propre (ville, commune...) : simplement "à"
    return f"à {wikicode}"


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
                texte = _prep_join(_contract_de(it["preposition"]), it["wikicode"])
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


# --------------------------------------------------------------------------
# GÉNÉRATION DU WIKICODE
# --------------------------------------------------------------------------

# ==========================================================================
# PARTIE 1 : ANALYSE DU FICHIER GPX (profil, cols, typologie de l'étape)
# (ancien qualif_etape.py : plaine / vallonnée / moyenne montagne / montagne)
# ==========================================================================
# ---------------------------------------------------------------------------
# Modèle de données
# ---------------------------------------------------------------------------

@dataclass
class Point:
    lat: float
    lon: float
    ele: float | None


@dataclass
class Col:
    """Un col (ou côte) détecté dans le profil."""
    nom: str | None
    km_debut: float
    km_sommet: float
    longueur_km: float
    denivele_m: float
    pente_moyenne: float
    pente_max: float
    alt_debut: float = 0.0     # altitude au pied de l'ascension (m)
    alt_sommet: float = 0.0    # altitude au sommet (m)

    @property
    def score(self) -> float:
        """Ampleur de l'ascension : dénivelé x racine(pente / 5)."""
        return self.denivele_m * math.sqrt(max(self.pente_moyenne, 0.0) / 5.0)

    @property
    def est_difficulte(self) -> bool:
        """Écarte les faibles rampes (moins de 3 % de pente et moins de 200 m)."""
        return not (self.pente_moyenne < 3.0 and self.denivele_m < 200)

    @property
    def est_grande_ascension(self) -> bool:
        """Grande ascension, sans référence aux catégories (qui ont varié selon les époques)."""
        return (
            self.est_difficulte
            and self.score >= SEUIL_GRANDE_ASCENSION
            and self.pente_moyenne >= GRANDE_ASCENSION_PENTE_MIN
        )

    @property
    def est_tres_grande_ascension(self) -> bool:
        """Ascension longue, haute et raide : un grand col de haute montagne."""
        return self.score >= SEUIL_TRES_GRANDE_ASCENSION or (
            self.longueur_km >= 12 and self.pente_moyenne >= 7
        )


@dataclass
class Analyse:
    distance_km: float
    denivele_pos_m: float
    denivele_neg_m: float
    altitude_min_m: float
    altitude_max_m: float
    pente_max_moyenne_500m: float
    pct_km_pente_4plus: float          # % du parcours avec pente moyenne > 4 %
    pct_km_pente_8plus: float          # % du parcours avec pente moyenne > 8 %
    cols: list[Col] = field(default_factory=list)
    nb_cols: int = 0
    col_le_plus_dur: Col | None = None
    pente_derniers_3km: float = 0.0     # pente moyenne des 3 derniers km (%)
    pente_max_derniers_3km: float = 0.0
    straightness_final: float = 1.0     # longueur réelle / distance à vol d'oiseau sur le final
    pente_dernier_km: float = 0.0       # pente moyenne du dernier km (%)
    montee_finale_m: float = 0.0        # gain depuis le point bas des 5 derniers km (0 si aucun)
    montee_finale_km: float = 0.0       # longueur de cette montée finale
    montee_finale_pente: float = 0.0    # sa pente moyenne (%)
    descente_finale_m: float = 0.0      # perte d'altitude depuis le point haut des 15 derniers km
    descente_finale_km: float = 0.0     # longueur de cette descente
    waypoints: list[dict] = field(default_factory=list)

    @property
    def grandes_ascensions(self) -> list[Col]:
        return [c for c in self.cols if c.est_grande_ascension]


# ---------------------------------------------------------------------------
# Lecture du GPX
# ---------------------------------------------------------------------------

NS = {"gpx": "http://www.topografix.com/GPX/1/1"}

# Paramètres de calcul du dénivelé
LISSAGE_POINTS = 5        # moyenne glissante sur 5 points (écrête les micro-pics)
SEUIL_CUMUL_M = 10.0      # hystérésis : ignore les bosses de moins de 10 m

FENETRE_PENTE_M = 500.0   # les pentes max se mesurent sur au moins 500 m (altitudes au mètre près, MNT bruité)
MONTEE_FINALE_MIN_M = 15.0   # gain minimal pour parler de « montée finale »
FENETRE_FINAL_KM = 5.0       # zone d'analyse du final
COL_GAIN_MIN_M = 60.0        # une difficulté : au moins 60 m de gain (le plus petit col classé 2016 : 88 m)...
COL_LONGUEUR_MIN_KM = 0.8    # ... sur au moins 800 m...
DEBUT_PENTE_MIN = 2.0        # le col commence là où la pente passe durablement au-dessus de 2 %
PLATEAU_FIN_KM = 0.5         # le col s'arrête s'il n'y a pas de nouveau sommet dans les 500 m
FUSION_ECART_KM = 1.5        # deux montées à moins de 1,5 km l'une de l'autre ne font qu'un col...
FUSION_PERTE_MAX_M = 20.0    # ... s'il n'y a pas de vraie descente entre elles (perte d'altitude maximale)
FUSION_PERTE_BREVE_MAX_M = 40.0   # creux jusqu'à 40 m toléré entre deux vraies montées proches (< 500 m)...
FUSION_PENTE_MIN = 4.5            # ... à condition que les deux aient au moins 4,5 % de pente (pas une simple rampe d'approche)
GRANDE_ASCENSION_PENTE_MIN = 4.5   # une grande ascension n'est pas un long faux-plat : pente moyenne >= 4,5 %
CONCENTRATION_MONTAGNE_M = 1500    # D+ en grandes ascensions au-delà duquel l'étape est « de montagne »
DESCENTE_FINALE_MIN_M = 200  # perte d'altitude minimale pour parler d'une « longue descente » finale
FENETRE_DESCENTE_KM = 15.0   # zone d'analyse de la descente finale

# Paramètres de classification (grille type ASO)
SEUILS_RATIO = (10.0, 16.0, 22.0)   # m de D+ / km : plaine < 10 <= vallonnée < 16 <= moy. montagne < 22 <= montagne
ALTITUDE_MONTAGNE_M = 1500          # altitude max attendue pour une étape de montagne
DISTANCE_DERNIER_COL_KM = 60.0      # dernier vrai col à plus de 60 km de l'arrivée : étape rétrogradée
ETAPE_COURTE_KM = 130.0             # étape courte et intense (ratio élevé) : montagne d'office
NIVEAUX = [
    "Étape de plaine",
    "Étape vallonnée",
    "Étape de moyenne montagne",
    "Étape de montagne",
]
# Grandes ascensions : on ne raisonne plus en catégories (le hors catégorie, par
# exemple, n'existait pas dans les années 1940-1950) mais en ampleur objective,
# score = dénivelé x racine(pente / 5). 330 correspond, par exemple, à une montée
# de 420 m à 7,7 % (Pas de Peyrol) ; 700 à un grand col de haute montagne.
SEUIL_GRANDE_ASCENSION = 330
SEUIL_TRES_GRANDE_ASCENSION = 700


def parse_gpx(path: str) -> tuple[list[Point], list[dict]]:
    tree = ET.parse(path)
    root = tree.getroot()
    points: list[Point] = []
    for trkpt in root.iter():
        tag = trkpt.tag.split("}")[-1]
        if tag in ("trkpt", "rtept"):
            lat = float(trkpt.get("lat"))
            lon = float(trkpt.get("lon"))
            ele = None
            for child in trkpt:
                if child.tag.split("}")[-1] == "ele":
                    try:
                        ele = float(child.text)
                    except (TypeError, ValueError):
                        ele = None
            points.append(Point(lat, lon, ele))

    waypoints: list[dict] = []
    for wpt in root.iter():
        if wpt.tag.split("}")[-1] == "wpt":
            nom = None
            for child in wpt:
                if child.tag.split("}")[-1] == "name":
                    nom = (child.text or "").strip()
            if nom:
                waypoints.append({
                    "nom": nom,
                    "lat": float(wpt.get("lat")),
                    "lon": float(wpt.get("lon")),
                })
    return points, waypoints


def haversine_km(a: Point, b: Point) -> float:
    r = 6371.0
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dphi = math.radians(b.lat - a.lat)
    dlmb = math.radians(b.lon - a.lon)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


# ---------------------------------------------------------------------------
# Analyse du profil
# ---------------------------------------------------------------------------

def lisser_altitudes(points: list[Point], fenetre: int = LISSAGE_POINTS) -> list[float]:
    """Moyenne glissante pour réduire le bruit barométrique/GPS."""
    eles = [p.ele if p.ele is not None else 0.0 for p in points]
    out = []
    n = len(eles)
    for i in range(n):
        a = max(0, i - fenetre // 2)
        b = min(n, i + fenetre // 2 + 1)
        out.append(statistics.mean(eles[a:b]))
    return out


def cumul_denivele(eles: list[float], seuil: float = SEUIL_CUMUL_M) -> tuple[float, float]:
    """D+ et D- cumulés avec hystérésis.

    On suit l'extremum courant ; un changement de sens n'est validé que si
    l'altitude s'écarte de cet extremum d'au moins `seuil` mètres.
    """
    dpos = dneg = 0.0
    if not eles:
        return dpos, dneg
    extremum = eles[0]
    sens = 0  # 0 = indéterminé, 1 = montée, -1 = descente
    for e in eles[1:]:
        if sens == 0:
            if e - extremum >= seuil:
                sens = 1
                dpos += e - extremum
                extremum = e
            elif extremum - e >= seuil:
                sens = -1
                dneg += extremum - e
                extremum = e
        elif sens == 1:
            if e > extremum:
                dpos += e - extremum
                extremum = e
            elif extremum - e >= seuil:
                sens = -1
                dneg += extremum - e
                extremum = e
        else:
            if e < extremum:
                dneg += extremum - e
                extremum = e
            elif e - extremum >= seuil:
                sens = 1
                dpos += e - extremum
                extremum = e
    return dpos, dneg


def pente_max_fenetre(cum: list[float], eles: list[float], i0: int, i1: int,
                      fenetre_m: float = FENETRE_PENTE_M) -> float:
    """Pente maximale (%) sur des fenêtres d'au moins `fenetre_m` mètres.

    Les altitudes étant au mètre près et les points parfois espacés de moins
    de 2 m, une pente calculée de point à point donne des valeurs absurdes
    (1 m de gain sur 0,7 m = 135 %). On mesure donc sur une distance minimale.
    """
    f_km = fenetre_m / 1000.0
    if i1 <= i0:
        return 0.0
    if cum[i1] - cum[i0] < f_km:
        d = cum[i1] - cum[i0]
        return max(0.0, (eles[i1] - eles[i0]) / (d * 10)) if d > 0 else 0.0
    pmax = 0.0
    j = i0
    for i in range(i0, i1):
        if j < i:
            j = i
        while j < i1 and cum[j] - cum[i] < f_km:
            j += 1
        d = cum[j] - cum[i]
        if d >= f_km * 0.999:
            pmax = max(pmax, (eles[j] - eles[i]) / (d * 10))
    return pmax


def affiner_debut(cum: list[float], eles: list[float], creux: int, sommet: int,
                  pente_min: float = DEBUT_PENTE_MIN, fenetre_km: float = 0.5) -> int:
    """Recule le début d'un col jusqu'à l'endroit où la montée devient réelle.

    Sans cela, une longue rampe quasi plate (0,5 %) avant le vrai pied du col
    s'ajoute à celui-ci et dilue sa pente moyenne.
    """
    i = creux
    while i < sommet:
        j = i
        while j < sommet and cum[j] - cum[i] < fenetre_km:
            j += 1
        d = cum[j] - cum[i]
        if j >= sommet:
            break
        if d > 0 and (eles[j] - eles[i]) / (d * 10) >= pente_min:
            break
        i += 1
    return i


def detecter_montees(points: list[Point], waypoints: list[dict], cum: list[float],
                     eles: list[float], gain_min: float = COL_GAIN_MIN_M,
                     longueur_min: float = COL_LONGUEUR_MIN_KM,
                     ecarter_rampes: bool = True) -> list[Col]:
    """Détecte les montées (hystérésis, replats, fusion). Les seuils par défaut
    donnent les « difficultés » de l'analyse ; des seuils plus bas permettent
    de repérer les petites côtes pour le texte détaillé du parcours."""
    cols: list[Col] = []
    n = len(points)
    creux = sommet = 0

    def cloturer(creux: int, sommet: int) -> None:
        creux = affiner_debut(cum, eles, creux, sommet)
        gain = eles[sommet] - eles[creux]
        long_km = cum[sommet] - cum[creux]
        if long_km >= longueur_min and gain >= gain_min:
            pente = gain / (max(long_km, 0.1) * 10)   # m / (km*1000) * 100
            pmax = pente_max_fenetre(cum, eles, creux, sommet)
            nom = associer_waypoint(waypoints, points[sommet])
            col = Col(nom, cum[creux], cum[sommet], long_km, gain, pente, pmax,
                      eles[creux], eles[sommet])
            if col.est_difficulte or not ecarter_rampes:   # faibles rampes (< 3 %, < 200 m)
                cols.append(col)

    for i in range(1, n):
        if eles[i] <= eles[creux]:
            creux = sommet = i                       # nouveau point bas (le plus récent)
        elif eles[i] > eles[sommet]:
            sommet = i                               # la montée continue
        elif sommet != creux and eles[sommet] - eles[i] >= SEUIL_CUMUL_M:
            cloturer(creux, sommet)                  # descente franche : fin du col
            creux = sommet = i
        elif sommet != creux and cum[i] - cum[sommet] >= PLATEAU_FIN_KM:
            cloturer(creux, sommet)                  # plateau / faux-plat descendant : fin du col
            segment = range(sommet, i + 1)
            creux = min(segment, key=lambda k: (eles[k], -k))
            sommet = max(range(creux, i + 1), key=lambda k: (eles[k], -k))
    if sommet != creux:
        cloturer(creux, sommet)
    # fusionner les cols quasi adjacents (mêmes reliefs morcelés)
    return fusionner_cols(cols)


def analyser(points: list[Point], waypoints: list[dict]) -> Analyse:
    if len(points) < 10:
        raise SystemExit("GPX trop pauvre : moins de 10 points de trace.")

    eles = lisser_altitudes(points)
    has_ele = any(p.ele is not None for p in points)

    # Distances cumulées
    cum = [0.0]
    for i in range(1, len(points)):
        cum.append(cum[-1] + haversine_km(points[i - 1], points[i]))
    distance_km = cum[-1]

    # Dénivelés cumulés avec seuil d'hystérésis : une montée (ou une descente)
    # n'est comptée que si le mouvement inverse dépasse SEUIL_CUMUL_M ; les
    # bosses de moins de 10 m sont ignorées (approche « grands reliefs »).
    dpos = dneg = 0.0
    if has_ele:
        dpos, dneg = cumul_denivele(eles, SEUIL_CUMUL_M)

    # Pentes moyennes par tranches de 500 m
    pente_moy_500m = 0.0
    pct4 = pct8 = 0.0
    if has_ele and distance_km > 0:
        pas_m = 500.0
        km_4plus = km_8plus = 0.0
        km_total = 0.0
        idx = 0
        cible = 0.0
        while idx < len(points) - 1 and cible < cum[-1] * 1000:
            cible += pas_m
            j = idx
            while j < len(points) - 1 and cum[j] * 1000 < cible:
                j += 1
            d = cum[j] - cum[idx]
            if d > 0.01:
                pente = (eles[j] - eles[idx]) / (d * 1000) * 100
                pente_moy_500m = max(pente_moy_500m, abs(pente))
                if pente > 4:
                    km_4plus += d
                if pente > 8:
                    km_8plus += d
                km_total += d
            idx = j
        if km_total > 0:
            pct4 = 100.0 * km_4plus / km_total
            pct8 = 100.0 * km_8plus / km_total

    # Détection des cols : montées avec hystérésis (SEUIL_CUMUL_M). Une montée
    # n'est interrompue que par une descente d'au moins SEUIL_CUMUL_M mètres ;
    # les replats et petites descentes intermédiaires restent dans le col.
    cols = detecter_montees(points, waypoints, cum, eles) if (has_ele and distance_km > 0) else []

    col_dur = max(cols, key=lambda c: c.denivele_m * (c.pente_moyenne / 5.0) ** 1.5) if cols else None

    # Profil du final : pente moyenne et maximale sur les 3 derniers km,
    # et "straightness" (longueur réelle / distance à vol d'oiseau) sur le
    # dernier kilomètre et demi, pour détecter une longue ligne droite.
    pente_finale = pente_max_finale = 0.0
    straightness = 1.0
    if has_ele and distance_km > 0:
        km_lim = max(distance_km - 3.0, 0.0)
        idx = min(range(len(points)), key=lambda k: abs(cum[k] - km_lim))
        d = distance_km - cum[idx]
        if d > 0.05:
            pente_finale = (eles[-1] - eles[idx]) / (d * 1000) * 100
            j = idx
            pmax = 0.0
            while j < len(points) - 1:
                k2 = j
                while k2 < len(points) - 1 and cum[k2 + 1] - cum[j] < 0.5:
                    k2 += 1
                dd = cum[k2] - cum[j]
                if dd > 0.01:
                    pmax = max(pmax, (eles[k2] - eles[j]) / (dd * 1000) * 100)
                j = k2 + 1 if k2 > j else j + 1
            pente_max_finale = pmax
        km_droite = max(distance_km - 1.5, 0.0)
        idx2 = min(range(len(points)), key=lambda k: abs(cum[k] - km_droite))
        trajet = distance_km - cum[idx2]
        if trajet > 0.2:
            vol = haversine_km(points[idx2], points[-1])
            if vol > 0.05:
                straightness = trajet / vol

    # Final : pente du dernier km, et montée finale depuis le point bas des
    # 5 derniers km (une moyenne sur 3 km mélange descente et remontée).
    pente_dernier = mf_m = mf_km = mf_pente = 0.0
    if has_ele and distance_km > 1.0:
        i_km = min(range(len(points)), key=lambda k: abs(cum[k] - (distance_km - 1.0)))
        d1 = distance_km - cum[i_km]
        if d1 > 0.1:
            pente_dernier = (eles[-1] - eles[i_km]) / (d1 * 10)
        debut_zone = [k for k in range(len(points)) if cum[k] >= distance_km - FENETRE_FINAL_KM]
        if debut_zone:
            bas = min(eles[k] for k in debut_zone)
            i_bas = max(k for k in debut_zone if eles[k] == bas)   # dernier point bas
            gain_f = eles[-1] - eles[i_bas]
            long_f = distance_km - cum[i_bas]
            if gain_f >= MONTEE_FINALE_MIN_M and long_f >= 0.3:
                mf_m, mf_km = gain_f, long_f
                mf_pente = gain_f / (long_f * 10)

    # Descente finale : du point le plus haut des 15 derniers km jusqu'à l'arrivée
    desc_m = desc_km = 0.0
    if has_ele and distance_km > 1.0:
        zone = [k for k in range(len(points)) if cum[k] >= distance_km - FENETRE_DESCENTE_KM]
        if zone:
            haut = max(eles[k] for k in zone)
            i_haut = min(k for k in zone if eles[k] == haut)
            if haut - eles[-1] >= DESCENTE_FINALE_MIN_M and distance_km - cum[i_haut] >= 4.0:
                desc_m, desc_km = haut - eles[-1], distance_km - cum[i_haut]

    return Analyse(
        distance_km=round(distance_km, 1),
        denivele_pos_m=round(dpos),
        denivele_neg_m=round(dneg),
        altitude_min_m=round(min(eles)) if has_ele else 0,
        altitude_max_m=round(max(eles)) if has_ele else 0,
        pente_max_moyenne_500m=round(pente_moy_500m, 1),
        pct_km_pente_4plus=round(pct4, 1),
        pct_km_pente_8plus=round(pct8, 1),
        cols=cols,
        nb_cols=len(cols),
        col_le_plus_dur=col_dur,
        pente_derniers_3km=round(pente_finale, 1),
        pente_max_derniers_3km=round(pente_max_finale, 1),
        straightness_final=round(straightness, 2),
        pente_dernier_km=round(pente_dernier, 1),
        montee_finale_m=round(mf_m),
        montee_finale_km=round(mf_km, 1),
        montee_finale_pente=round(mf_pente, 1),
        descente_finale_m=round(desc_m),
        descente_finale_km=round(desc_km, 1),
        waypoints=waypoints,
    )


def associer_waypoint(waypoints: list[dict], sommet: Point, rayon_m: float = 400.0) -> str | None:
    """Nomme un col si un waypoint GPX se trouve près du sommet."""
    meilleur, d_min = None, rayon_m
    for wp in waypoints:
        p = Point(wp["lat"], wp["lon"], 0)
        d = haversine_km(sommet, p) * 1000
        if d < d_min:
            meilleur, d_min = wp["nom"], d
    return meilleur


def fusionner_cols(cols: list[Col]) -> list[Col]:
    """Fusionne deux montées séparées par un simple replat ou une très brève descente.

    On fusionne si les deux montées sont séparées de moins de FUSION_ECART_KM
    ET si la perte d'altitude entre elles reste sous FUSION_PERTE_MAX_M : au-delà,
    c'est une vraie descente (ex. rampe d'approche d'une vallée, puis col) et
    il s'agit de deux ascensions distinctes.
    """
    if not cols:
        return cols
    fusionnes = [cols[0]]
    for c in cols[1:]:
        prec = fusionnes[-1]
        ecart = c.km_debut - prec.km_sommet
        perte = prec.alt_sommet - c.alt_debut
        replat = perte <= FUSION_PERTE_MAX_M and ecart <= FUSION_ECART_KM
        # petite descente un peu plus marquée, mais entre deux vraies montées
        # (ex. un lacet ou un creux au milieu d'un col) : on garde un seul col
        creux_bref = (
            perte <= FUSION_PERTE_BREVE_MAX_M
            and ecart <= 0.5
            and prec.pente_moyenne >= FUSION_PENTE_MIN
            and c.pente_moyenne >= FUSION_PENTE_MIN
        )
        if replat or creux_bref:
            long_km = c.km_sommet - prec.km_debut
            gain = c.alt_sommet - prec.alt_debut   # dénivelé réel, replat compris
            fusionnes[-1] = Col(
                prec.nom or c.nom,
                prec.km_debut,
                c.km_sommet,
                long_km,
                gain,
                gain / (max(long_km, 0.1) * 10),
                max(prec.pente_max, c.pente_max),
                prec.alt_debut,
                c.alt_sommet,
            )
        else:
            fusionnes.append(c)
    return fusionnes


# ---------------------------------------------------------------------------
# Classification par règles
# ---------------------------------------------------------------------------

def sugerir_clm(a: Analyse) -> str | None:
    """Heuristique : un CLM est plat, souvent plus court, avec peu de relief."""
    if a.distance_km < 60 and a.denivele_pos_m < 500 and a.pct_km_pente_4plus < 5:
        return ("Ce profil est plat et court : il pourrait s'agir d'un contre-la-montre. "
                "Vérifiez puis relancez avec --type clm-individuel ou clm-equipes.")
    return None


def classifier(a: Analyse, type_force: str | None) -> str:
    return classifier_detail(a, type_force)[0]


def classifier_detail(a: Analyse, type_force: str | None) -> tuple[str, list[str]]:
    """Classe l'étape et renvoie aussi la liste des motifs de la décision.

    1. Base : ratio D+/km (lissage + hystérésis) -> plaine / vallonnée /
       moyenne montagne / montagne.
    2. Nature des ascensions : sans grande ascension, le dénivelé
       reste « vallonné » ; une étape de montagne exige de grands cols et de
       l'altitude. Exception : étape courte et très intense.
    3. Placement de la dernière difficulté : un dernier vrai col très éloigné
       de l'arrivée rétrograde l'étape ; une arrivée au sommet la fait monter.
    """
    if type_force:
        label = {
            "clm-equipes": "Étape de contre-la-montre par équipes",
            "clm-individuel": "Étape de contre-la-montre individuel",
        }[type_force]
        return label, ["typologie imposée par --type"]

    ratio = a.denivele_pos_m / max(a.distance_km, 1)   # m de D+ par km
    niveau = sum(ratio >= seuil for seuil in SEUILS_RATIO)
    motifs = [f"ratio D+/km = {ratio:.1f} m/km → {NIVEAUX[niveau]}"]

    majeurs = a.grandes_ascensions
    hauts = [c for c in a.cols if c.est_tres_grande_ascension]
    courte_intense = a.distance_km <= ETAPE_COURTE_KM and ratio >= SEUILS_RATIO[2]
    if courte_intense:
        motifs.append(
            f"étape courte ({a.distance_km:.0f} km) à ratio élevé : montagne d'office"
        )

    # --- 2. longueur et altitude des ascensions --------------------------
    if not courte_intense:
        if niveau > 1 and not majeurs:
            niveau = 1
            motifs.append(
                "aucune grande ascension (dénivelé réparti sur des côtes "
                f"courtes) → {NIVEAUX[niveau]}"
            )
        elif niveau == 3 and not (hauts and a.altitude_max_m >= ALTITUDE_MONTAGNE_M):
            niveau = 2
            motifs.append(
                f"pas de très grande ascension à plus de {ALTITUDE_MONTAGNE_M} m "
                f"(altitude max {a.altitude_max_m:.0f} m) → {NIVEAUX[niveau]}"
            )

    # --- 2 bis. dénivelé concentré dans de très grands cols en altitude ---
    d_grandes = sum(c.denivele_m for c in majeurs)
    concentre = bool(hauts) and a.altitude_max_m >= ALTITUDE_MONTAGNE_M and d_grandes >= CONCENTRATION_MONTAGNE_M
    if concentre and niveau < 3:
        niveau = 3
        motifs.append(
            f"{d_grandes:.0f} m de D+ concentrés dans de très grandes ascensions "
            f"(altitude max {a.altitude_max_m:.0f} m) → {NIVEAUX[niveau]}"
        )

    # --- 3. placement de la dernière difficulté --------------------------
    if majeurs:
        dernier = max(majeurs, key=lambda c: c.km_sommet)
        reste = a.distance_km - dernier.km_sommet
        if reste <= 1.0:
            gros = dernier.est_tres_grande_ascension or a.altitude_max_m >= ALTITUDE_MONTAGNE_M
            if niveau < 3 and (niveau < 2 or gros):
                niveau += 1
                motifs.append(
                    f"arrivée au sommet d'une grande ascension → {NIVEAUX[niveau]}"
                )
        elif reste > DISTANCE_DERNIER_COL_KM and niveau >= 2 and not courte_intense and not concentre:
            niveau -= 1
            motifs.append(
                f"dernier col notable à {reste:.0f} km de l'arrivée (plus de "
                f"{DISTANCE_DERNIER_COL_KM:.0f} km) → {NIVEAUX[niveau]}"
            )

    return NIVEAUX[niveau], motifs


# ---------------------------------------------------------------------------
# Description synthétique : listes de fragments et sélection automatique
# ---------------------------------------------------------------------------
#
# Chaque liste est orthogonale : le profil décrit le relief général sans
# jamais mentionner le final, le relief décrit les difficultés sans jamais
# mentionner l'arrivée, l'arrivée décrit uniquement les derniers kilomètres.

# Le profil décrit la nature générale du terrain, SANS parler des ascensions :
# celles-ci sont décrites par le relief (évite les redites profil / relief).
LISTE_PROFIL = [
    "un parcours globalement plat",
    "un parcours vallonné",
    "un parcours de moyenne montagne",
    "un parcours de montagne",
    "un parcours de moyenne montagne à basse altitude",
]

NOMBRES = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf",
           "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize", "dix-sept",
           "dix-huit", "dix-neuf", "vingt"]


def en_lettres(n: int, feminin: bool = False) -> str:
    mot = NOMBRES[n] if n < len(NOMBRES) else str(n)
    return "une" if (feminin and n == 1) else mot


LISTE_ARRIVEE = [
    "avant un final sur une longue ligne droite",
    "avant un final sur le plat",
    "avant un final en légère montée",
    "avant un final au terme d'un long faux-plat montant",
    "avant un final au sommet",
    "avant un final en descente",
    "avant un final après une descente technique",
    "avant un final précédé d'une dernière côte",
    "avant un final au terme d'une longue descente",
]


def choisir_profil(a: Analyse, typologie: str) -> str:
    if typologie == "Étape de plaine":
        return LISTE_PROFIL[0]
    if typologie == "Étape vallonnée":
        return LISTE_PROFIL[1]
    if typologie.startswith("Étape de contre"):
        # le relief d'un chrono se décrit selon le dénivelé, pas selon la montagne
        densite = a.denivele_pos_m / max(a.distance_km, 1)
        return LISTE_PROFIL[0] if densite < SEUILS_RATIO[0] else LISTE_PROFIL[1]
    if typologie == "Étape de montagne":
        return LISTE_PROFIL[3]
    # Étape de moyenne montagne : profil alterné si beaucoup de montées
    # courtes sans col majeur, sinon moyenne montagne classique
    if a.nb_cols >= 4 and a.altitude_max_m < 1000:
        return LISTE_PROFIL[4]
    return LISTE_PROFIL[2]


def choisir_relief(a: Analyse, typologie: str, arrivee: str | None = None) -> str:
    """Ne parle que des grandes ascensions, s'il y en a (jamais de catégories).

    Sans grande ascension : « sans difficultés majeures ».
    """
    grandes = a.grandes_ascensions
    if not grandes:
        return "sans difficultés majeures"

    if len(grandes) == 1:
        relief = "avec une grande ascension"
    else:
        relief = f"avec {en_lettres(len(grandes), True)} grandes ascensions"

    # situer la dernière, sauf si le final en parle déjà
    derniere = max(grandes, key=lambda c: c.km_sommet)
    reste = a.distance_km - derniere.km_sommet
    final_parle_de_cote = arrivee is not None and ("sommet" in arrivee or "dernière côte" in arrivee)
    if 1.0 < reste <= 30 and not final_parle_de_cote:
        relief += (", dont la dernière" if len(grandes) > 1 else "") + f" à {reste:.0f} km de l'arrivée"
    return relief


def choisir_arrivee(a: Analyse) -> str:
    """D'après la montée finale, le profil des 3 derniers km et la rectitude."""
    p = a.pente_derniers_3km
    pmax = a.pente_max_derniers_3km
    droit = a.straightness_final <= 1.08
    col_au_bout = bool(a.cols) and max(c.km_sommet for c in a.cols) >= a.distance_km - 1.0

    # 1. Montée finale marquée (ex. descente puis remontée vers la ligne) :
    #    c'est elle qui décrit le final, pas la moyenne des 3 derniers km.
    pf = a.montee_finale_pente
    if a.montee_finale_m >= MONTEE_FINALE_MIN_M and pf >= 1.5:
        if pf >= 4.0:
            return LISTE_ARRIVEE[4] if col_au_bout else LISTE_ARRIVEE[2]
        if pf >= 2.5:
            return LISTE_ARRIVEE[2]       # légère montée
        return LISTE_ARRIVEE[3]           # long faux-plat montant

    # 2. Sinon : profil moyen des 3 derniers km
    if p >= 4.0:
        return LISTE_ARRIVEE[4] if col_au_bout else LISTE_ARRIVEE[2]
    if p >= 1.5:
        if p < 3.5 and a.cols and max(c.km_sommet for c in a.cols) >= a.distance_km - 5.0:
            return LISTE_ARRIVEE[7]       # dernière côte peu avant l'arrivée
        return LISTE_ARRIVEE[3]           # long faux-plat montant
    if p <= -4.0 and pmax >= 8.0:
        return LISTE_ARRIVEE[6]           # descente technique
    if p <= -1.5:
        return LISTE_ARRIVEE[5]           # final en descente
    if a.descente_finale_m >= DESCENTE_FINALE_MIN_M:
        return LISTE_ARRIVEE[8]           # longue descente qui s'aplatit avant la ligne
    if droit and abs(p) < 1.0:
        return LISTE_ARRIVEE[0]           # longue ligne droite
    return LISTE_ARRIVEE[1]               # final sur le plat


def decrire_cols(a: Analyse) -> str:
    """Phrase de synthèse sur les seules grandes ascensions."""
    grandes = a.grandes_ascensions
    if not grandes:
        return "Aucune grande ascension n'est détectée sur le parcours."
    morceaux = []
    for c in grandes:
        mesure = f"{c.longueur_km:.1f} km à {c.pente_moyenne:.1f} %"
        if c.nom:
            morceaux.append(f"{c.nom} (km {c.km_sommet:.0f} : {mesure})")
        else:
            morceaux.append(f"au km {c.km_sommet:.0f} ({mesure})")
    if len(grandes) == 1:
        return f"Une grande ascension est détectée : {morceaux[0]}."
    liste = ", ".join(morceaux[:-1]) + " et " + morceaux[-1]
    return f"{en_lettres(len(grandes), True).capitalize()} grandes ascensions sont détectées : {liste}."


def assembler_description(
    a: Analyse, typologie: str, annee: int | None, numero: int | None,
    ville_arrivee: str | None, final_urbain: bool,
) -> str:
    """Assemble : profil + relief + arrivee + description.arrivee."""
    profil = choisir_profil(a, typologie)
    arrivee = choisir_arrivee(a)
    if final_urbain:
        arrivee = "avant un final urbain"
    relief = choisir_relief(a, typologie, arrivee)

    corps = f"{profil} {relief}, {arrivee}" if relief else f"{profil}, {arrivee}"
    if ville_arrivee:
        corps += f" menant à une arrivée dans l'agglomération de {ville_arrivee}"
    corps += "."

    intro = "Cette étape"
    if annee or numero:
        morceaux = []
        if numero:
            morceaux.append(f"n°{numero}")
        if annee:
            morceaux.append(f"du Tour {annee}")
        intro = f"L'étape {' '.join(morceaux)}"

    phrases = [f"{intro} se court sur {a.distance_km:.0f} km.", corps]

    if typologie.startswith("Étape de contre"):
        phrases.append(
            f"Le profil est dévolu à l'exercice chronométré : {a.denivele_pos_m} m de "
            f"dénivelé positif, altitude entre {a.altitude_min_m} et {a.altitude_max_m} m. "
            "La gestion de l'effort et le rythme priment sur le relief."
        )
    else:
        phrases.append(
            f"Le cumul s'établit à {a.denivele_pos_m} m de montée pour {a.denivele_neg_m} m "
            f"de descente, avec une densité de relief de "
            f"{a.denivele_pos_m / max(a.distance_km, 1):.1f} m/km."
        )

    phrases.append(decrire_cols(a))
    phrases.append(sugerir_clm(a) or "")
    return "\n\n".join(p for p in phrases if p)


# ---------------------------------------------------------------------------
# Interface en ligne de commande
# ---------------------------------------------------------------------------


# ==========================================================================
# PARTIE 2 : TEXTE DU PARCOURS (découpage en parties, côtes, final)
# (ancien presentation_etape.py)
# ==========================================================================
NBSP = "\u00a0"

# --- réglages du texte détaillé ------------------------------------------------
COTE_GAIN_MIN_M = 35.0      # une « côte » du texte détaillé : au moins 35 m de gain...
COTE_LONGUEUR_MIN_KM = 0.6  # ... sur au moins 600 m...
COTE_PENTE_MIN = 4.0        # ... à au moins 4 % de pente moyenne
COTES_MAX_PAR_PARTIE = 4    # nombre maximal de côtes détaillées dans une partie
BLOC_KM = 5.0               # le découpage en parties raisonne par blocs de 5 km
PARTIE_MIN_KM = 40.0        # une partie fait au moins 40 km
ECART_RATIO_MIN = 3.0       # m/km d'écart de relief minimal pour couper en deux parties
PARTIES_MAX = 3
LIGNE_DROITE_MIN_KM = 20.0  # on ne signale que les lignes droites d'au moins 20 km
LIGNE_DROITE_FINALE_MIN_M = 1000
DISTANCE_ECART = 0.08       # écart (8 %) à la distance moyenne des éditions précédentes


# =============================================================================
# Petits outils de rédaction
# =============================================================================
def fr(x: float, dec: int = 1) -> str:
    """Nombre à la française : 5.6 -> « 5,6 », 4.0 -> « 4 »."""
    if abs(x - round(x)) < 10 ** (-dec) / 2:
        return f"{round(x):,}".replace(",", NBSP)
    return f"{x:.{dec}f}".replace(".", ",")


def pourcent(p: float) -> str:
    return f"{fr(p)}{NBSP}%"


def longueur_txt(km: float) -> str:
    """0,8 km -> « 800 mètres » ; 3,02 km -> « 3 km » ; 1,3 km -> « 1,3 km »."""
    if km < 1.0:
        return f"{round(km * 1000 / 50) * 50:.0f} mètres"
    return f"{fr(km)}{NBSP}km"


def arrondi_denivele(d: float) -> int:
    return int(round(d / 50) * 50) if d >= 300 else int(round(d / 10) * 10)


def ordinal_partie(i: int, n: int) -> str:
    if i == n - 1 and n > 1:
        return "dernière"
    return ["première", "deuxième", "troisième"][i]


def ordinal_court(i: int, n: int) -> str:
    if i == n - 1 and n > 1:
        return "Dernière"
    return ["1re", "2e", "3e"][i]


ORDINAUX = ["la première", "la deuxième", "la troisième", "la quatrième"]


def lien(ville: str, page: str | None = None, affichage: str | None = None) -> str:
    page = (page or ville).replace("_", " ")
    texte = affichage or ville
    return f"[[{texte}]]" if page == texte else f"[[{page}|{texte}]]"


def ville_avec(l: dict | None, prep: str) -> str:
    """« à Rennes », « au Mans », « de Laval », « du Mans », « d'Arnage » + lien wiki."""
    if not l:
        return ""
    ville, page = l["ville"], l.get("page") or l["ville"]
    if ville.startswith("Le "):
        return ("au " if prep == "a" else "du ") + lien(ville[3:], page)
    if ville.startswith("Les "):
        return ("aux " if prep == "a" else "des ") + lien(ville[4:], page)
    if prep == "a":
        return "à " + lien(ville, page)
    if ville[0] in "AEIOUYÂÊÎÔÛÉÈ":
        return "d'" + lien(ville, page)
    return "de " + lien(ville, page)


def liste_fr(elements: list[str]) -> str:
    if len(elements) <= 1:
        return "".join(elements)
    return ", ".join(elements[:-1]) + " et " + elements[-1]


def echantillon(elements: list, n: int) -> list:
    """n éléments régulièrement répartis (le premier et le dernier restent possibles)."""
    if len(elements) <= n:
        return list(elements)
    return [elements[round(i * (len(elements) - 1) / (n - 1))] for i in range(n)]


# =============================================================================
# Calculs sur la trace
# =============================================================================
def dplus_cumule(eles: list[float], seuil: float = SEUIL_CUMUL_M) -> list[float]:
    """D+ cumulé point par point, avec la même hystérésis que le calcul global."""
    res, tot, ext, sens = [0.0], 0.0, eles[0], 0
    for e in eles[1:]:
        if sens == 0:
            if e - ext >= seuil:
                sens, tot, ext = 1, tot + (e - ext), e
            elif ext - e >= seuil:
                sens, ext = -1, e
        elif sens == 1:
            if e > ext:
                tot, ext = tot + (e - ext), e
            elif ext - e >= seuil:
                sens, ext = -1, e
        else:
            if e < ext:
                ext = e
            elif e - ext >= seuil:
                sens, tot, ext = 1, tot + (e - ext), e
        res.append(tot)
    return res


class Trace:
    """Trace analysée : distances, altitudes lissées, D+ cumulé."""

    def __init__(self, points, waypoints):
        self.points = points
        self.waypoints = waypoints
        self.cum = [0.0]
        for i in range(1, len(points)):
            self.cum.append(self.cum[-1] + haversine_km(points[i - 1], points[i]))
        self.eles = lisser_altitudes(points)
        self.dplus = dplus_cumule(self.eles)
        self.longueur = self.cum[-1]

    def idx(self, km: float) -> int:
        i = bisect.bisect_left(self.cum, km)
        return min(max(i, 0), len(self.cum) - 1)

    def dplus_entre(self, km0: float, km1: float) -> float:
        return self.dplus[self.idx(km1)] - self.dplus[self.idx(km0)]

    def pente_nette(self, km0: float, km1: float) -> float:
        d = km1 - km0
        return (self.eles[self.idx(km1)] - self.eles[self.idx(km0)]) / (d * 10) if d > 0 else 0.0

    def xy(self, km: float) -> tuple[float, float]:
        """Position (km) approchée, interpolée à la distance km."""
        i = max(1, self.idx(km))
        a, b = self.points[i - 1], self.points[i]
        span = self.cum[i] - self.cum[i - 1]
        t = 0.0 if span <= 0 else min(max((km - self.cum[i - 1]) / span, 0.0), 1.0)
        lat = a.lat + (b.lat - a.lat) * t
        lon = a.lon + (b.lon - a.lon) * t
        return lon * 111.32 * math.cos(math.radians(lat)), lat * 110.57


def plus_longue_ligne_droite(tr: Trace, km0: float, km1: float, pas: float = 0.25,
                             tolerance: float = 1.01) -> float:
    """Longueur (km) de la plus longue portion quasi rectiligne entre km0 et km1."""
    nb = int((km1 - km0) / pas)
    if nb < 2:
        return 0.0
    pts = [tr.xy(km0 + i * pas) for i in range(nb + 1)]
    seg = [math.dist(pts[i], pts[i + 1]) for i in range(nb)]
    pref = [0.0]
    for s in seg:
        pref.append(pref[-1] + s)
    meilleur = 0.0
    for s in range(nb):
        e = s + 1
        while e <= nb:
            chemin = pref[e] - pref[s]
            corde = math.dist(pts[s], pts[e])
            if corde <= 0 or chemin / corde > tolerance:
                break
            e += 1
        meilleur = max(meilleur, pref[e - 1] - pref[s])
    return meilleur


def ligne_droite_finale_m(tr: Trace, tolerance: float = 1.003) -> float:
    """Longueur (m) de la ligne droite qui mène à l'arrivée (0 si trop courte)."""
    pts = [(p.lon * 111.32 * math.cos(math.radians(p.lat)), p.lat * 110.57) for p in tr.points]
    fin = pts[-1]
    chemin, meilleur = 0.0, 0.0
    for i in range(len(pts) - 1, 0, -1):
        chemin += math.dist(pts[i], pts[i - 1])
        corde = math.dist(pts[i - 1], fin)
        if corde > 0 and chemin / corde > tolerance and chemin > 0.1:
            break
        meilleur = chemin
        if chemin > 6.0:
            break
    return meilleur * 1000


# =============================================================================
# Découpage en parties
# =============================================================================
def decouper(tr: Trace, lieux: list[dict]) -> list[tuple[float, float]]:
    """Découpe la trace en 1 à 3 parties de relief homogène, coupées si possible
    à une ville de passage."""
    L = tr.longueur
    nb = max(1, round(L / BLOC_KM))
    bords = [L * i / nb for i in range(nb + 1)]
    ratios = [tr.dplus_entre(bords[i], bords[i + 1]) / (bords[i + 1] - bords[i]) for i in range(nb)]
    bmin = max(2, round(PARTIE_MIN_KM / BLOC_KM))

    def cout(a: int, b: int) -> float:
        seg = ratios[a:b]
        m = sum(seg) / len(seg)
        return sum((r - m) ** 2 for r in seg)

    def moyenne(a: int, b: int) -> float:
        return sum(ratios[a:b]) / (b - a)

    def meilleure_coupure(a: int, b: int):
        if b - a < 2 * bmin:
            return None
        base = cout(a, b)
        if base <= 0:
            return None
        t_opt = max(range(a + bmin, b - bmin + 1), key=lambda t: base - cout(a, t) - cout(t, b))
        gain = base - cout(a, t_opt) - cout(t_opt, b)
        if gain >= 0.2 * base and abs(moyenne(a, t_opt) - moyenne(t_opt, b)) >= ECART_RATIO_MIN:
            return t_opt, gain
        return None

    coupures: list[int] = []
    segments = [(0, nb)]
    while len(segments) < PARTIES_MAX:
        candidats = [(meilleure_coupure(a, b), (a, b)) for a, b in segments]
        candidats = [(c, s) for c, s in candidats if c]
        if not candidats:
            break
        (t, _), (a, b) = max(candidats, key=lambda cs: cs[0][1])
        segments.remove((a, b))
        segments += [(a, t), (t, b)]
        segments.sort()
        coupures.append(t)

    kms = sorted(bords[t] for t in coupures)
    # caler chaque coupure sur une ville de passage proche (à 10 km près)
    for i, k in enumerate(kms):
        proches = [l for l in lieux if abs(l["km"] - k) <= 10 and 0 < l["km"] < L]
        if proches:
            kms[i] = min(proches, key=lambda l: abs(l["km"] - k))["km"]
    bornes = [0.0] + kms + [L]
    # sécurité : parties trop courtes après calage -> on garde les coupures valides
    fin = [bornes[0]]
    for b in bornes[1:]:
        if b - fin[-1] >= PARTIE_MIN_KM * 0.75 or b == L:
            fin.append(b)
    if len(fin) >= 2 and fin[-1] - fin[-2] < PARTIE_MIN_KM * 0.75 and len(fin) > 2:
        fin.pop(-2)
    return list(zip(fin[:-1], fin[1:]))


# =============================================================================
# Fiche étape
# =============================================================================
def charger_fiche(chemin: str | None) -> dict:
    if not chemin:
        return {}
    fiche = json.loads(Path(chemin).read_text(encoding="utf-8"))
    fiche["lieux"] = sorted(fiche.get("lieux", []), key=lambda l: l["km"])
    return fiche


def lieu_proche(lieux: list[dict], km: float, rayon: float = 3.0) -> dict | None:
    if not lieux:
        return None
    l = min(lieux, key=lambda x: abs(x["km"] - km))
    return l if abs(l["km"] - km) <= rayon else None


# =============================================================================
# Rédaction
# =============================================================================
def decrire_cote(c: Col, lieux: list[dict], rang: str | None = None) -> str:
    mesure = f"de {pourcent(c.pente_moyenne)} de dénivelé moyen sur {longueur_txt(c.longueur_km)}"
    km = f"km{NBSP}{c.km_sommet:.0f}"
    if rang:
        return f"{rang} ({km}) {mesure}"
    l = lieu_proche(lieux, c.km_sommet)
    ou = f" {ville_avec(l, 'a')}" if l else ""
    return f"une côte{ou} ({km}) {mesure}"


def decrire_grande(c: Col, lieux: list[dict]) -> str:
    """« Col X (km 101 : 13,2 km à 7,6 %, 1 004 m de dénivelé) », « à Laval (km … », « au km 60 (… »."""
    mesure = (f"{longueur_txt(c.longueur_km)} à {pourcent(c.pente_moyenne)}, "
              f"{fr(round(c.denivele_m), 0)}{NBSP}m de dénivelé")
    l = lieu_proche(lieux, c.km_sommet)
    km = f"km{NBSP}{c.km_sommet:.0f}"
    if c.nom:
        return f"{c.nom} ({km} : {mesure})"
    if l:
        return f"{ville_avec(l, 'a')} ({km} : {mesure})"
    return f"au {km} ({mesure})"


def libelle_partie(ratio: float, net: float, nb_cotes: int, nb_grandes: int) -> str:
    if ratio < 6:
        base = "un tronçon plat"
    elif ratio < SEUILS_RATIO[0]:
        base = "un tronçon relativement plat"
    elif ratio < SEUILS_RATIO[1]:
        base = "un tronçon vallonné"
    elif ratio < SEUILS_RATIO[2]:
        base = "un tronçon accidenté"
    else:
        base = "un tronçon très accidenté"
    if net <= -1.5:
        base += ", en descente"
    elif net <= -0.3:
        base += ", plutôt descendant"
    elif net >= 1.5:
        base += ", en montée"
    elif net >= 0.3:
        base += ", plutôt montant"
    if nb_grandes:
        base += " avec " + ("une grande ascension" if nb_grandes == 1
                            else f"{en_lettres(nb_grandes, True)} grandes ascensions")
    elif nb_cotes >= 5:
        base += " ponctué de nombreuses côtes"
    elif nb_cotes >= 1:
        base += " avec " + ("une côte" if nb_cotes == 1 else "quelques courtes côtes")
    return base


def chapeau_parcours(fiche: dict, longueur: float) -> str:
    """Court chapeau de la section Parcours : (1) le parcours est inédit si la ville de départ
    et / ou d'arrivée n'avait jamais accueilli d'étape ; (2) une phrase sur la longueur."""
    dep, arr = fiche.get("depart"), fiche.get("arrivee")
    phrases = []

    dep_inedit = dep is not None and dep.get("departs_avant") == 0
    arr_inedit = arr is not None and arr.get("arrivees_avant") == 0
    if arr_inedit and dep_inedit:
        phrases.append(
            f"Le parcours de cette étape est inédit puisque le Tour de France ne s'est jamais rendu "
            f"{ville_avec(arr, 'a')} et qu'aucune étape n'est encore partie {ville_avec(dep, 'de')} "
            f"avant cette édition.")
    elif arr_inedit:
        phrases.append(
            f"Le parcours de cette étape est inédit puisque le Tour de France ne s'est jamais rendu "
            f"{ville_avec(arr, 'a')} avant cette édition.")
    elif dep_inedit:
        phrases.append(
            f"Le parcours de cette étape est inédit puisqu'aucune étape du Tour de France n'est encore "
            f"partie {ville_avec(dep, 'de')} avant cette édition.")

    moyenne = fiche.get("longueur_moyenne_editions_precedentes_km")
    if moyenne and longueur:
        rapport = longueur / moyenne
        if rapport < 1 - DISTANCE_ECART:
            comparaison = "plus courte que les moyennes"
        elif rapport > 1 + DISTANCE_ECART:
            comparaison = "plus longue que les moyennes"
        else:
            comparaison = "proche des moyennes"
        debut = "Enfin, la" if phrases else "La"
        phrases.append(f"{debut} distance de l'étape est {comparaison} connues des éditions "
                       f"précédentes du Tour de France.")
    return " ".join(phrases)


def adjectif_partie(ratio: float) -> str:
    if ratio < 6:
        return "globalement plane"
    if ratio < SEUILS_RATIO[0]:
        return "relativement plane"
    if ratio < SEUILS_RATIO[1]:
        return "vallonnée"
    if ratio < SEUILS_RATIO[2]:
        return "accidentée"
    return "très accidentée"


def segment_profil(ratio: float, net: float) -> str:
    """Nature d'un tronçon : plat, pente douce, descente, montée, relief..."""
    if ratio < SEUILS_RATIO[0]:
        if net <= -1.5:
            return "une descente"
        if net <= -0.3:
            return "une pente douce descendante"
        if net >= 1.5:
            return "une montée"
        if net >= 0.3:
            return "une pente douce montante"
        return "un profil plat"
    if ratio < SEUILS_RATIO[1]:
        return "un relief vallonné"
    if ratio < SEUILS_RATIO[2]:
        return "un relief accidenté"
    return "un relief très accidenté"


def chercher_evolution(tr: Trace, km0: float, km1: float, pas: float = 2.0, segment_min: float = 15.0):
    """Cherche un changement de nature au sein d'une partie (ex. pente douce puis plus de relief).
    Renvoie (km du changement depuis le début, ratio1, pente1, ratio2, pente2) ou None."""
    longueur = km1 - km0
    if longueur < 2 * segment_min:
        return None
    nb = int(longueur // pas)
    bmin = int(segment_min // pas)
    meilleur = None
    for t in range(bmin, nb - bmin + 1):
        kc = km0 + t * pas
        r1, r2 = tr.dplus_entre(km0, kc) / (kc - km0), tr.dplus_entre(kc, km1) / (km1 - kc)
        n1, n2 = tr.pente_nette(km0, kc), tr.pente_nette(kc, km1)
        score = abs(r1 - r2) / ECART_RATIO_MIN + abs(n1 - n2) / 0.8
        if meilleur is None or score > meilleur[0]:
            meilleur = (score, kc, r1, r2, n1, n2)
    if meilleur is None:
        return None
    _, kc, r1, r2, n1, n2 = meilleur
    if abs(r1 - r2) < ECART_RATIO_MIN and abs(n1 - n2) < 0.8:
        return None
    if segment_profil(r1, n1) == segment_profil(r2, n2):
        return None
    return kc - km0, r1, n1, r2, n2


def phrase_evolution(km_premier: float, r1: float, n1: float, r2: float, n2: float) -> str:
    d1 = segment_profil(r1, n1)
    if r2 >= r1 + ECART_RATIO_MIN:
        d2 = "davantage de relief"
    elif r2 <= r1 - ECART_RATIO_MIN:
        d2 = "un relief plus calme"
    else:
        d2 = segment_profil(r2, n2)
    n = max(1, round(km_premier))
    nombre = _nombre_en_lettres(n) if n < 100 else str(n)
    return f"avec {d1} sur les {nombre} premiers kilomètres, puis {d2} sur la fin du parcours"


def paragraphe_partie(i: int, n: int, km0: float, km1: float, tr: Trace, a: Analyse,
                      montees: list[Col], lieux: list[dict], fiche: dict,
                      arrivee_frag: str, adj_precedent: str | None = None) -> tuple[str, str, str]:
    """Renvoie (titre, texte, adjectif) d'une partie.
    Texte : 1) description du relief de la partie, 2) principales difficultés,
    3) lieux traversés, 4) dénivelé cumulé (+ final pour la dernière partie)."""
    dep, arr = fiche.get("depart"), fiche.get("arrivee")
    longueur = km1 - km0
    dp = tr.dplus_entre(km0, km1)
    ratio = dp / longueur if longueur else 0.0
    net = tr.pente_nette(km0, km1)

    dans = [c for c in montees if km0 <= c.km_sommet <= km1]
    grandes = [c for c in dans if c.est_grande_ascension]
    cotes = [c for c in dans if not c.est_grande_ascension and c.pente_moyenne >= COTE_PENTE_MIN]

    phrases = []
    # --- 1) description du relief de la partie
    adj = adjectif_partie(ratio)
    sujet = "L'étape" if n == 1 else f"La {ordinal_partie(i, n)} partie"
    egalement = " également" if (i > 0 and adj_precedent == adj) else ""
    phrase = f"{sujet} est{egalement} {adj}"
    evolution = chercher_evolution(tr, km0, km1)
    if evolution:
        phrase += ", " + phrase_evolution(*evolution)
    elif ratio < SEUILS_RATIO[0] and abs(net) >= 0.3:
        phrase += ", avec une pente douce " + ("descendante" if net < 0 else "montante")
    phrases.append(phrase + ".")

    # --- 2) principales difficultés
    if grandes:
        decrites = [decrire_grande(c, lieux) for c in grandes]
        if len(grandes) == 1:
            phrases.append(f"Elle comprend une grande ascension : {decrites[0]}.")
        else:
            phrases.append(f"Elle comprend {en_lettres(len(grandes), True)} grandes ascensions : "
                           f"{liste_fr(decrites)}.")
    if cotes:
        marquees = sorted(sorted(cotes, key=lambda c: -c.denivele_m)[:COTES_MAX_PAR_PARTIE],
                          key=lambda c: c.km_sommet)
        if len(cotes) == 1 and not grandes:
            phrases.append("Cette portion ne comprend pas de grandes difficultés, à l'exception d'"
                           f"{decrire_cote(cotes[0], lieux)}.")
        elif len(cotes) == 1:
            phrases.append(f"Elle compte aussi {decrire_cote(cotes[0], lieux)}.")
        else:
            rangs = [decrire_cote(c, lieux, ORDINAUX[k]) for k, c in enumerate(marquees)]
            if len(cotes) <= COTES_MAX_PAR_PARTIE:
                phrases.append(f"{en_lettres(len(cotes), True).capitalize()} côtes sont recensées : "
                               f"{liste_fr(rangs)}.")
            else:
                phrases.append(f"Elle est ponctuée de {en_lettres(len(cotes), True)} côtes, dont les plus "
                               f"marquées sont : {liste_fr(rangs)}.")
    elif not grandes:
        phrases.append("Cette portion ne comprend aucune réelle difficulté.")

    # --- 3) lieux traversés
    l0 = lieu_proche(lieux, km0, 0.5) if i > 0 else None
    l1 = lieu_proche(lieux, km1, 0.5) if i < n - 1 else None
    debut_txt = (ville_avec(dep, "de") if dep and i == 0 else ville_avec(l0, "de") if l0 else "")
    fin_txt = (ville_avec(arr, "a") if arr and i == n - 1 else ville_avec(l1, "a") if l1 else "")
    passages = [l for l in lieux if km0 + 3 < l["km"] < km1 - 3 and l not in (l0, l1)]
    choisis = sorted([l for l in passages if l.get("intro")][:5] or echantillon(passages, 5),
                     key=lambda l: l["km"])
    liste = liste_fr([f"{lien(l['ville'], l.get('page'))} (km{NBSP}{l['km']:.0f})" for l in choisis])
    sujet_lieux = "L'étape" if n == 1 else "Elle"
    if debut_txt and fin_txt:
        trajet = f"{sujet_lieux} va {debut_txt} {fin_txt}"
        phrases.append(trajet + (f", en passant notamment par {liste}." if choisis else "."))
    elif choisis:
        phrases.append(f"{sujet_lieux} traverse notamment {liste}.")

    # --- 4) dénivelé, lignes droites
    phrases.append(f"Le dénivelé cumulé total sur cette portion est d'environ {fr(arrondi_denivele(dp), 0)}{NBSP}mètres "
                   f"sur {fr(longueur, 0)}{NBSP}km.")
    droite = plus_longue_ligne_droite(tr, km0, km1)
    if droite >= LIGNE_DROITE_MIN_KM:
        phrases.append(f"On y trouve une longue ligne droite d'environ {round(droite / 5) * 5}{NBSP}km.")

    # --- final (dernière partie seulement)
    if i == n - 1:
        if arrivee_frag.startswith("avant un final "):
            fin = "Le parcours se termine par un final " + arrivee_frag[len("avant un final "):]
        elif arrivee_frag.startswith("avant "):
            fin = "Le parcours se termine par " + arrivee_frag[len("avant "):]
        else:
            fin = "Le parcours se termine par un final " + arrivee_frag
        lieu_final = (f"jugée {arr['arrivee_jugee_a']}" if arr and arr.get("arrivee_jugee_a")
                      else f"située sur {arr['lieu_precis']}" if arr and arr.get("lieu_precis") else "")
        if lieu_final:
            fin += f", avec l'arrivée {lieu_final}"
            m = ligne_droite_finale_m(tr)
            if m >= LIGNE_DROITE_FINALE_MIN_M:
                fin += f" au bout d'une ligne droite de {fr(round(m / 100) * 100)}{NBSP}mètres"
        phrases.append(fin + ".")

    titre = (f"{ordinal_court(i, n)} partie ({fr(longueur, 0)}{NBSP}km) : "
             f"{libelle_partie(ratio, net, len(cotes), len(grandes))}")
    return titre, " ".join(phrases), adj


# =============================================================================
# Assemblage
# =============================================================================
def description_synthetique(fragments: dict, base: dict) -> str | None:
    """{{description.synthetique.profil.parcours}} : profil + relief + route + arrivée
    (+ précision d'arrivée de la base)."""
    profil = fragments.get("caracteristique.profil")
    if not profil:
        return None
    texte = profil
    if fragments.get("caracteristique.relief"):
        texte += " " + fragments["caracteristique.relief"]
    if fragments.get("caracteristique.route"):
        texte += ", " + fragments["caracteristique.route"]
    if fragments.get("caracteristique.arrivee"):
        texte += ", " + fragments["caracteristique.arrivee"]
    if base.get("description_arrivee"):
        texte += " " + base["description_arrivee"]
    return texte + "."


def relief_depuis_difficultes(n: int) -> str:
    """« avec quatre difficultés répertoriées » (valeur {{difficultes.repertoriees}} de la base)."""
    if n == 1:
        return "avec une difficulté répertoriée"
    return f"avec {nombre_en_lettres_feminin(n)} difficultés répertoriées"


def type_canonique(texte: str | None) -> str | None:
    """Ramène un {{type.etape}} de la base à l'une des typologies connues du script."""
    t = unicodedata.normalize("NFD", texte or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").lower()
    if "contre" in t and "montre" in t:
        return ("Étape de contre-la-montre par équipes" if "equipe" in t
                else "Étape de contre-la-montre individuel")
    if "moyenne montagne" in t:
        return NIVEAUX[2]
    if "montagne" in t:
        return NIVEAUX[3]
    if "vallonn" in t:
        return NIVEAUX[1]
    if "plaine" in t:
        return NIVEAUX[0]
    return None


def presenter(chemin_gpx: str | None, fiche: dict, base: dict | None = None,
              type_force: str | None = None, sans_titres: bool = False) -> dict:
    """Type d'étape, fragments {{caracteristique.*}}, phrase de synthèse et texte du parcours.

    Règle de priorité : une valeur renseignée dans la base (`base`) l'emporte sur l'analyse
    du GPX. Sans GPX, seules les valeurs de la base sont utilisées."""
    base = base or {}
    lieux = fiche.get("lieux", [])
    longueur = fiche.get("longueur_officielle_km") or 0
    CLES = {"profil": "caracteristique.profil", "relief": "caracteristique.relief",
            "route": "caracteristique.route", "arrivee": "caracteristique.arrivee"}

    def relief_base():
        if base.get("relief"):
            return base["relief"]
        if base.get("difficultes_repertoriees"):
            return relief_depuis_difficultes(base["difficultes_repertoriees"])
        return None

    if not chemin_gpx:
        fragments = {CLES["profil"]: base.get("profil") or "", CLES["relief"]: relief_base() or "",
                     CLES["route"]: base.get("route") or "", CLES["arrivee"]: base.get("arrivee") or ""}
        return {
            "typologie": base.get("type_etape"), "typologie_gpx": None, "motifs": [],
            "fragments": fragments, "sources": {k: "BDD" if v else "—" for k, v in fragments.items()},
            "source_type": "BDD" if base.get("type_etape") else "—",
            "description_synthetique": description_synthetique(fragments, base),
            "texte_detaille": chapeau_parcours(fiche, longueur), "parties_km": [],
        }

    points, waypoints = parse_gpx(chemin_gpx)
    a = analyser(points, waypoints)
    typo_gpx, motifs = classifier_detail(a, type_force)
    tr = Trace(points, waypoints)

    # --- type d'étape : la base l'emporte
    type_base = base.get("type_etape")
    typologie = type_base or typo_gpx
    typo_calcul = type_canonique(type_base) or typo_gpx
    source_type = "BDD" if type_base else "analyse GPX"
    if type_base and type_canonique(type_base) not in (None, typo_gpx):
        motifs = list(motifs) + [f"le GPX donnerait « {typo_gpx} » ; la valeur de la base « {type_base} » est conservée"]

    # --- fragments : la base l'emporte, sinon analyse du GPX
    arrivee = base.get("arrivee") or choisir_arrivee(a)
    valeurs_gpx = {"profil": choisir_profil(a, typo_calcul),
                   "relief": choisir_relief(a, typo_calcul, arrivee),
                   "route": "", "arrivee": arrivee}
    valeurs_base = {"profil": base.get("profil"), "relief": relief_base(),
                    "route": base.get("route"), "arrivee": base.get("arrivee")}
    fragments, sources = {}, {}
    for cle, nom in CLES.items():
        if valeurs_base[cle]:
            fragments[nom], sources[nom] = valeurs_base[cle], "BDD"
        else:
            fragments[nom] = valeurs_gpx[cle]
            sources[nom] = "analyse GPX" if valeurs_gpx[cle] else "—"

    # --- texte du parcours
    longueur = longueur or a.distance_km
    montees = detecter_montees(points, waypoints, tr.cum, tr.eles, gain_min=COTE_GAIN_MIN_M,
                               longueur_min=COTE_LONGUEUR_MIN_KM, ecarter_rampes=False)
    parties = decouper(tr, lieux) if tr.longueur >= 2 * PARTIE_MIN_KM else [(0.0, tr.longueur)]
    blocs = [chapeau_parcours(fiche, longueur)]
    adj = None
    for i, (k0, k1) in enumerate(parties):
        titre, texte, adj = paragraphe_partie(i, len(parties), k0, k1, tr, a, montees, lieux, fiche,
                                              fragments[CLES["arrivee"]], adj)
        if len(parties) > 1 and not sans_titres:
            blocs.append(f"=== {titre} ===")
        blocs.append(texte)
    return {
        "typologie": typologie, "typologie_gpx": typo_gpx, "motifs": motifs,
        "fragments": fragments, "sources": sources, "source_type": source_type,
        "description_synthetique": description_synthetique(fragments, base),
        "texte_detaille": "\n\n".join(b for b in blocs if b),
        "parties_km": [[round(k0, 1), round(k1, 1)] for k0, k1 in parties],
    }


# ==========================================================================
# PARTIE 3 : SECTION « PARCOURS DE L'ÉTAPE » (liaison avec la base)
# ==========================================================================
# Cette partie relie la base (mêmes onglets, même cache que le reste du script)
# à l'analyse du fichier GPX (parties 1 et 2 ci-dessus).

DOSSIER_SCRIPT = Path(__file__).resolve().parent
COL_GPX = "{{emplacement.fichier.gpx}}"
COLS_CARACTERISTIQUES = {
    "caracteristique.profil": ["{{caracteristique.profil}}", "{{caractéristique.profil}}"],
    "caracteristique.relief": ["{{caracteristique.relief}}", "{{caractéristique.relief}}"],
    "caracteristique.arrivee": ["{{caracteristique.arrivee}}", "{{caractéristique.arrivee}}"],
}
DIAGNOSTIC: dict = {}   # dernier diagnostic de l'analyse du parcours (affiché à l'écran)


def get_tous_lieux_for_stage(df: pd.DataFrame, id_etape: str) -> list:
    """Tous les lieux traversés avec leur kilométrage (feuille #3), dans l'ordre du parcours.
    Chaque lieu : {km, ville (nom de la commune), page (article Wikipédia), intro (coché pour l'intro)}."""
    id_etape = normalize_id(id_etape)
    subset = df[df["{{id.étape}}"] == id_etape]
    lieux, vus = [], set()
    for _, r in subset.iterrows():
        m = re.search(r"\d+(?:[.,]\d+)?", _get(r, "{{kilometrage}}"))
        commune = _get(r, "{{nom.commune}}") or _get(r, "{{lieu.passage}}")
        if not m or not commune or commune in vus:
            continue
        vus.add(commune)
        lieux.append({
            "km": float(m.group(0).replace(",", ".")),
            "ville": commune,
            "page": _get(r, "{{article.wikipédia.lieu.traversee}}") or commune,
            "intro": _is_checked(_get(r, "{{selection.lieu.intro}}")),
        })
    return sorted(lieux, key=lambda l: l["km"])


def chercher_gpx(row) -> tuple:
    """Fichier GPX de l'étape d'après {{emplacement.fichier.gpx}} (fichier ou dossier).
    Retourne (Path ou None, raison si None)."""
    brut = _get(row, COL_GPX)
    if _is_na(brut):
        return None, "la colonne {{emplacement.fichier.gpx}} est vide pour cette étape"
    p = Path(brut.strip().strip('"'))
    if not p.is_absolute():
        p = DOSSIER_SCRIPT / p
    if p.is_file():
        return p, ""
    if p.is_dir():
        gpx = sorted(p.glob("*.gpx"))
        if len(gpx) == 1:
            return gpx[0], ""
        id_ = _get(row, "{{id.etape}}")
        ed, pos = _get(row, "Edition"), _get(row, "{{position.etape}}")
        motifs = [m.lower() for m in (id_, f"{ed}-stage-{pos}", f"{ed}_stage_{pos}",
                                      f"etape-{pos}", f"stage-{pos}") if m]
        choix = [g for g in gpx if any(m in g.stem.lower() for m in motifs)]
        if len(choix) == 1:
            return choix[0], ""
        return None, (f"le dossier {p} contient {len(gpx)} fichiers .gpx et aucun ne correspond "
                      f"clairement à l'étape {id_} : indique le fichier complet dans la colonne")
    return None, f"fichier ou dossier introuvable : {p}"


def _lien_vers_page_libelle(wikicode: str):
    """« [[Page|Libellé]] » -> (Page, Libellé) ; « [[Paris]] » -> (Paris, Paris) ; sinon None."""
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", wikicode or "")
    if not m:
        return None
    return m.group(1).strip(), (m.group(2) or m.group(1)).strip()


def _moyenne_distance_editions_precedentes(df_etapes: pd.DataFrame, annee: int):
    distances = pd.to_numeric(df_etapes["{{distance.etape}}"], errors="coerce")
    editions = pd.to_numeric(df_etapes["Edition"], errors="coerce")
    d = distances[(editions < annee) & (distances > 0)]
    return round(float(d.mean())) if len(d) else None


def lire_valeurs_base(row) -> dict:
    """Valeurs saisies dans la base : elles l'emportent sur l'analyse du GPX."""
    def val(*colonnes):
        for col in colonnes:
            v = _get(row, col)
            if not _is_na(v):
                return v
        return None

    difficultes = val("{{difficultes.repertoriees}}")
    try:
        difficultes = int(float(difficultes.replace(",", "."))) if difficultes else None
    except ValueError:
        difficultes = None
    return {
        "type_etape": val("{{type.etape}}"),
        "profil": val(*COLS_CARACTERISTIQUES["caracteristique.profil"]),
        "relief": val(*COLS_CARACTERISTIQUES["caracteristique.relief"]),
        "route": val("{{caracteristique.route}}"),
        "arrivee": val(*COLS_CARACTERISTIQUES["caracteristique.arrivee"]),
        "difficultes_repertoriees": difficultes,
        "description_arrivee": val("{{description.arrivee}}"),
    }


def construire_fiche(row, df_etapes: pd.DataFrame, df_lieux: pd.DataFrame, id_etape: str) -> dict:
    """Données de la base nécessaires au texte du parcours (voir presenter())."""
    annee = _to_int(_get(row, "Edition"))

    def extremite(depart: bool) -> dict:
        s = "depart" if depart else "arrivee"
        sa = "depart" if depart else "arrivée"
        lieu = _get(row, f"{{{{lieu.{s}}}}}")
        article = _get(row, f"{{{{article.wikipedia.lieu.{s}}}}}")
        differente = _get(row, f"{{{{ville.étape.different.lieu.{sa}}}}}") == "Oui"
        lien_ville = _lien_vers_page_libelle(_get(row, f"{{{{wikicode.ville.etape.{sa}}}}}"))
        if differente and lien_ville:
            page, nom = lien_ville
        else:
            nom, page = lieu, article or lieu
        d = {"ville": nom, "page": page}
        # {{occurence.accueil...}} = rang de l'étape parmi les accueils de la ville
        # (1 = première fois ; 0 est aussi traité comme « jamais accueilli avant »).
        try:
            occ = _to_int(_get(row, f"{{{{occurence.accueil.ville.etape.{s}}}}}"))
        except ValueError:
            occ = None
        d["departs_avant" if depart else "arrivees_avant"] = max(occ - 1, 0) if occ is not None else None
        if not depart and differente:
            wikicode_lieu = _get(row, "{{wikicode.lieu.arrivée}}")
            if wikicode_lieu:
                d["arrivee_jugee_a"] = _a_lieu(wikicode_lieu)   # même règle que l'introduction
        return d

    try:
        distance = float(_get(row, "{{distance.etape}}").replace(",", "."))
    except ValueError:
        distance = None
    return {
        "annee": annee,
        "depart": extremite(True),
        "arrivee": extremite(False),
        "longueur_officielle_km": distance,
        "longueur_moyenne_editions_precedentes_km": _moyenne_distance_editions_precedentes(df_etapes, annee),
        "lieux": get_tous_lieux_for_stage(df_lieux, id_etape),
    }


def type_force_depuis_base(type_etape: str):
    """Contre-la-montre : seule la base peut le dire (le GPX ne suffit pas)."""
    t = _norm_txt(type_etape)
    if "contre-la-montre" in t or "contre la montre" in t:
        return "clm-equipes" if "equipe" in t else "clm-individuel"
    return None


def preparer_parcours(row, df_etapes, df_lieux, id_etape: str, gpx_override=None) -> dict:
    """Analyse le GPX de l'étape et rédige le texte du parcours. Ne plante jamais :
    en cas de problème, avertit et ne produit que ce que la base permet."""
    base = lire_valeurs_base(row)
    fiche = construire_fiche(row, df_etapes, df_lieux, id_etape)
    type_force = type_force_depuis_base(base.get("type_etape") or "")

    if gpx_override:
        chemin = Path(str(gpx_override).strip('"'))
        raison = "" if chemin.is_file() else f"fichier introuvable : {chemin}"
        chemin = chemin if chemin.is_file() else None
    else:
        chemin, raison = chercher_gpx(row)

    res = None
    if chemin is not None:
        try:
            res = presenter(str(chemin), fiche, base, type_force)
        except Exception as e:  # GPX illisible, sans altitude...
            raison = f"analyse du GPX impossible ({e})"
            chemin = None
    if res is None:
        _warn(f"Parcours de l'étape {id_etape} non analysé : {raison}.")
        res = presenter(None, fiche, base, type_force)

    res["gpx"] = str(chemin) if chemin else None
    res["raison_sans_gpx"] = "" if chemin else raison
    res["base"] = base
    DIAGNOSTIC.clear()
    DIAGNOSTIC.update(res)
    return res


def section_parcours(parcours: dict) -> str:
    texte = parcours["texte_detaille"]
    if parcours["raison_sans_gpx"]:
        texte = (texte + "\n\n" if texte else "") + (
            f"<!-- Profil du parcours non analysé : {parcours['raison_sans_gpx']}. -->")
    return f"== Parcours de l'étape ==\n{texte}"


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
                print(f"{{{{type.etape}}}} : {DIAGNOSTIC.get('typologie') or '(vide)'}  [{DIAGNOSTIC.get('source_type')}]")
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
