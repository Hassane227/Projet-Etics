import pandas as pd
import requests, json

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "gemma3:4b"

# Pré-filtre : ne garde que les paragraphes suspects
mots_suspects = [
    "neutre en carbone", "100% durable", "leader", "responsable",
    "objectif 2030", "vert", "éthique", "durable", "engagement"
]

df = pd.read_csv("extraction.csv")
masque = df["paragraphe"].str.lower().str.contains("|".join(mots_suspects), na=False)
df_filtre = df[masque].head(30)
print(f"{len(df_filtre)} paragraphes à analyser")

def detecter(paragraphe):
    prompt = f"""Tu es un expert en analyse RSE. Analyse ce paragraphe et dis s'il contient du greenwashing.
Réponds STRICTEMENT en JSON avec :
- "toxique": true ou false
- "score": nombre entre 0 et 1
- "categorie": "greenwashing" ou "aucune"
- "justification": une phrase courte

Paragraphe :
\"\"\"{paragraphe}\"\"\"
"""
    try:
        r = requests.post(OLLAMA_URL, json={
            "model": MODEL,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2}
        }, timeout=180)
        return json.loads(r.json()["response"])
    except Exception as e:
        return {"toxique": False, "score": 0, "categorie": "erreur", "justification": str(e)}

resultats = []
for i, row in df_filtre.iterrows():
    res = detecter(row["paragraphe"])
    resultats.append({
        **row.to_dict(),
        "toxique": res.get("toxique", False),
        "score": res.get("score", 0),
        "categorie": res.get("categorie", ""),
        "justification": res.get("justification", "")
    })
    print(f"[{len(resultats)}/{len(df_filtre)}] {res.get('toxique')} - {row['entreprise']} p{row['page']}")

pd.DataFrame(resultats).to_csv("detection.csv", index=False)
print("✅ detection.csv généré")