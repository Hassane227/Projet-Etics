"""Recherche de passages pertinents (le « R » de RAG) par BM25.

BM25 est un classement lexical : un passage est pertinent s'il contient les mots
de la requête, en favorisant les mots rares dans le document et en pénalisant
les passages très longs. Il est rapide, sans modèle à télécharger, et adapté au
vocabulaire précis des rapports RSE (« scope 3 », « ISO 14001 », « SIREN »…).
"""
import math
import re
import unicodedata
from collections import Counter

MOTS_VIDES = set("""
au aux avec ce ces dans de des du elle en et eux il je la le les leur lui ma mais me meme mes moi mon
ne nos notre nous on ou par pas pour qu que qui sa se ses son sur ta te tes toi ton tu un une vos votre
vous est sont ete etre a ont avoir fait plus ainsi cette cet afin entre leurs dont tout tous toutes
""".split())


def tokeniser(texte: str) -> list[str]:
    texte = unicodedata.normalize("NFKD", texte.lower())
    texte = "".join(c for c in texte if not unicodedata.combining(c))   # supprime les accents
    return [m for m in re.findall(r"[a-z0-9]+", texte) if m not in MOTS_VIDES and (len(m) > 1 or m.isdigit())]


class IndexBM25:
    def __init__(self, passages: list[dict], k1: float = 1.5, b: float = 0.75):
        """`passages` : liste de dicts contenant au moins la clé « texte »."""
        self.passages = passages
        self.k1, self.b = k1, b
        self.termes = [Counter(tokeniser(p["texte"])) for p in passages]
        self.longueurs = [sum(t.values()) for t in self.termes]
        self.longueur_moy = sum(self.longueurs) / max(len(self.longueurs), 1)
        df = Counter(mot for t in self.termes for mot in t)
        n = len(passages)
        self.idf = {mot: math.log(1 + (n - f + 0.5) / (f + 0.5)) for mot, f in df.items()}

    def score(self, i: int, requete: list[str]) -> float:
        tf, longueur = self.termes[i], self.longueurs[i]
        s = 0.0
        for mot in requete:
            if mot in tf:
                f = tf[mot]
                s += self.idf[mot] * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * longueur / self.longueur_moy))
        return s

    def chercher(self, requete: str, k: int = 5, filtre=None) -> list[dict]:
        """Renvoie les k passages les plus pertinents (avec leur score), après filtre éventuel."""
        mots = tokeniser(requete)
        resultats = []
        for i, p in enumerate(self.passages):
            if filtre and not filtre(p):
                continue
            s = self.score(i, mots)
            if s > 0:
                resultats.append({**p, "score": round(s, 2)})
        resultats.sort(key=lambda r: r["score"], reverse=True)
        return resultats[:k]
