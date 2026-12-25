# -*- coding: utf-8 -*-
"""Moteur mutualisé de génération de la section « Parcours de l'étape».

Ce module charge les données Google Sheets, analyse les traces GPX, classe les
étapes et produit le wikicode du parcours. Il est utilisé par
`generateur_parcours_etape.py` et `generateur_wikicode_etape.py`.
"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import statistics
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PureWindowsPath
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd

# ==========================================================================
# ACCÈS À LA BASE
# ==========================================================================

# Id du classeur Google Sheets (dans l'URL, entre /d/ et /edit)
SPREADSHEET_ID = "1YR085RW3biFmAlEqVgx2l8kAD7scg13DoDk2wo8iPLM"


# Gid des différents onglets utilisés (visibles dans l'URL après "gid=").
SHEET_GID_ETAPES = "575442074"        # #1-Liste-etapes


SHEET_GID_TERRITOIRES = "1959028"     # #2-Territoires-traverses-etapes


SHEET_GID_LIEUX = "1787886630"        # #3-Liste-lieux-traverses-etapes


# L'onglet "#6 - Liste des éditions" est chargé via son NOM (pas son gid).
SHEET_NAME_EDITIONS = "#6 - Liste des éditions"


# Onglet "DATA/Engagés par année" : liste des coureurs de chaque édition, avec
# le nom de leur article Wikipédia (sert à lier un coureur à sa 1re mention).
SHEET_NAME_ENGAGES = "DATA/Engagés par année"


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


def normalize_id(id_etape: str) -> str:
    """Uniformise un id d'étape saisi ("602" ou "0602") sur 4 chiffres."""
    id_etape = str(id_etape).strip()
    if id_etape.isdigit():
        id_etape = id_etape.zfill(4)
    return id_etape


def _telecharger(url: str, timeout: int = 90) -> bytes:
    requete = Request(url, headers={"User-Agent": "GenerateurArticleWikipediaTDF/1.0"})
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


def _clean(value) -> str:
    """Nettoie une valeur de cellule (NaN, espaces insécables, etc.)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    # Supprime aussi les espaces de largeur nulle présents dans certaines cellules.
    return str(value).replace("\u200b", "").strip()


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


def get_territoires_for_stage(df: pd.DataFrame, id_etape: str) -> list:
    """
    Retourne la liste des territoires traversés par l'étape, triée par
    {{ordre.territoire}}, sous forme de dicts {nom, type, preposition,
    wikicode, km_gpx_frontiere}. Ne garde que les lignes marquées valides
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
            "km_gpx_frontiere": _get(r, "{{km.gpx.frontière}}"),
        })
    return territoires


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
    lat_sommet: float | None = None
    lon_sommet: float | None = None
    km_sommet_gpx: float | None = None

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
    eles = [p.ele for p in points]
    connus = [i for i, ele in enumerate(eles) if ele is not None]
    if not connus:
        raise ValueError("GPX sans altitude exploitable.")
    for i in range(connus[0]):
        eles[i] = eles[connus[0]]
    for i in range(connus[-1] + 1, len(eles)):
        eles[i] = eles[connus[-1]]
    for debut, fin in zip(connus, connus[1:]):
        for i in range(debut + 1, fin):
            ratio = (i - debut) / (fin - debut)
            eles[i] = eles[debut] + ratio * (eles[fin] - eles[debut])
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
                     ecarter_rampes: bool = True,
                     cum_gpx: list[float] | None = None) -> list[Col]:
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
                      eles[creux], eles[sommet], lat_sommet=points[sommet].lat,
                      lon_sommet=points[sommet].lon,
                      km_sommet_gpx=(cum_gpx if cum_gpx is not None else cum)[sommet])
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
        raise ValueError("GPX trop pauvre : moins de 10 points de trace.")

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
                lat_sommet=c.lat_sommet,
                lon_sommet=c.lon_sommet,
                km_sommet_gpx=c.km_sommet_gpx,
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
        # Le type est imposé par la base (un contre-la-montre ne se déduit pas du GPX), mais le
        # profil est décrit d'après le relief du tracé : on explique ce classement « libre ».
        libre, motifs_libre = classifier_detail(a, None)
        return label, ([f"type imposé par la base : {label} (non déductible du GPX)",
                        f"profil décrit d'après le relief du tracé, comme pour une étape classique : "
                        f"« {libre} »"] + motifs_libre)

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
ECART_DISTANCE_GPX_KM = 2.0
ECART_DISTANCE_GPX_RATIO = 0.05
SEUIL_BOUCLE_KM = 0.5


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


def depart_avec_precision(lieu: dict | None) -> str:
    if not lieu:
        return ""
    texte = ville_avec(lieu, "de")
    reel = lieu.get("lieu_reel")
    if reel and _norm_txt(reel.get("ville")) != _norm_txt(lieu.get("ville")):
        texte += f" (départ réel {ville_avec(reel, 'a')})"
    return texte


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
        self.cum_gpx = list(self.cum)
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


GEOCODAGE_RAYON_KM = 10.0
ANCRE_COUX_ABSENCE = 7.0
LOCALISATION_GEO_MAX_KM = 12.0
LOCALISATION_KM_MAX = 8.0


@dataclass
class RecalageKilometrage:
    ancres: list[dict]
    distance_gpx_km: float
    distance_officielle_km: float
    methode: str
    diagnostic: dict

    @staticmethod
    def _interpole(km: float, source: list[float], cible: list[float]) -> float:
        if len(source) == 1:
            return cible[0]
        if km <= source[0]:
            i = 0
        elif km >= source[-1]:
            i = len(source) - 2
        else:
            i = max(0, min(bisect.bisect_right(source, km) - 1, len(source) - 2))
        span = source[i + 1] - source[i]
        if span <= 0:
            return cible[i]
        ratio = (km - source[i]) / span
        return cible[i] + ratio * (cible[i + 1] - cible[i])

    def vers_officiel(self, km: float) -> float:
        return self._interpole(
            km,
            [a["km_gpx"] for a in self.ancres],
            [a["km_officiel"] for a in self.ancres],
        )

    def vers_gpx(self, km: float) -> float:
        return self._interpole(
            km,
            [a["km_officiel"] for a in self.ancres],
            [a["km_gpx"] for a in self.ancres],
        )

    def appliquer_trace(self, trace: Trace) -> None:
        trace.cum = [self.vers_officiel(km) for km in trace.cum_gpx]
        trace.longueur = trace.cum[-1]

    def appliquer_montees(self, montees: list[Col]) -> None:
        for col in montees:
            col.km_debut = self.vers_officiel(col.km_debut)
            col.km_sommet = self.vers_officiel(col.km_sommet)

    def appliquer_analyse(self, analyse: Analyse) -> None:
        self.appliquer_montees(analyse.cols)
        analyse.distance_km = self.distance_officielle_km
        analyse.col_le_plus_dur = max(
            analyse.cols,
            key=lambda c: c.denivele_m * (c.pente_moyenne / 5.0) ** 1.5,
        ) if analyse.cols else None


def _coordonnees_lieu(lieu: dict) -> tuple[float, float] | None:
    try:
        lat = float(lieu.get("lat"))
        lon = float(lieu.get("lon"))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _coordonnees_manuelles(value) -> tuple[float, float] | None:
    brut = _clean(value)
    if not brut or brut.upper() in ("TRUE", "FALSE"):
        return None
    morceaux = [morceau.strip() for morceau in brut.split(",")]
    if len(morceaux) != 2:
        return None
    try:
        lat, lon = (float(morceau) for morceau in morceaux)
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _candidats_lieu_gpx(lieu: dict, points: list[Point], cum: list[float]) -> list[dict]:
    coordonnees = _coordonnees_lieu(lieu)
    if coordonnees is None or len(points) < 2:
        return []
    centre = Point(coordonnees[0], coordonnees[1], None)
    distances = [haversine_km(centre, point) for point in points]
    candidats = []
    for i, distance in enumerate(distances):
        gauche = distances[i - 1] if i else math.inf
        droite = distances[i + 1] if i + 1 < len(distances) else math.inf
        if distance <= GEOCODAGE_RAYON_KM and distance <= gauche and distance <= droite:
            candidats.append({
                "index": i,
                "km_gpx": cum[i],
                "distance_km": distance,
            })
    candidats.sort(key=lambda c: c["km_gpx"])
    separes = []
    for candidat in candidats:
        if separes and candidat["km_gpx"] - separes[-1]["km_gpx"] < 0.75:
            if candidat["distance_km"] < separes[-1]["distance_km"]:
                separes[-1] = candidat
        else:
            separes.append(candidat)
    if len(separes) > 24:
        separes = sorted(separes, key=lambda c: c["distance_km"])[:24]
        separes.sort(key=lambda c: c["km_gpx"])
    return separes


def associer_lieux_gpx(lieux: list[dict], points: list[Point], cum: list[float],
                       distance_officielle_km: float) -> tuple[list[dict], dict]:
    ratio_global = cum[-1] / distance_officielle_km if distance_officielle_km > 0 else 1.0
    etats = [{"cout": 0.0, "ancres": [], "dernier": None}]
    sans_candidat = []
    for lieu in lieux:
        if _coordonnees_lieu(lieu) is None:
            continue
        candidats = _candidats_lieu_gpx(lieu, points, cum)
        if not candidats:
            sans_candidat.append(lieu["ville"])
            continue
        nouveaux = [
            {"cout": etat["cout"] + ANCRE_COUX_ABSENCE, "ancres": etat["ancres"], "dernier": etat["dernier"]}
            for etat in etats
        ]
        for candidat in candidats:
            meilleur = None
            for etat in etats:
                dernier = etat["dernier"]
                transition = 0.0
                if dernier is not None:
                    delta_officiel = lieu["km"] - dernier["km_officiel"]
                    delta_gpx = candidat["km_gpx"] - dernier["km_gpx"]
                    if delta_officiel <= 0 or delta_gpx <= 0:
                        continue
                    ratio_local = delta_gpx / delta_officiel
                    transition = min(abs(ratio_local - ratio_global) * 8.0, 20.0)
                attendu = lieu["km"] * ratio_global
                cout = (etat["cout"] + candidat["distance_km"] + transition
                        + abs(candidat["km_gpx"] - attendu) * 0.02)
                if meilleur is None or cout < meilleur[0]:
                    meilleur = (cout, etat)
            if meilleur is None:
                continue
            cout, etat = meilleur
            residu = candidat["km_gpx"] - lieu["km"] * ratio_global
            if candidat["distance_km"] <= 3 and abs(residu) <= 5:
                confiance = "élevée"
            elif candidat["distance_km"] <= 7 and abs(residu) <= 15:
                confiance = "moyenne"
            else:
                confiance = "faible"
            ancre = {
                "ville": lieu["ville"],
                "page": lieu.get("page") or lieu["ville"],
                "km_officiel": lieu["km"],
                "km_gpx": candidat["km_gpx"],
                "distance_km": candidat["distance_km"],
                "residu_lineaire_km": residu,
                "confiance": confiance,
                "index": candidat["index"],
                "source_geocodage": _clean(lieu.get("source_geocodage")),
                "statut_geocodage": _clean(lieu.get("statut_geocodage")),
            }
            if ancre["statut_geocodage"] == "geolocalisation_manuelle":
                ancre.update({
                    "geolocalisation_manuelle": True,
                    "lat": lieu["lat"],
                    "lon": lieu["lon"],
                })
            nouveaux.append({
                "cout": cout,
                "ancres": etat["ancres"] + [ancre],
                "dernier": ancre,
            })
        dedupliques = {}
        for etat in nouveaux:
            dernier = etat["dernier"]
            cle = dernier["index"] if dernier else None
            if cle not in dedupliques or etat["cout"] < dedupliques[cle]["cout"]:
                dedupliques[cle] = etat
        etats = list(dedupliques.values())
    meilleur = min(etats, key=lambda etat: etat["cout"])
    ancres = meilleur["ancres"]
    for lieu in lieux:
        lieu["km_gpx"] = None
    for ancre in ancres:
        for lieu in lieux:
            if (lieu["ville"] == ancre["ville"] and lieu["km"] == ancre["km_officiel"]
                    and _coordonnees_lieu(lieu) is not None):
                lieu["km_gpx"] = ancre["km_gpx"]
                lieu["distance_gpx_km"] = ancre["distance_km"]
                lieu["confiance_ancre"] = ancre["confiance"]
                break
    diagnostic = {
        "ancres": ancres,
        "lieux_sans_candidat": sans_candidat,
        "lieux_sans_ancre": [
            lieu["ville"] for lieu in lieux
            if _coordonnees_lieu(lieu) is not None and lieu.get("km_gpx") is None
        ],
    }
    return ancres, diagnostic


def construire_recalage(points: list[Point], cum_gpx: list[float], lieux: list[dict],
                        distance_officielle_km: float | None) -> RecalageKilometrage | None:
    if not distance_officielle_km or distance_officielle_km <= 0 or not cum_gpx or cum_gpx[-1] <= 0:
        return None
    associes, diagnostic = associer_lieux_gpx(
        lieux, points, cum_gpx, distance_officielle_km,
    )
    interieur = []
    ecartees = []
    for ancre in associes:
        if not (0.05 < ancre["km_officiel"] < distance_officielle_km - 0.05
                and 0.05 < ancre["km_gpx"] < cum_gpx[-1] - 0.05):
            ecartees.append(ancre)
        elif ancre["confiance"] == "faible" and abs(ancre["residu_lineaire_km"]) > 20:
            ecartees.append(ancre)
        else:
            interieur.append(ancre)
    brutes = [
        {"ville": "Départ", "km_officiel": 0.0, "km_gpx": 0.0, "confiance": "extrémité"},
        *sorted(interieur, key=lambda a: a["km_officiel"]),
        {"ville": "Arrivée", "km_officiel": distance_officielle_km,
         "km_gpx": cum_gpx[-1], "confiance": "extrémité"},
    ]
    ancres = []
    for ancre in brutes:
        if ancres and (ancre["km_officiel"] <= ancres[-1]["km_officiel"] + 1e-6
                       or ancre["km_gpx"] <= ancres[-1]["km_gpx"] + 1e-6):
            ecartees.append(ancre)
            continue
        ancres.append(ancre)
    for i in range(1, len(ancres) - 1):
        precedent, ancre, suivant = ancres[i - 1], ancres[i], ancres[i + 1]
        span = suivant["km_gpx"] - precedent["km_gpx"]
        if span > 0:
            predit = precedent["km_officiel"] + (
                (ancre["km_gpx"] - precedent["km_gpx"])
                * (suivant["km_officiel"] - precedent["km_officiel"]) / span
            )
            ancre["residu_interpolation_km"] = ancre["km_officiel"] - predit
    non_geocodes = [lieu["ville"] for lieu in lieux if _coordonnees_lieu(lieu) is None]
    ancres_manuelles = [ancre for ancre in ancres if ancre.get("geolocalisation_manuelle")]
    diagnostic.update({
        "methode": "ancres_geographiees" if len(ancres) > 2 else "lineaire",
        "distance_gpx_km": cum_gpx[-1],
        "distance_officielle_km": distance_officielle_km,
        "ratio_global": cum_gpx[-1] / distance_officielle_km,
        "nb_lieux": len(lieux),
        "nb_lieux_geocodes": sum(_coordonnees_lieu(lieu) is not None for lieu in lieux),
        "nb_ancres_interieures": max(0, len(ancres) - 2),
        "nb_ancres_manuelles": len(ancres_manuelles),
        "ancres_manuelles": ancres_manuelles,
        "ancres_retenues": ancres,
        "ancres_ecartees": ecartees,
        "lieux_non_geocodes": non_geocodes,
    })
    return RecalageKilometrage(
        ancres, cum_gpx[-1], distance_officielle_km,
        diagnostic["methode"], diagnostic,
    )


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
def localisation_difficulte(c: Col, lieux: list[dict]) -> tuple[dict | None, str | None]:
    if c.lat_sommet is None or c.lon_sommet is None:
        lieu = lieu_proche(lieux, c.km_sommet)
        return (lieu, "exact") if lieu else (None, None)
    sommet = Point(c.lat_sommet, c.lon_sommet, None)
    candidats = []
    for lieu in lieux:
        coordonnees = _coordonnees_lieu(lieu)
        if coordonnees is None:
            continue
        distance = haversine_km(sommet, Point(coordonnees[0], coordonnees[1], None))
        ecart_officiel = abs(c.km_sommet - lieu["km"])
        ecart_gpx = (abs(c.km_sommet_gpx - lieu["km_gpx"])
                     if c.km_sommet_gpx is not None and lieu.get("km_gpx") is not None else None)
        if (distance <= LOCALISATION_GEO_MAX_KM and ecart_officiel <= LOCALISATION_KM_MAX
                and (ecart_gpx is None or ecart_gpx <= LOCALISATION_KM_MAX)):
            score = distance + 0.35 * ecart_officiel + (0.2 * ecart_gpx if ecart_gpx is not None else 0)
            candidats.append((score, lieu, distance, ecart_officiel, ecart_gpx))
    if not candidats:
        return None, None
    _, lieu, distance, ecart_officiel, ecart_gpx = min(candidats, key=lambda item: item[0])
    if (distance <= 1.5 and ecart_officiel <= 2
            and (ecart_gpx is None or ecart_gpx <= 2)):
        return lieu, "exact"
    if (distance <= 8 and ecart_officiel <= 5
            and (ecart_gpx is None or ecart_gpx <= 5)):
        return lieu, "alentours"
    return None, None


def _ou_difficulte(c: Col, lieux: list[dict]) -> str:
    lieu, precision = localisation_difficulte(c, lieux)
    if not lieu:
        return ""
    if precision == "alentours":
        return f" aux alentours {ville_avec(lieu, 'de')}"
    return f" {ville_avec(lieu, 'a')}"


def decrire_cote(c: Col, lieux: list[dict], rang: str | None = None) -> str:
    mesure = f"{longueur_txt(c.longueur_km)} à {pourcent(c.pente_moyenne)}"
    km = f"km{NBSP}{c.km_sommet:.0f}"
    ou = _ou_difficulte(c, lieux)
    if rang:
        return f"{rang}{ou} ({km}) : {mesure}"
    return f"une côte{ou} ({km}) : {mesure}"


def decrire_grande(c: Col, lieux: list[dict]) -> str:
    """« Col X (km 101 : 13,2 km à 7,6 %, 1 004 m de dénivelé) », « à Laval (km … », « au km 60 (… »."""
    mesure = (f"{longueur_txt(c.longueur_km)} à {pourcent(c.pente_moyenne)}, "
              f"{fr(round(c.denivele_m), 0)}{NBSP}m de dénivelé")
    km = f"km{NBSP}{c.km_sommet:.0f}"
    if c.nom:
        return f"{c.nom} ({km} : {mesure})"
    ou = _ou_difficulte(c, lieux)
    if ou:
        return f"{ou.strip()} ({km} : {mesure})"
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


def _type_chapeau(typologie: str | None) -> str:
    if not typologie:
        return ""
    if typologie.startswith("Étape "):
        return typologie[6:]
    return typologie


def _profil_chapeau(fragments: dict) -> str:
    profil = (fragments.get("caracteristique.profil") or "un profil non précisé").rstrip(" .")
    if profil.startswith("un parcours"):
        return "un profil" + profil[len("un parcours"):]
    return profil


def _relief_avec_preposition(relief: str) -> str:
    relief = relief.rstrip(" .")
    if relief.startswith(("avec ", "sans ", "dont ")):
        return relief
    return f"avec {relief}"


def _difficultes_chapeau(analyse: Analyse | None, montees: list[Col] | None,
                         fragments: dict, base: dict) -> str:
    if base.get("relief"):
        return _relief_avec_preposition(base["relief"])
    if base.get("difficultes_repertoriees") is not None:
        nombre = base["difficultes_repertoriees"]
        if nombre <= 0:
            return "sans difficulté répertoriée"
        pluriel = "s" if nombre > 1 else ""
        return (f"avec {en_lettres(nombre, True)} difficulté{pluriel} "
                f"répertoriée{pluriel}")
    if analyse is None:
        relief = fragments.get("caracteristique.relief")
        if relief:
            return _relief_avec_preposition(relief)
        return "dont les difficultés ne sont pas répertoriées"

    grandes = analyse.grandes_ascensions
    source = montees if montees is not None else analyse.cols
    cotes = [c for c in source if not c.est_grande_ascension and c.pente_moyenne >= COTE_PENTE_MIN]
    morceaux = []
    if grandes:
        if len(grandes) == 1:
            morceaux.append("une grande ascension")
        else:
            morceaux.append(f"un enchaînement de {en_lettres(len(grandes), True)} grandes ascensions")
    if cotes:
        pluriel = "s" if len(cotes) > 1 else ""
        morceaux.append(f"{en_lettres(len(cotes), True)} côte{pluriel}")
    if not morceaux:
        return "sans difficulté majeure"
    return "avec " + " et ".join(morceaux)


def _denivele_total_chapeau(analyse: Analyse | None) -> str:
    valeur = getattr(analyse, "denivele_pos_m", None) if analyse is not None else None
    if not isinstance(valeur, (int, float)) or not math.isfinite(valeur) or valeur < 0:
        return ""
    return (f", pour un dénivelé positif total d’environ "
            f"{fr(arrondi_denivele(valeur), 0)}{NBSP}mètres")


def _libelle_type_distance(type_groupe: str | None) -> str:
    return {
        "Étape de plaine": "étapes de plaine",
        "Étape vallonnée": "étapes vallonnées",
        "Étape de moyenne montagne": "étapes de moyenne montagne",
        "Étape de montagne": "étapes de montagne",
        "clm": "contre-la-montre",
    }.get(type_groupe, "étapes de type similaire")


def _comparaison_distance_chapeau(fiche: dict, longueur: float) -> str | None:
    moyenne = fiche.get("longueur_moyenne_editions_precedentes_km")
    if not fiche.get("distance_comparaison_complete", False) or not moyenne or not longueur:
        return None
    rapport = longueur / moyenne
    ecart = abs(rapport - 1) * 100
    type_texte = _libelle_type_distance(fiche.get("distance_comparaison_type"))
    reference = (f"la moyenne des {type_texte} des cinq éditions précédentes "
                 f"({fr(round(moyenne), 0)}{NBSP}km)")
    if rapport < 1 - DISTANCE_ECART:
        comparaison = f"inférieure de {fr(ecart, 0)}{NBSP}% à {reference}"
    elif rapport > 1 + DISTANCE_ECART:
        comparaison = f"supérieure de {fr(ecart, 0)}{NBSP}% à {reference}"
    else:
        comparaison = f"proche de {reference}"
    return f"sa distance est {comparaison}"


def _inedit_chapeau(fiche: dict) -> str | None:
    dep, arr = fiche.get("depart"), fiche.get("arrivee")
    dep_inedit = dep is not None and dep.get("departs_avant") == 0
    arr_inedit = arr is not None and arr.get("arrivees_avant") == 0
    if arr_inedit and dep_inedit:
        return (f"le parcours est inédit puisque le Tour de France ne s'est jamais rendu "
                f"{ville_avec(arr, 'a')} et qu'aucune étape n'est encore partie "
                f"{ville_avec(dep, 'de')} avant cette édition")
    if arr_inedit:
        return (f"le parcours est inédit puisque le Tour de France ne s'est jamais rendu "
                f"{ville_avec(arr, 'a')} avant cette édition")
    if dep_inedit:
        return (f"le parcours est inédit puisqu'aucune étape du Tour de France n'est encore "
                f"partie {ville_avec(dep, 'de')} avant cette édition")
    return None


def _lieu_reel_chapeau(extremite: dict | None) -> dict | None:
    if not extremite:
        return None
    return extremite.get("lieu_reel") or extremite


def _lieux_reels_identiques(depart: dict | None, arrivee: dict | None) -> bool:
    dep = _lieu_reel_chapeau(depart)
    arr = _lieu_reel_chapeau(arrivee)
    if not dep or not arr or not dep.get("ville") or not arr.get("ville"):
        return False
    return _norm_txt(dep["ville"]) == _norm_txt(arr["ville"])


def _est_boucle(fiche: dict, points: list[Point] | None = None,
                distance_km: float | None = None) -> bool:
    if _lieux_reels_identiques(fiche.get("depart"), fiche.get("arrivee")):
        return True
    if points and len(points) > 1 and distance_km and distance_km > 0.1:
        return haversine_km(points[0], points[-1]) <= SEUIL_BOUCLE_KM
    return False


def _precision_lieu_reel(extremite: dict | None, depart: bool) -> str:
    reel = _lieu_reel_chapeau(extremite)
    if not extremite or not reel or not reel.get("ville"):
        return ""
    if _norm_txt(reel["ville"]) == _norm_txt(extremite.get("ville")):
        return ""
    if depart:
        return f"un départ réel donné {ville_avec(reel, 'a')}"
    return f"une arrivée jugée {ville_avec(reel, 'a')}"


def _clause_lieux_reels(fiche: dict, sujet: str = "le parcours") -> str:
    dep_etape = fiche.get("depart")
    arr_etape = fiche.get("arrivee")
    dep = _lieu_reel_chapeau(dep_etape)
    arr = _lieu_reel_chapeau(arr_etape)
    est_boucle = fiche.get("est_boucle")
    if est_boucle is None:
        est_boucle = _est_boucle(fiche)
    if est_boucle and dep and arr and dep.get("ville") and arr.get("ville"):
        if _lieux_reels_identiques(dep_etape, arr_etape):
            return (f"{sujet} forme une boucle avec un départ et une arrivée réels "
                    f"{ville_avec(dep, 'a')}")
        return (f"{sujet} forme une boucle avec un départ réel {ville_avec(dep, 'a')} "
                f"et une arrivée réelle {ville_avec(arr, 'a')}")
    if not est_boucle and dep_etape and arr_etape and dep_etape.get("ville") and arr_etape.get("ville"):
        texte = (f"le tracé relie {lien(dep_etape['ville'], dep_etape.get('page'))} "
                 f"à {lien(arr_etape['ville'], arr_etape.get('page'))}")
        precisions = [
            _precision_lieu_reel(dep_etape, True),
            _precision_lieu_reel(arr_etape, False),
        ]
        precisions = [precision for precision in precisions if precision]
        if precisions:
            texte += ", avec " + " et ".join(precisions)
        return texte
    if dep and dep.get("ville"):
        return f"le départ réel est donné {ville_avec(dep, 'a')}"
    if arr and arr.get("ville"):
        return f"l'arrivée réelle est jugée {ville_avec(arr, 'a')}"
    return ""


def _phrase_routes_chapeau(fiche: dict, longueur: float, fragments: dict) -> str:
    clauses = []
    lieux_reels = _clause_lieux_reels(fiche)
    if lieux_reels:
        clauses.append(lieux_reels)
    route = (fragments.get("caracteristique.route") or "").rstrip(" .")
    if route:
        if route.startswith("sur "):
            route = route[4:]
        clauses.append(f"le parcours emprunte {route}")
    inedit = _inedit_chapeau(fiche)
    if inedit:
        clauses.append(inedit)
    if not route:
        distance = _comparaison_distance_chapeau(fiche, longueur)
        if distance:
            clauses.append(distance)
    if not clauses:
        clauses.append("aucune information sur le tracé n'est répertoriée")
    texte = " ; ".join(clauses)
    return texte[0].upper() + texte[1:] + "."


def _borne_decoupage(km: float, lieux: list[dict], fiche: dict,
                     premiere: bool, derniere: bool) -> dict | None:
    if premiere:
        dep = fiche.get("depart")
        if dep and dep.get("ville"):
            return dep
    if derniere:
        arr = fiche.get("arrivee")
        if arr and arr.get("ville"):
            return arr
    if lieux:
        lieu = min(lieux, key=lambda l: abs(l["km"] - km))
        if abs(lieu["km"] - km) <= 10:
            return lieu
    return None


def _texte_borne_decoupage(km: float, lieux: list[dict], fiche: dict,
                           premiere: bool, derniere: bool, prep: str) -> str:
    lieu = _borne_decoupage(km, lieux, fiche, premiere, derniere)
    if lieu:
        return ville_avec(lieu, prep)
    kilometrage = f"km{NBSP}{fr(km, 0)}"
    return f"du {kilometrage}" if prep == "de" else f"au {kilometrage}"


def phrase_decoupage(tr: Trace | None, parties: list[tuple[float, float]], montees: list[Col],
                     lieux: list[dict], fiche: dict) -> str:
    if not parties:
        return "Le découpage en sous-sections nécessite l'analyse du tracé GPX."
    if len(parties) == 1:
        return "Le parcours présente un relief suffisamment homogène pour être décrit d'un seul tenant."
    morceaux = []
    for i, (km0, km1) in enumerate(parties):
        longueur = km1 - km0
        dp = tr.dplus_entre(km0, km1)
        ratio = dp / longueur if longueur else 0.0
        net = tr.pente_nette(km0, km1)
        dans = [c for c in montees if km0 <= c.km_sommet <= km1]
        grandes = [c for c in dans if c.est_grande_ascension]
        cotes = [c for c in dans if not c.est_grande_ascension and c.pente_moyenne >= COTE_PENTE_MIN]
        resume = libelle_partie(ratio, net, len(cotes), len(grandes))
        debut = _texte_borne_decoupage(km0, lieux, fiche, i == 0, False, "de")
        fin = _texte_borne_decoupage(km1, lieux, fiche, False, i == len(parties) - 1, "a")
        morceaux.append(f"{resume} {debut} {fin}")
    enumeration = ", ".join(morceaux[:-1]) + ", puis " + morceaux[-1]
    return (f"Le parcours pourrait se décomposer en {en_lettres(len(parties), True)} parties : "
            f"{enumeration}.")


def chapeau_parcours(fiche: dict, longueur: float, typologie: str | None = None,
                     fragments: dict | None = None, analyse: Analyse | None = None,
                     montees: list[Col] | None = None, texte_decoupage: str | None = None,
                     base: dict | None = None) -> str:
    """Chapeau en trois phrases : profil et difficultés, routes et singularités, découpage."""
    fragments = fragments or {}
    base = base or {}
    type_texte = _type_chapeau(typologie)
    sujet = "Cette étape" + (f" {type_texte}" if type_texte else "")
    phrase1 = (f"{sujet} présente {_profil_chapeau(fragments)} "
               f"{_difficultes_chapeau(analyse, montees, fragments, base)}"
               f"{_denivele_total_chapeau(analyse)}.")
    phrase2 = _phrase_routes_chapeau(fiche, longueur, fragments)
    if texte_decoupage is None:
        texte_decoupage = "Le découpage en sous-sections nécessite l'analyse du tracé GPX."
    if not texte_decoupage.endswith("."):
        texte_decoupage += "."
    texte = f"{phrase1} {phrase2} {texte_decoupage}"
    reference = fiche.get("reference_parcours")
    if reference:
        texte = texte.removesuffix(".") + f" {reference}."
    return texte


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


def phrase_relief_partie(sujet: str, egalement: str, adj: str, ratio: float, net: float, evolution) -> str:
    """Première phrase d'une partie : nature du relief, et son évolution le cas échéant."""
    phrase = f"{sujet} est{egalement} {adj}"
    if evolution:
        km_premier, r1, n1, r2, n2 = evolution
        n = max(1, round(km_premier))
        nombre = _nombre_en_lettres(n) if n < 100 else str(n)
        if r1 >= SEUILS_RATIO[0] and r2 <= r1 - ECART_RATIO_MIN:
            # relief concentré au début : évite « est vallonnée, avec un relief vallonné »
            phrase += (f", le relief se concentrant sur les {nombre} premiers kilomètres, "
                       f"avant de s'adoucir sur la fin du parcours")
        else:
            phrase += ", " + phrase_evolution(*evolution)
    elif ratio < SEUILS_RATIO[0] and abs(net) >= 0.3:
        phrase += ", avec une pente douce " + ("descendante" if net < 0 else "montante")
    return phrase + "."


def paragraphe_partie(i: int, n: int, km0: float, km1: float, tr: Trace, a: Analyse,
                      montees: list[Col], lieux: list[dict], fiche: dict,
                      arrivee_frag: str, adj_precedent: str | None = None) -> tuple[str, str, str]:
    """Renvoie (titre, texte, adjectif) d'une partie.
    Texte : relief des parties suivantes, principales difficultés, lieux traversés,
    dénivelé cumulé (+ final pour la dernière partie)."""
    dep, arr = fiche.get("depart"), fiche.get("arrivee")
    longueur = km1 - km0
    dp = tr.dplus_entre(km0, km1)
    ratio = dp / longueur if longueur else 0.0
    net = tr.pente_nette(km0, km1)

    dans = [c for c in montees if km0 <= c.km_sommet <= km1]
    grandes = [c for c in dans if c.est_grande_ascension]
    cotes = [c for c in dans if not c.est_grande_ascension and c.pente_moyenne >= COTE_PENTE_MIN]

    phrases = []
    # --- 1) description du relief des parties suivantes
    adj = adjectif_partie(ratio)
    if i > 0:
        sujet = f"La {ordinal_partie(i, n)} partie"
        egalement = " également" if adj_precedent == adj else ""
        evolution = chercher_evolution(tr, km0, km1)
        phrases.append(phrase_relief_partie(sujet, egalement, adj, ratio, net, evolution))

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
    debut_txt = (depart_avec_precision(dep) if dep and i == 0 else ville_avec(l0, "de") if l0 else "")
    fin_txt = (ville_avec(arr, "a") if arr and i == n - 1 else ville_avec(l1, "a") if l1 else "")
    passages = [l for l in lieux if km0 + 3 < l["km"] < km1 - 3 and l not in (l0, l1)]
    choisis = sorted([l for l in passages if l.get("intro")][:5] or echantillon(passages, 5),
                     key=lambda l: l["km"])
    liste = liste_fr([f"{lien(l['ville'], l.get('page'))} (km{NBSP}{l['km']:.0f})" for l in choisis])
    sujet_lieux = "L'étape" if n == 1 else "Elle"
    trajet = ""
    if fiche.get("est_boucle") and i == n - 1:
        if i == 0:
            trajet = _clause_lieux_reels(fiche, sujet_lieux)
        else:
            arr_reel = _lieu_reel_chapeau(arr)
            if arr_reel:
                trajet = f"{sujet_lieux} revient {ville_avec(arr_reel, 'a')}"
    elif debut_txt and fin_txt:
        trajet = f"{sujet_lieux} va {debut_txt} {fin_txt}"
    if trajet:
        phrases.append(trajet + (f", en passant notamment par {liste}." if choisis else "."))
    elif choisis:
        phrases.append(f"{sujet_lieux} traverse notamment {liste}.")

    # --- 4) dénivelé, lignes droites
    phrases.append(f"Le dénivelé positif cumulé sur cette portion est d'environ {fr(arrondi_denivele(dp), 0)}{NBSP}mètres "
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


def type_canonique(texte: object) -> str | None:
    """Ramène un {{type.etape}} de la base à l'une des typologies connues du script."""
    t = unicodedata.normalize("NFD", _clean(texte))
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
    fiche = dict(fiche)
    fiche["est_boucle"] = _est_boucle(fiche)
    lieux = fiche.get("lieux", [])
    longueur = fiche.get("longueur_officielle_km") or 0
    CLES = {"profil": "caracteristique.profil", "relief": "caracteristique.relief",
            "route": "caracteristique.route", "arrivee": "caracteristique.arrivee"}
    alertes = []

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
            "texte_detaille": chapeau_parcours(
                fiche, longueur, typologie=base.get("type_etape"), fragments=fragments,
                texte_decoupage=phrase_decoupage(None, [], [], lieux, fiche), base=base,
            ),
            "parties_km": [],
            "alertes": alertes,
            "recalage": None,
        }

    points, waypoints = parse_gpx(chemin_gpx)
    a = analyser(points, waypoints)
    fiche["est_boucle"] = _est_boucle(fiche, points, a.distance_km)
    if longueur and a.distance_km:
        ecart = abs(a.distance_km - longueur)
        seuil = max(ECART_DISTANCE_GPX_KM, longueur * ECART_DISTANCE_GPX_RATIO)
        if ecart > seuil:
            alerte = (f"distance GPX de {fr(a.distance_km)}{NBSP}km contre "
                      f"{fr(longueur)}{NBSP}km officiels ; les kilométrages des lieux peuvent être décalés")
            alertes.append(alerte)
            _warn(alerte)
    typo_gpx, motifs = classifier_detail(a, type_force)
    typo_libre = classifier_detail(a, None)[0] if type_force else typo_gpx
    tr = Trace(points, waypoints)
    recalage = construire_recalage(points, tr.cum_gpx, lieux, longueur)
    if recalage:
        recalage.appliquer_trace(tr)
        recalage.appliquer_analyse(a)
        if lieux and recalage.methode == "lineaire":
            _warn("Recalage kilométrique linéaire : aucune ancre géographique intérieure fiable n'a été retenue.")
    diagnostic_recalage = recalage.diagnostic if recalage else {
        "methode": "gpx",
        "distance_gpx_km": tr.cum_gpx[-1],
        "distance_officielle_km": longueur or None,
        "nb_ancres_interieures": 0,
    }

    # --- type d'étape : la base l'emporte
    type_base = base.get("type_etape")
    typologie = type_base or typo_gpx
    type_base_canonique = type_canonique(type_base)
    typo_calcul = typo_libre if type_force else (type_base_canonique or typo_gpx)
    source_type = "BDD" if type_base else "analyse GPX"
    if type_base and type_base_canonique is None:
        alerte = f"type d'étape non reconnu dans la base : « {type_base} » ; valeur conservée"
        alertes.append(alerte)
        motifs = list(motifs) + [alerte]
        _warn(alerte)
    elif type_base and type_base_canonique != typo_gpx:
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
    montees = detecter_montees(points, waypoints, tr.cum_gpx, tr.eles, gain_min=COTE_GAIN_MIN_M,
                               longueur_min=COTE_LONGUEUR_MIN_KM, ecarter_rampes=False,
                               cum_gpx=tr.cum_gpx)
    if recalage:
        recalage.appliquer_montees(montees)
    parties = decouper(tr, lieux) if tr.longueur >= 2 * PARTIE_MIN_KM else [(0.0, tr.longueur)]
    texte_decoupage = phrase_decoupage(tr, parties, montees, lieux, fiche)
    blocs = [chapeau_parcours(
        fiche, longueur, typologie=typologie, fragments=fragments, analyse=a,
        montees=montees, texte_decoupage=texte_decoupage, base=base,
    )]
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
        "alertes": alertes,
        "recalage": diagnostic_recalage,
    }


# ==========================================================================
# PARTIE 3 : SECTION « PARCOURS DE L'ÉTAPE » (liaison avec la base)
# ==========================================================================
# Cette partie relie la base (mêmes onglets, même cache que le reste du script)
# à l'analyse du fichier GPX (parties 1 et 2 ci-dessus).

DOSSIER_SCRIPT = Path(__file__).resolve().parent
DOSSIER_GPX = Path(os.environ.get("TDF_GPX_DIR", "gpx"))
if not DOSSIER_GPX.is_absolute():
    DOSSIER_GPX = DOSSIER_SCRIPT / DOSSIER_GPX
COL_GPX = "{{emplacement.fichier.gpx}}"
COLS_CARACTERISTIQUES = {
    "caracteristique.profil": ["{{caracteristique.profil}}", "{{caractéristique.profil}}"],
    "caracteristique.relief": ["{{caracteristique.relief}}", "{{caractéristique.relief}}"],
    "caracteristique.arrivee": ["{{caracteristique.arrivee}}", "{{caractéristique.arrivee}}"],
}
DIAGNOSTIC: dict = {}   # dernier diagnostic de l'analyse du parcours (affiché à l'écran)


def _norm_lieu(value) -> str:
    texte = _clean(value).replace("œ", "oe").replace("Œ", "OE")
    texte = re.sub(r"\([^)]*\)", " ", texte)
    texte = _norm_txt(texte)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", texte)).strip()


def _alias_lieu(lieu: dict) -> set[str]:
    valeurs = [lieu.get("ville", ""), lieu.get("page", "")]
    alias = set()
    for valeur in valeurs:
        brut = _clean(valeur)
        if not brut:
            continue
        m = _LIEN_WIKI.search(brut)
        candidats = [brut]
        if m:
            candidats.extend([m.group(1), m.group(2) or m.group(1)])
        for candidat in candidats:
            normalise = _norm_lieu(candidat)
            if normalise:
                alias.add(normalise)
    return alias


def _resultat_geocodage(data: dict, statut: str, avertissement: str = "") -> dict | None:
    centre = data.get("centre") or {}
    coordonnees = centre.get("coordinates") or []
    if len(coordonnees) < 2:
        return None
    try:
        lon, lat = float(coordonnees[0]), float(coordonnees[1])
    except (TypeError, ValueError):
        return None
    resultat = {
        "lat": lat,
        "lon": lon,
        "nom_geocodage": _clean(data.get("nom")),
        "code_geocodage": _clean(data.get("code")),
        "source_geocodage": "geo.api.gouv.fr",
        "statut_geocodage": statut,
    }
    if avertissement:
        resultat["avertissement_geocodage"] = avertissement
    return resultat


def _noms_recherche_lieu(lieu: dict) -> list[str]:
    noms = {}
    for valeur in (lieu.get("ville", ""), lieu.get("page", "")):
        brut = _clean(valeur)
        if not brut:
            continue
        candidats = [re.sub(r"\([^)]*\)", "", brut).strip(), brut]
        m = _LIEN_WIKI.search(brut)
        if m:
            candidats.extend([m.group(1), m.group(2) or m.group(1)])
        for candidat in candidats:
            candidat = candidat.replace("_", " ").strip()
            normalise = _norm_lieu(candidat)
            if normalise and normalise not in noms:
                noms[normalise] = candidat
    return list(noms.values())


def _distance_minimum_trace(data: dict, points: list[Point] | None) -> float:
    if not points:
        return 0.0
    centre = (data.get("centre") or {}).get("coordinates") or []
    if len(centre) < 2:
        return math.inf
    try:
        point = Point(float(centre[1]), float(centre[0]), None)
    except (TypeError, ValueError):
        return math.inf
    return min(haversine_km(point, p) for p in points)


def _geocoder_lieu_geo(lieu: dict, telechargeur, points: list[Point] | None = None) -> dict | None:
    alias = _alias_lieu(lieu)
    brut_code = _clean(lieu.get("code_insee"))
    code = brut_code[:-2] if re.fullmatch(r"\d{5}\.0", brut_code) else brut_code
    code = code if re.fullmatch(r"\d{5}", code) else ""
    divergence = None
    erreur_code = None
    if code:
        url = f"https://geo.api.gouv.fr/communes/{code}?fields=nom,code,centre"
        try:
            data = json.loads(telechargeur(url).decode("utf-8"))
            if data and _norm_lieu(data.get("nom")) in alias:
                return _resultat_geocodage(data, "code_insee_valide")
            divergence = data or None
        except Exception as erreur:
            erreur_code = erreur
    nom = _clean(lieu.get("ville"))
    correspondances = {}
    for nom_recherche in _noms_recherche_lieu(lieu):
        url = ("https://geo.api.gouv.fr/communes?nom=" + quote(nom_recherche, safe="")
               + "&fields=nom,code,centre&boost=population&limit=100")
        try:
            donnees = json.loads(telechargeur(url).decode("utf-8"))
        except Exception:
            continue
        if not isinstance(donnees, list):
            continue
        for data in donnees:
            if _norm_lieu(data.get("nom")) in alias:
                cle = (_clean(data.get("code")), _norm_lieu(data.get("nom")))
                correspondances[cle] = data
    if not correspondances:
        return None
    candidats = list(correspondances.values())
    if points:
        candidats.sort(key=lambda data: _distance_minimum_trace(data, points))
    else:
        candidats.sort(key=lambda data: _norm_lieu(data.get("nom")) != _norm_lieu(nom))
    data = candidats[0]
    distance_trace = _distance_minimum_trace(data, points) if points else None
    if divergence:
        avertissement = (
            f"{nom} : le code INSEE {code} de la BDD correspond à "
            f"{_clean(divergence.get('nom'))} ({code}) ; coordonnées retenues pour "
            f"{_clean(data.get('nom'))} ({_clean(data.get('code'))}) d'après le nom"
        )
        statut = "nom_apres_divergence_code"
    elif erreur_code:
        avertissement = ""
        statut = "nom_apres_erreur_code"
    else:
        avertissement = ""
        statut = "nom_seul" if not code else "nom"
    if points and len(candidats) > 1:
        statut += "_et_trace"
    resultat = _resultat_geocodage(data, statut, avertissement)
    if resultat and distance_trace is not None:
        resultat["distance_trace_km"] = distance_trace
    return resultat


def _geocoder_wikidata(lieu: dict, telechargeur, points: list[Point]) -> dict | None:
    alias = _alias_lieu(lieu)
    trouves = {}
    for nom in _noms_recherche_lieu(lieu):
        url = ("https://www.wikidata.org/w/api.php?action=wbsearchentities&search="
               + quote(nom, safe="") + "&language=fr&format=json&limit=10&type=item")
        try:
            donnees = json.loads(telechargeur(url).decode("utf-8"))
        except Exception:
            continue
        for item in donnees.get("search", []):
            qid = _clean(item.get("id"))
            if not qid:
                continue
            libelle = _clean(item.get("label"))
            noms = [libelle, *item.get("aliases", [])]
            if not any(_norm_lieu(nom_item) in alias for nom_item in noms):
                continue
            priorite = 0 if _norm_lieu(libelle) in alias else 1
            if qid not in trouves or priorite < trouves[qid][0]:
                trouves[qid] = (priorite, item)
    if not trouves:
        return None
    candidats = []
    elements = list(trouves.items())
    for debut in range(0, len(elements), 20):
        groupe = elements[debut:debut + 20]
        ids = "|".join(qid for qid, _ in groupe)
        url = ("https://www.wikidata.org/w/api.php?action=wbgetentities&ids="
               + quote(ids, safe="|")
               + "&props=claims|labels&languages=fr|en&format=json")
        try:
            entites = json.loads(telechargeur(url).decode("utf-8")).get("entities", {})
        except Exception:
            continue
        for qid, (priorite, item) in groupe:
            entite = entites.get(qid) or {}
            claims = entite.get("claims", {})
            coordonnees = claims.get("P625") or []
            if not coordonnees:
                continue
            try:
                valeur = coordonnees[0]["mainsnak"]["datavalue"]["value"]
                lat = float(valeur["latitude"])
                lon = float(valeur["longitude"])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if valeur.get("globe") and not valeur["globe"].endswith("/Q2"):
                continue
            labels = entite.get("labels", {})
            nom = _clean((labels.get("fr") or labels.get("en") or {}).get("value")) or _clean(item.get("label"))
            point = Point(lat, lon, None)
            distance = min(haversine_km(point, p) for p in points) if points else 0.0
            code_claims = claims.get("P374") or []
            code = ""
            if code_claims:
                code = _clean(code_claims[0].get("mainsnak", {}).get("datavalue", {}).get("value"))
            candidats.append((priorite, distance, {
                "lat": lat,
                "lon": lon,
                "nom_geocodage": nom,
                "code_geocodage": code,
                "qid_wikidata": qid,
                "source_geocodage": "wikidata.org",
                "statut_geocodage": "wikidata_et_trace" if points else "wikidata",
                "distance_trace_km": distance,
            }))
    if not candidats:
        return None
    return min(candidats, key=lambda candidat: (candidat[0], candidat[1]))[2]


def _geocoder_lieu(lieu: dict, telechargeur, points: list[Point] | None = None) -> dict | None:
    resultat = _geocoder_lieu_geo(lieu, telechargeur, points)
    if not points:
        return resultat
    distance = resultat.get("distance_trace_km") if resultat else None
    if distance is None and resultat:
        distance = _distance_minimum_trace({
            "centre": {"coordinates": [resultat["lon"], resultat["lat"]]},
        }, points)
    if resultat and distance is not None and distance <= GEOCODAGE_RAYON_KM:
        return resultat
    secours = _geocoder_wikidata(lieu, telechargeur, points)
    if secours and (not resultat or distance is None
                    or secours.get("distance_trace_km", math.inf) < distance):
        if resultat and resultat.get("avertissement_geocodage"):
            secours["avertissement_geocodage"] = (
                resultat["avertissement_geocodage"]
                + f" ; coordonnées finales : {secours.get('nom_geocodage')} via Wikidata"
            )
        return secours
    return resultat or secours


def _telecharger_avec_reessai(telechargeur, url: str) -> bytes:
    for tentative in range(3):
        try:
            return telechargeur(url)
        except Exception as erreur:
            code = getattr(erreur, "code", None)
            if code != 429 and not (isinstance(code, int) and 500 <= code < 600):
                raise
            if tentative == 2:
                raise
            time.sleep(2 ** tentative)
    raise RuntimeError("téléchargement impossible")


def _signature_trace(points: list[Point] | None) -> str:
    if not points:
        return "sans_trace"
    return (f"{min(p.lat for p in points):.2f},{min(p.lon for p in points):.2f},"
            f"{max(p.lat for p in points):.2f},{max(p.lon for p in points):.2f},{len(points)}")


def geocoder_lieux(lieux: list[dict], cache_path=None, telechargeur=None,
                   points: list[Point] | None = None) -> tuple[list[dict], dict]:
    chemin = Path(cache_path) if cache_path is not None else DOSSIER_CACHE / "geocodage_lieux.json"
    try:
        cache = json.loads(chemin.read_text(encoding="utf-8"))
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    telechargeur_base = telechargeur or (lambda url: _telecharger(url, timeout=15))

    def appel(url):
        return _telecharger_avec_reessai(telechargeur_base, url)

    copies = [dict(lieu) for lieu in lieux]
    signature = _signature_trace(points)
    cles = [
        "|".join(["v3", signature, _clean(lieu.get("code_insee")),
                   _norm_lieu(lieu.get("ville")), _norm_lieu(lieu.get("page"))])
        for lieu in copies
    ]
    modifie = False
    avertissements_manuels = {}
    for i, lieu in enumerate(copies):
        brut = _clean(lieu.get("geolocalisation_manuelle"))
        if (brut and brut.upper() not in ("TRUE", "FALSE")
                and _coordonnees_manuelles(brut) is None):
            avertissements_manuels[i] = (
                f"{lieu['ville']} : géolocalisation manuelle invalide {brut!r} ; "
                "géocodage automatique utilisé."
            )

    def resoudre(i):
        coordonnees = _coordonnees_manuelles(copies[i].get("geolocalisation_manuelle"))
        if coordonnees is not None:
            lat, lon = coordonnees
            resultat = {
                "lat": lat,
                "lon": lon,
                "nom_geocodage": (_clean(copies[i].get("nom_complet"))
                                  or _clean(copies[i].get("ville"))),
                "code_geocodage": _clean(copies[i].get("code_insee")),
                "source_geocodage": "BDD",
                "statut_geocodage": "geolocalisation_manuelle",
            }
            if points:
                point = Point(lat, lon, None)
                resultat["distance_trace_km"] = min(
                    haversine_km(point, p) for p in points
                )
            return i, resultat, False
        if cles[i] in cache:
            return i, cache[cles[i]], False
        try:
            resultat = _geocoder_lieu(copies[i], appel, points)
        except Exception:
            resultat = None
        return i, resultat, True

    with ThreadPoolExecutor(max_workers=min(3, max(1, len(copies)))) as pool:
        resultats = list(pool.map(resoudre, range(len(copies))))
    avertissements = list(avertissements_manuels.values())
    for i, resultat, nouveau in resultats:
        if resultat:
            copies[i].update(resultat)
            if nouveau and "erreur" not in resultat.get("statut_geocodage", ""):
                cache[cles[i]] = resultat
                modifie = True
        if resultat and resultat.get("avertissement_geocodage"):
            avertissements.append(resultat["avertissement_geocodage"])
    if modifie:
        try:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            temporaire = chemin.with_suffix(chemin.suffix + ".tmp")
            temporaire.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
            temporaire.replace(chemin)
        except OSError as erreur:
            _warn(f"Cache de géocodage non enregistré : {erreur}")
    for avertissement in avertissements:
        _warn(avertissement)
    non_resolus = [lieu["ville"] for lieu in copies if _coordonnees_lieu(lieu) is None]
    if non_resolus:
        _warn("Géocodage non résolu pour : " + ", ".join(non_resolus)
              + " ; repli sur le recalage linéaire pour ces lieux.")
    geolocalisations_manuelles = [
        {"ville": lieu["ville"], "lat": lieu["lat"], "lon": lieu["lon"]}
        for lieu in copies
        if lieu.get("statut_geocodage") == "geolocalisation_manuelle"
    ]
    diagnostic = {
        "source": "geo.api.gouv.fr et Wikidata",
        "nb_lieux": len(copies),
        "nb_geocodes": len(copies) - len(non_resolus),
        "nb_geolocalisations_manuelles": len(geolocalisations_manuelles),
        "geolocalisations_manuelles": geolocalisations_manuelles,
        "lieux_non_resolus": non_resolus,
        "avertissements": avertissements,
    }
    return copies, diagnostic


def get_tous_lieux_for_stage(df: pd.DataFrame, id_etape: str) -> list:
    """Lieux traversés et km officiels (feuille #3), dans l'ordre du parcours.
    Chaque lieu contient aussi son article Wikipédia, son code INSEE, ses indicateurs
    de sélection pour l'introduction et la carte, ainsi que son statut et sa catégorie
    de col. Les doublons exacts sont retirés, pas les passages répétés à des km différents."""
    id_etape = normalize_id(id_etape)
    subset = df[df["{{id.étape}}"] == id_etape]
    lieux, vus = [], set()
    for _, r in subset.iterrows():
        m = re.search(r"\d+(?:[.,]\d+)?", _get(r, "{{kilometrage}}"))
        commune = _get(r, "{{nom.commune}}") or _get(r, "{{lieu.passage}}")
        if not m or not commune:
            continue
        km = float(m.group(0).replace(",", "."))
        if (commune, km) in vus:
            continue
        vus.add((commune, km))
        lieux.append({
            "km": km,
            "ville": commune,
            "departement": _get(r, "{{departement.commune}}"),
            "lieu_passage": _get(r, "{{lieu.passage}}"),
            "nom_complet": _get(r, "{{nom.complet.lieu}}"),
            "page": _get(r, "{{article.wikipédia.lieu.traversee}}") or commune,
            "wikicode": _get(r, "{{wikicode.lieu.passage}}"),
            "intro": _is_checked(_get(r, "{{selection.lieu.intro}}")),
            "carte": _is_checked(_get(r, "{{selection.lieux.carte}}")),
            "col_montagne": _is_checked(_get(r, "{{col.montagne}}")),
            "categorie_col": _get(r, "{{categorie.col}}"),
            "code_insee": _get(r, "{{code.insee.commune}}"),
            "geolocalisation_manuelle": _get(r, "{{geolocalisation.manuelle}}"),
        })
    return sorted(lieux, key=lambda l: l["km"])


def chercher_gpx(row) -> tuple:
    """Fichier GPX de l'étape d'après {{emplacement.fichier.gpx}} (fichier ou dossier).
    Retourne (Path ou None, raison si None)."""
    brut = _get(row, COL_GPX)
    if _is_na(brut):
        return None, "la colonne {{emplacement.fichier.gpx}} est vide pour cette étape"
    brut = brut.strip().strip('"')
    p = Path(brut)
    windows = PureWindowsPath(brut)
    if p.is_absolute():
        candidats = [p]
    elif windows.is_absolute():
        candidats = [DOSSIER_SCRIPT / windows.name, DOSSIER_GPX / windows.name]
    else:
        candidats = [DOSSIER_SCRIPT / p, DOSSIER_GPX / p, DOSSIER_GPX / p.name]
    candidats = list(dict.fromkeys(candidats))
    raisons = []
    for candidat in candidats:
        if candidat.is_file():
            return candidat, ""
        if candidat.is_dir():
            gpx = sorted(candidat.glob("*.gpx"))
            if len(gpx) == 1:
                return gpx[0], ""
            id_ = _get(row, "{{id.etape}}")
            ed, pos = _get(row, "Edition"), _get(row, "{{position.etape}}")
            motifs = [m.lower() for m in (id_, f"{ed}-stage-{pos}", f"{ed}_stage_{pos}",
                                          f"etape-{pos}", f"stage-{pos}") if m]
            choix = [g for g in gpx if any(m in g.stem.lower() for m in motifs)]
            if len(choix) == 1:
                return choix[0], ""
            raisons.append(f"le dossier {candidat} contient {len(gpx)} fichiers .gpx et aucun ne correspond "
                           f"clairement à l'étape {id_} : indique le fichier complet dans la colonne")
    if raisons:
        return None, raisons[0]
    return None, f"fichier ou dossier introuvable : {candidats[0]}"


def _lien_vers_page_libelle(wikicode: str):
    """« [[Page|Libellé]] » -> (Page, Libellé) ; « [[Paris]] » -> (Paris, Paris) ; sinon None."""
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", wikicode or "")
    if not m:
        return None
    return m.group(1).strip(), (m.group(2) or m.group(1)).strip()


def _type_distance_similarite(type_etape: object) -> str | None:
    canonique = type_canonique(type_etape)
    if canonique and canonique.startswith("Étape de contre-la-montre"):
        return "clm"
    return canonique


def _statistiques_distance_similarites(df_etapes: pd.DataFrame, annee: int,
                                       type_etape: str | None) -> dict:
    distances = pd.to_numeric(df_etapes["{{distance.etape}}"], errors="coerce")
    editions = pd.to_numeric(df_etapes["Edition"], errors="coerce")
    if "{{type.etape}}" in df_etapes.columns:
        types = df_etapes["{{type.etape}}"].apply(_type_distance_similarite)
    else:
        types = pd.Series(None, index=df_etapes.index, dtype=object)
    groupe = _type_distance_similarite(type_etape)
    annees = sorted(
        {int(valeur) for valeur in editions.dropna().unique() if valeur < annee},
        reverse=True,
    )[:5]
    resultat = {
        "longueur_moyenne_editions_precedentes_km": None,
        "distance_comparaison_type": groupe,
        "distance_comparaison_editions": annees,
        "distance_comparaison_editions_manquantes": [],
        "distance_comparaison_nb_etapes": 0,
        "distance_comparaison_complete": False,
    }
    if not groupe or len(annees) < 5:
        return resultat

    masque_total = pd.Series(False, index=df_etapes.index)
    for annee_precedente in annees:
        masque = ((editions == annee_precedente) & (types == groupe) & (distances > 0))
        if not masque.any():
            resultat["distance_comparaison_editions_manquantes"].append(annee_precedente)
        masque_total |= masque
    if resultat["distance_comparaison_editions_manquantes"]:
        return resultat

    selection = distances[masque_total]
    resultat.update({
        "longueur_moyenne_editions_precedentes_km": round(float(selection.mean())),
        "distance_comparaison_nb_etapes": int(selection.count()),
        "distance_comparaison_complete": True,
    })
    return resultat


_MOIS_FR = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)


def _date_reference(row) -> str:
    brut = _get(row, "{{date.etape}}")
    for format_date in ("%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            date = datetime.strptime(brut, format_date)
            return f"{date.day} {_MOIS_FR[date.month - 1]} {date.year}"
        except ValueError:
            pass
    raise ValueError(f"date d'étape illisible : {brut!r}")


def _parametres_gallica(url: str) -> tuple[int, str]:
    ark = re.search(r"ark:/12148/([^/?#]+)", url)
    page = re.search(r"/f(\d+)(?:\.item)?(?:[/?#.]|$)", url)
    if not ark or not page:
        raise ValueError(f"URL Gallica sans ark ou sans page : {url}")
    numero = int(page.group(1))
    return numero, f"{ark.group(1)}/f{numero}"


NOM_REFERENCE_PARCOURS = ":0"


def _reference_gallica(page: int, date: str, gallica_id: str) -> str:
    return (
        f'<ref name="{NOM_REFERENCE_PARCOURS}">'
        "{{Article|langue=fr|titre=Itinéraire de l'étape.|"
        "périodique=L'Équipe : le stade, l'air, la route|pages="
        + str(page)
        + "|date="
        + date
        + "|lire en ligne={{Gallica|id="
        + gallica_id
        + "}}|accès url=libre}}</ref>"
    )


def _reference_parcours(row, df_etapes: pd.DataFrame) -> str | None:
    url = _get(row, "{{lien.article.reference.parcours}}")
    source = row
    if _is_na(url):
        editions = pd.to_numeric(df_etapes["Edition"], errors="coerce")
        ids = pd.to_numeric(df_etapes["{{id.etape}}"], errors="coerce")
        annee = pd.to_numeric(pd.Series([_get(row, "Edition")]), errors="coerce").iloc[0]
        id_actuel = pd.to_numeric(pd.Series([_get(row, "{{id.etape}}")]), errors="coerce").iloc[0]
        if pd.isna(annee) or pd.isna(id_actuel):
            return None
        candidats = df_etapes[(editions == annee) & (ids < id_actuel)].copy()
        candidats["_id"] = ids.loc[candidats.index]
        candidats = candidats.sort_values("_id", ascending=False)
        source = None
        for _, candidat in candidats.iterrows():
            url_candidat = _get(candidat, "{{lien.article.reference.parcours}}")
            if not _is_na(url_candidat):
                source = candidat
                url = url_candidat
                break
        if source is None:
            return None
    try:
        page, gallica_id = _parametres_gallica(url)
        date = _date_reference(source)
    except ValueError as erreur:
        _warn(f"Référence de parcours ignorée pour l'étape {_get(row, '{{id.etape}}')} : {erreur}")
        return None
    return _reference_gallica(page, date, gallica_id)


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


def construire_fiche(row, df_etapes: pd.DataFrame, df_lieux: pd.DataFrame, id_etape: str,
                     df_territoires: pd.DataFrame | None = None) -> dict:
    """Données de la base nécessaires au texte du parcours (voir presenter())."""
    annee = _to_int(_get(row, "Edition"))
    try:
        position_etape = _to_int(_get(row, "{{position.etape}}"))
    except ValueError:
        position_etape = None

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
        reel = {"ville": lieu, "page": article or lieu} if lieu else None
        d = {"ville": nom, "page": page, "lieu_reel": reel}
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
        **_statistiques_distance_similarites(df_etapes, annee, _get(row, "{{type.etape}}")),
        "reference_parcours": _reference_parcours(row, df_etapes),
        "position_etape": position_etape,
        "territoires": (
            get_territoires_for_stage(df_territoires, id_etape)
            if df_territoires is not None and not df_territoires.empty else []
        ),
        "lieux": get_tous_lieux_for_stage(df_lieux, id_etape),
    }


def type_force_depuis_base(type_etape: str):
    """Contre-la-montre : seule la base peut le dire (le GPX ne suffit pas)."""
    t = _norm_txt(type_etape)
    if "contre-la-montre" in t or "contre la montre" in t:
        return "clm-equipes" if "equipe" in t else "clm-individuel"
    return None


def preparer_parcours(row, df_etapes, df_lieux, id_etape: str, gpx_override=None,
                      df_territoires=None) -> dict:
    """Analyse le GPX de l'étape et rédige le texte du parcours. Ne plante jamais :
    en cas de problème, avertit et ne produit que ce que la base permet."""
    base = lire_valeurs_base(row)
    fiche = construire_fiche(row, df_etapes, df_lieux, id_etape, df_territoires)
    type_force = type_force_depuis_base(base.get("type_etape") or "")

    if gpx_override:
        chemin = Path(str(gpx_override).strip('"'))
        raison = "" if chemin.is_file() else f"fichier introuvable : {chemin}"
        chemin = chemin if chemin.is_file() else None
    else:
        chemin, raison = chercher_gpx(row)

    diagnostic_geocodage = {
        "source": "geo.api.gouv.fr et Wikidata",
        "nb_lieux": len(fiche.get("lieux", [])),
        "nb_geocodes": 0,
        "nb_geolocalisations_manuelles": 0,
        "geolocalisations_manuelles": [],
        "lieux_non_resolus": [],
        "avertissements": [],
    }
    if chemin is not None and fiche.get("lieux"):
        try:
            points_geocodage = parse_gpx(str(chemin))[0]
        except Exception:
            points_geocodage = None
        try:
            fiche["lieux"], diagnostic_geocodage = geocoder_lieux(
                fiche["lieux"], points=points_geocodage,
            )
        except Exception as erreur:
            _warn(f"Géocodage impossible ({erreur}) ; recalage linéaire utilisé.")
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
    res["geocodage"] = diagnostic_geocodage
    res["tableau_parcours"] = tableau_parcours(fiche)
    DIAGNOSTIC.clear()
    DIAGNOSTIC.update(res)
    return res


def _alias_territoire(value) -> set[str]:
    brut = _clean(value)
    if not brut:
        return set()
    sans_parentheses = re.sub(r"\([^)]*\)", " ", brut)
    alias = {_norm_txt(brut), _norm_txt(sans_parentheses)}
    prefixes = (
        "province de ", "province du ", "province d'", "province d’",
        "region de ", "departement de la ", "departement du ",
        "departement des ", "departement de l'", "departement d'",
        "departement d’",
    )
    for candidat in (brut, sans_parentheses):
        normalise = _norm_txt(candidat)
        for prefixe in prefixes:
            if normalise.startswith(prefixe):
                alias.add(normalise[len(prefixe):].strip())
    return {valeur for valeur in alias if valeur}


def _label_territoire_table(territoire: dict) -> str:
    nom = _clean(territoire.get("nom"))
    type_brut = _clean(territoire.get("type"))
    type_normalise = _norm_txt(type_brut)
    if not type_brut or type_normalise == "/":
        label = nom
    else:
        types = {"region": "Région", "région": "Région", "länder": "Land"}
        type_label = types.get(type_normalise, type_brut)
        type_label = type_label[:1].upper() + type_label[1:]
        preposition = _clean(territoire.get("preposition")) or _preposition_territoire(
            nom, type_brut,
        )
        jointure = (
            f"{preposition}{nom}"
            if preposition.endswith(("'", "’")) else f"{preposition} {nom}"
        )
        label = f"{type_label} {jointure}"
    wikicode = _clean(territoire.get("wikicode"))
    correspondance = _LIEN_WIKI.search(wikicode)
    if not correspondance:
        return label
    cible = correspondance.group(1).strip()
    suffixe = wikicode[correspondance.end():].strip()
    lien = f"[[{cible}|{label}]]"
    return f"{lien} {suffixe}" if suffixe else lien


def _texte_lieu_table(lieu: dict, gras: bool) -> str:
    texte = _clean(lieu.get("wikicode"))
    if not texte:
        page = _clean(lieu.get("page"))
        texte = f"[[{page}]]" if page else _clean(
            lieu.get("ville") or lieu.get("lieu_passage") or "Lieu sans nom",
        )
    return f"'''{texte}'''" if gras else texte


def _texte_km_table(km: float, gras: bool) -> str:
    texte = fr(float(km))
    return f"'''{texte}'''" if gras else texte


def tableau_parcours(fiche: dict) -> str:
    lieux = sorted(fiche.get("lieux", []), key=lambda lieu: lieu["km"])
    if not lieux:
        return ""
    index = {}
    for territoire in fiche.get("territoires", []):
        for alias in _alias_territoire(territoire.get("nom")):
            index.setdefault(alias, territoire)
    groupes = {}
    non_reconnus = set()
    for position, lieu in enumerate(lieux):
        brut = _clean(lieu.get("departement"))
        correspondance = None
        for alias in sorted(_alias_territoire(brut)):
            if alias in index:
                correspondance = index[alias]
                break
        nom_groupe = (
            _clean(correspondance.get("nom")) if correspondance
            else brut or "Territoire non renseigné"
        )
        if nom_groupe not in groupes:
            groupes[nom_groupe] = {
                "territoire": correspondance,
                "nom": nom_groupe,
                "lieux": [],
            }
        groupes[nom_groupe]["lieux"].append((position, lieu))
        if correspondance is None:
            non_reconnus.add(nom_groupe)
    position_etape = fiche.get("position_etape")
    if position_etape == 0:
        titre = "Détail du parcours du prologue"
    elif position_etape is not None:
        ordinal = "1re" if position_etape == 1 else f"{position_etape}e"
        titre = "Détail du parcours de la {{" + ordinal + "}} étape"
    else:
        titre = "Détail du parcours de l'étape"
    reference = (
        f'<ref name="{NOM_REFERENCE_PARCOURS}" />'
        if fiche.get("reference_parcours") else ""
    )
    lignes = [
        '{| class="wikitable" style="line-height:1.3; font-size:90%;"',
        f"|+{titre}{reference}",
        "! Territoire !! Lieu !! km",
    ]
    for groupe in groupes.values():
        territoire = groupe["territoire"]
        label = _label_territoire_table(territoire) if territoire else groupe["nom"]
        textes_lieux = []
        textes_km = []
        for position, lieu in groupe["lieux"]:
            gras = position in (0, len(lieux) - 1)
            textes_lieux.append(_texte_lieu_table(lieu, gras))
            textes_km.append(_texte_km_table(lieu["km"], gras))
        lignes.extend([
            "|-",
            f"| '''{label}'''",
            "| " + "<br>".join(textes_lieux),
            '| align="right" | ' + "<br>".join(textes_km),
        ])
    lignes.append("|}")
    if non_reconnus:
        _warn(
            "Territoires non reconnus dans le tableau du parcours : "
            + ", ".join(sorted(non_reconnus))
            + " ; libellé brut conservé sans lien."
        )
    return "\n".join(lignes)


def section_parcours(parcours: dict) -> str:
    texte = parcours["texte_detaille"]
    if parcours["raison_sans_gpx"]:
        texte = (texte + "\n\n" if texte else "") + (
            f"<!-- Profil du parcours non analysé : {parcours['raison_sans_gpx']}. -->")
    for alerte in parcours.get("alertes", []):
        texte = (texte + "\n\n" if texte else "") + f"<!-- Alerte parcours : {alerte} -->"
    tableau = parcours.get("tableau_parcours", "")
    if tableau:
        texte = (texte + "\n\n" if texte else "") + tableau
    return f"== Parcours de l'étape ==\n{texte}"


# ==========================================================================
# PROGRAMME PRINCIPAL
# ==========================================================================

def generer_section_parcours(df_etapes, df_lieux, id_etape: str, gpx_override=None,
                             df_territoires=None) -> str:
    """Wikicode de la section « Parcours de l'étape » pour un id d'étape."""
    id_etape = normalize_id(id_etape)
    row = get_stage_row(df_etapes, id_etape)
    parcours = preparer_parcours(row, df_etapes, df_lieux, id_etape, gpx_override, df_territoires)
    return section_parcours(parcours)


def type_pour_base(diagnostic: dict) -> tuple:
    if any("type d'étape non reconnu" in alerte for alerte in diagnostic.get("alertes", [])):
        return diagnostic.get("typologie_gpx"), "analyse GPX"
    return diagnostic.get("typologie"), diagnostic.get("source_type")


def afficher_valeurs_pour_la_base() -> None:
    """Valeurs qui alimenteront la courte phrase du 2e paragraphe de l'introduction."""
    d = DIAGNOSTIC
    if not d:
        return
    print("--- Valeurs pour la phrase du parcours (2e paragraphe de l'introduction) ---")
    print(f"GPX analysé : {d.get('gpx') or 'aucun'}")
    type_diagnostic, source_type = type_pour_base(d)
    lignes = [("{{type.etape}}", type_diagnostic, source_type)]
    for cle in ("caracteristique.profil", "caracteristique.relief", "caracteristique.route",
                "caracteristique.arrivee"):
        lignes.append(("{{" + cle + "}}", d["fragments"].get(cle), d["sources"].get(cle)))
    for nom, valeur, source in lignes:
        marque = "  -> à reporter dans la base" if source == "analyse GPX" else ""
        print(f"{nom} : {valeur or '(vide)'}  [{source}]{marque}")
    if d.get("description_synthetique"):
        print(f"=> {d['description_synthetique']}")
    if d.get("motifs"):
        print("Motifs du classement GPX :")
        for m in d["motifs"]:
            print(f"  · {m}")
    recalage = d.get("recalage")
    if recalage:
        methode = "ancres géographiques" if recalage.get("methode") == "ancres_geographiees" else recalage.get("methode")
        print("--- Recalage des kilométrages ---")
        print(f"Méthode : {methode} ; ancres intérieures : {recalage.get('nb_ancres_interieures', 0)}")
        distance_gpx = recalage.get("distance_gpx_km")
        distance_officielle = recalage.get("distance_officielle_km")
        texte_gpx = f"{fr(distance_gpx)}{NBSP}km" if distance_gpx is not None else "inconnue"
        texte_officiel = f"{fr(distance_officielle)}{NBSP}km" if distance_officielle is not None else "inconnue"
        print(f"Distance GPX : {texte_gpx} ; distance officielle : {texte_officiel}")
