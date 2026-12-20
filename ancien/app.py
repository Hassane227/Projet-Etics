import streamlit as st, pandas as pd

st.set_page_config(page_title="Détection Greenwashing", layout="wide")
st.title("🌱 Détection de Greenwashing dans les rapports RSE")

df = pd.read_csv("detection.csv")

col1, col2, col3 = st.columns(3)
col1.metric("Paragraphes analysés", len(df))
col2.metric("Paragraphes suspects", int(df["toxique"].sum()))
col3.metric("Score moyen", round(df["score"].mean(), 2))

st.subheader("🚨 Passages suspects")
suspects = df[df["toxique"] == True].sort_values("score", ascending=False)
for _, row in suspects.iterrows():
    with st.expander(f"{row['entreprise']} — page {row['page']} (score {row['score']})"):
        st.write(row["paragraphe"])
        st.caption(f"Justification : {row['justification']}")