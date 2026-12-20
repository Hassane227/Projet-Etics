import fitz, pandas as pd, os, re

data = []
for fichier in os.listdir("pdf"):
    if fichier.endswith(".pdf"):
        doc = fitz.open(f"pdf/{fichier}")
        for page_num, page in enumerate(doc):
            texte = page.get_text()
            paragraphes = re.split(r'\n\s*\n', texte)
            for para in paragraphes:
                if len(para.strip()) > 80:
                    data.append({
                        "entreprise": fichier.split("_")[0],
                        "annee": "2023",
                        "page": page_num + 1,
                        "paragraphe": para.strip().replace("\n", " "),
                        "fichier_source": fichier
                    })

df = pd.DataFrame(data)
df.to_csv("extraction.csv", index=False)
print(f"{len(df)} paragraphes extraits")