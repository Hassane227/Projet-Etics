"""Page « Données extraites » : le livrable 1 (dataset RSE), avec la preuve de chaque valeur."""
import pandas as pd
import streamlit as st

from champs import GROUPES, ORDRE_COLONNES
from config import DOSSIER_DATA
from interface.donnees import (CHAMPS_NUMERIQUES, LIBELLES_STATUT, choisir_document, dataset, etat_vide,
                               extractions, libelle_champ, nombre_fr)

st.title("Données extraites")
st.caption("Le dataset structuré construit à partir des rapports. Seules les valeurs dont la citation a été "
           "retrouvée dans le rapport (vérifiées, approchées ou corrigées) y figurent.")

ds = dataset()
if ds.empty:
    etat_vide("Aucune donnée extraite pour l'instant.", "interface/ajout.py", "Ajouter un rapport",
              ":material/upload_file:")
    st.stop()

# --- Fiche comparative : une ligne par donnée, une colonne par rapport (lisible même sur petit écran) ---------
def afficher_valeur(champ: str, valeur) -> str:
    if valeur is None or (isinstance(valeur, float) and pd.isna(valeur)) or valeur == "":
        return "—"
    if champ in CHAMPS_NUMERIQUES:
        return nombre_fr(valeur)
    if champ == "report_year":
        return str(int(float(valeur)))
    return str(valeur)


colonnes = {f"{r.company_name or 'Rapport'} {afficher_valeur('report_year', r.report_year)}": r
            for r in ds.itertuples()}
fiche = pd.DataFrame({nom: [afficher_valeur(c, getattr(r, c)) for c in ORDRE_COLONNES]
                      for nom, r in colonnes.items()},
                     index=[libelle_champ(c) for c in ORDRE_COLONNES])
st.dataframe(fiche, width="stretch", height=min(38 * (len(fiche) + 1), 720),
             column_config={"_index": st.column_config.TextColumn("Donnée", width="medium")})

c1, c2, _ = st.columns([1, 1, 3])
for col, nom, mime in ((c1, "dataset_rse.csv", "text/csv"), (c2, "dataset_rse.json", "application/json")):
    chemin = DOSSIER_DATA / nom
    if chemin.exists():
        col.download_button(f"Télécharger {nom.split('.')[-1].upper()}", chemin.read_bytes(),
                            file_name=nom, mime=mime, width="stretch", icon=":material/download:")
st.caption("Les fichiers téléchargés gardent les noms de colonnes du cahier des charges (company_name, "
           "scope_1_emissions…) et des nombres sans mise en forme, pour être réutilisables.")

# --- Provenance ------------------------------------------------------------------
st.divider()
st.subheader("Provenance des valeurs")
doc_id = choisir_document("doc_dataset")
if doc_id is None:
    st.stop()
ext = extractions(doc_id)
if ext.empty:
    st.info("Aucune extraction pour ce rapport.", icon=":material/info:")
    st.stop()

statuts = ext.statut.value_counts()
c = st.columns(4)
c[0].metric("Vérifiées", int(statuts.get("verifie", 0) + statuts.get("approche", 0)))
c[1].metric("Corrigées", int(statuts.get("corrige", 0)),
            help="Valeur corrigée par un contrôle de cohérence (unité, devise, colonne d'année).")
c[2].metric("Rejetées", int(statuts.get("non_verifie", 0) + statuts.get("invalide", 0)),
            help="Citation introuvable dans le rapport ou format invalide : exclues du dataset.")
c[3].metric("Absentes du rapport", int(statuts.get("absent", 0)))

GROUPES_AFFICHAGE = {
    "identite": ("Identité", ":material/badge:"), "effectifs": ("Effectifs", ":material/groups:"),
    "finances": ("Finances", ":material/euro:"), "emissions": ("Émissions de gaz à effet de serre", ":material/co2:"),
    "objectifs": ("Objectifs climat", ":material/flag:"), "politique": ("Politique RSE", ":material/policy:"),
    "certifications": ("Certifications", ":material/workspace_premium:"),
}
unites = {nom: unite for g in GROUPES.values() for nom, (_, unite, _) in g["champs"].items()}
for groupe in GROUPES:
    lignes = ext[ext.groupe == groupe]
    if lignes.empty:
        continue
    titre, icone = GROUPES_AFFICHAGE.get(groupe, (groupe.capitalize(), ":material/folder:"))
    with st.expander(titre, expanded=groupe in ("emissions", "finances"), icon=icone):
        st.dataframe(
            lignes.assign(
                Donnée=lignes.champ.map(libelle_champ),
                Valeur=[(nombre_fr(v) + (f" {unites.get(c)}" if unites.get(c) else "")
                         if c in CHAMPS_NUMERIQUES else str(v)) if isinstance(v, str) and v else "—"
                        for c, v in zip(lignes.champ, lignes.valeur)],
                Brut=[f"{b} {u}".strip() if b else "" for b, u in zip(lignes.valeur_brute.fillna(""),
                                                                     lignes.unite.fillna(""))],
                Statut=lignes.statut.map(LIBELLES_STATUT),
            )[["Donnée", "Valeur", "Brut", "Statut", "page", "citation"]].fillna({"citation": "—"}),
            hide_index=True, width="stretch",
            column_config={
                "Brut": "Tel qu'écrit dans le rapport",
                "page": st.column_config.NumberColumn("Page", format="%d"),
                "citation": st.column_config.TextColumn("Citation (preuve)", width="large"),
            })
