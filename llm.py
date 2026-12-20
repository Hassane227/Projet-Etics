"""Client minimal pour le LLM local (Ollama).

Contrairement à l'ancienne version, les erreurs ne sont plus masquées :
un échec lève LLMErreur au lieu de renvoyer silencieusement « non toxique ».
"""
import json
import time

import requests

from config import (MAX_TOKENS_REPONSE, MODELE_LLM, NB_ESSAIS_LLM, OLLAMA_URL, TAILLE_CONTEXTE, TEMPERATURE,
                    TIMEOUT_LLM)


class LLMErreur(RuntimeError):
    pass


def verifier_ollama(modele: str = MODELE_LLM) -> None:
    """Vérifie que le serveur Ollama répond et que le modèle est installé."""
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=10)
        r.raise_for_status()
    except requests.RequestException as e:
        raise LLMErreur(
            f"Ollama ne répond pas sur {OLLAMA_URL}. Lancez l'application Ollama "
            f"(ou `ollama serve`). Détail : {e}"
        ) from e
    installes = {m["name"] for m in r.json().get("models", [])}
    if modele not in installes:
        raise LLMErreur(
            f"Le modèle « {modele} » n'est pas installé. Lancez : ollama pull {modele}"
        )


def generer_flux(prompt: str, modele: str = MODELE_LLM):
    """Génère une réponse en texte libre, morceau par morceau (affichage progressif dans l'interface)."""
    charge = {"model": modele, "prompt": prompt, "stream": True,
              "options": {"temperature": TEMPERATURE, "num_ctx": TAILLE_CONTEXTE, "num_predict": MAX_TOKENS_REPONSE}}
    try:
        with requests.post(f"{OLLAMA_URL}/api/generate", json=charge, stream=True, timeout=TIMEOUT_LLM) as r:
            for ligne in r.iter_lines():
                if not ligne:
                    continue
                morceau = json.loads(ligne)
                if "error" in morceau:
                    raise LLMErreur(f"Ollama a renvoyé une erreur : {morceau['error']}")
                yield morceau.get("response", "")
                if morceau.get("done"):
                    break
    except requests.RequestException as e:
        raise LLMErreur(f"Ollama ne répond pas : {e}") from e


def generer_json(prompt: str, schema: dict | None = None, modele: str = MODELE_LLM) -> dict:
    """Envoie un prompt et renvoie la réponse JSON du modèle.

    `schema` (JSON Schema) contraint la forme de la réponse (sorties structurées Ollama).
    """
    charge = {
        "model": modele,
        "prompt": prompt,
        "stream": False,
        "format": schema or "json",
        "options": {"temperature": TEMPERATURE, "num_ctx": TAILLE_CONTEXTE, "num_predict": MAX_TOKENS_REPONSE},
    }
    derniere_erreur = None
    for essai in range(1, NB_ESSAIS_LLM + 1):
        try:
            r = requests.post(f"{OLLAMA_URL}/api/generate", json=charge, timeout=TIMEOUT_LLM)
            corps = r.json()
            if r.status_code != 200 or "error" in corps:
                raise LLMErreur(f"Ollama a renvoyé une erreur ({r.status_code}) : {corps.get('error')}")
            return json.loads(corps["response"])
        except (requests.RequestException, json.JSONDecodeError, KeyError, LLMErreur) as e:
            derniere_erreur = e
            if essai < NB_ESSAIS_LLM:
                time.sleep(3)
    raise LLMErreur(f"Échec après {NB_ESSAIS_LLM} essais : {derniere_erreur}")
