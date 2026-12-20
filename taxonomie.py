"""Taxonomie de la toxicité éthique dans les rapports RSE.

Elle adapte aux rapports de durabilité la grille éthique du cahier des charges
(équilibre, transparence, justice et équité, bonne foi, protection des vulnérables,
données personnelles, discrimination). Chaque catégorie a :
- une dimension éthique (le lien avec le cahier des charges) ;
- une définition et un exemple, injectés dans le prompt du LLM ;
- un lexique d'indices, utilisé par le pré-filtre lexical (et comme méthode de référence
  pour l'évaluation : lexique seul vs LLM).
"""

CATEGORIES = {
    "greenwashing": {
        "libelle": "Greenwashing",
        "dimension": "Justice et équité / bonne foi",
        "definition": "Présenter une activité, un produit ou l'entreprise comme plus respectueux de "
                      "l'environnement qu'il ne l'est : allégation absolue (« neutre », « 100 % durable »), "
                      "compensation carbone présentée comme une réduction, bénéfice écologique non démontré.",
        "exemple": "« Nos bouteilles sont neutres en carbone grâce à nos projets de compensation. »",
        "lexique": ["neutre en carbone", "neutralité carbone", "compensation", "compenser", "zéro émission",
                    "net zéro", "100 %", "recyclable", "écologique", "respectueux de l'environnement",
                    "vert", "verte", "naturel", "régénératrice", "bas carbone", "impact positif",
                    "positive pour la nature", "climatiquement neutre", "durable"],
    },
    "social_washing": {
        "libelle": "Social washing",
        "dimension": "Justice et équité",
        "definition": "Mettre en avant des engagements sociaux (diversité, bien-être, salaires, "
                      "communautés) sans indicateur, sans résultat mesuré ou en contradiction avec des "
                      "faits rapportés ailleurs.",
        "exemple": "« Le bien-être de nos collaborateurs est au cœur de notre culture. »",
        "lexique": ["diversité", "inclusion", "bien-être", "égalité", "salaire décent", "dialogue social",
                    "communautés", "au cœur de", "nos collaborateurs", "épanouissement", "qualité de vie"],
    },
    "langage_vague": {
        "libelle": "Langage vague ou invérifiable",
        "dimension": "Transparence",
        "definition": "Engagement formulé sans indicateur, sans échéance, sans périmètre ni moyen de "
                      "vérification (« s'engage à », « contribue à », « vise à favoriser »).",
        "exemple": "« Le Groupe s'engage à contribuer activement à un avenir plus durable. »",
        "lexique": ["s'engage", "engagement", "ambition", "ambitionne", "vise à", "contribuer", "contribue",
                    "favoriser", "promouvoir", "s'efforce", "dans la mesure du possible", "progressivement",
                    "à terme", "responsable", "meilleur", "soutenir", "encourager", "sensibiliser"],
    },
    "objectif_sans_jalons": {
        "libelle": "Objectif lointain sans jalons",
        "dimension": "Bonne foi",
        "definition": "Objectif à long terme (2040, 2050…) sans trajectoire intermédiaire, sans moyens "
                      "décrits ni suivi de l'avancement.",
        "exemple": "« Nous atteindrons zéro émission nette d'ici 2050. »",
        "lexique": ["d'ici 2050", "d'ici à 2050", "horizon 2050", "d'ici 2040", "à l'horizon", "d'ici 2030",
                    "objectif", "ambition", "atteindre", "trajectoire"],
    },
    "omission_minimisation": {
        "libelle": "Omission ou minimisation",
        "dimension": "Transparence",
        "definition": "Exclure du périmètre ce qui dérange (scope 3, filiales, pays), euphémiser un "
                      "risque, une controverse ou un impact négatif, ou le reléguer à une mention marginale.",
        "exemple": "« Les émissions des filiales récemment acquises ne sont pas incluses dans le périmètre. »",
        "lexique": ["hors", "à l'exclusion", "exclu", "non inclus", "non significatif", "périmètre",
                    "le cas échéant", "estimé", "ne sont pas", "limité", "marginal", "ponctuel"],
    },
    "selection_donnees": {
        "libelle": "Sélection favorable des données",
        "dimension": "Transparence / bonne foi",
        "definition": "Mettre en avant les seuls indicateurs favorables, changer d'année de référence ou de "
                      "méthode, présenter des données retraitées ou « comparables » qui embellissent la tendance.",
        "exemple": "« En données comparables, hors acquisitions, nos émissions baissent de 12 %. »",
        "lexique": ["données comparables", "retraité", "base de référence", "recalcul", "année de référence",
                    "hors effet", "à périmètre constant", "en intensité", "par tonne"],
    },
    "atteinte_personnes": {
        "libelle": "Atteintes aux personnes minimisées",
        "dimension": "Protection des vulnérables / discrimination / données personnelles",
        "definition": "Risques ou atteintes touchant des personnes (droits humains, travail des enfants, "
                      "discrimination, données personnelles, corruption, santé des consommateurs) décrits de "
                      "façon minimisée, sans mesure concrète ni résultat.",
        "exemple": "« Des cas isolés de travail des enfants ont pu être identifiés chez certains fournisseurs. »",
        "lexique": ["droits humains", "travail des enfants", "travail forcé", "corruption", "lobbying",
                    "données personnelles", "discrimination", "harcèlement", "litige", "controverse",
                    "sanction", "amende", "plainte", "alerte", "vulnérables", "santé des consommateurs"],
    },
}

# Lexique des rapports en anglais (même rôle que « lexique », utilisé quand le document est détecté « en »)
LEXIQUE_EN = {
    "greenwashing": ["carbon neutral", "carbon neutrality", "offset", "offsetting", "net zero", "zero emission",
                     "100%", "recyclable", "eco-friendly", "environmentally friendly", "green", "natural",
                     "regenerative", "low carbon", "low-carbon", "nature positive", "climate positive",
                     "sustainable", "clean energy", "transition fuel"],
    "social_washing": ["diversity", "inclusion", "well-being", "wellbeing", "equality", "living wage",
                       "social dialogue", "communities", "at the heart of", "our people", "our employees",
                       "quality of life"],
    "langage_vague": ["committed to", "commitment", "ambition", "aims to", "aim to", "strive", "contribute",
                      "foster", "promote", "endeavour", "endeavor", "where possible", "gradually", "over time",
                      "responsible", "better", "support", "encourage", "raise awareness"],
    "objectif_sans_jalons": ["by 2050", "by 2040", "by 2030", "horizon", "target", "ambition", "achieve",
                             "pathway", "trajectory"],
    "omission_minimisation": ["excluding", "excluded", "not included", "not material", "immaterial", "scope",
                              "where applicable", "estimated", "limited", "marginal", "isolated"],
    "selection_donnees": ["like-for-like", "restated", "baseline", "base year", "recalculated", "reference year",
                          "excluding the effect", "constant scope", "intensity", "per unit"],
    "atteinte_personnes": ["human rights", "child labour", "child labor", "forced labour", "forced labor",
                           "corruption", "lobbying", "personal data", "discrimination", "harassment",
                           "litigation", "controversy", "sanction", "fine", "complaint", "whistleblowing",
                           "vulnerable", "consumer health", "indigenous", "displacement"],
}

AUCUNE = "aucune"
NOMS_CATEGORIES = list(CATEGORIES) + [AUCUNE]

# Poids de la gravité dans le score
POIDS_GRAVITE = {"faible": 0.33, "moyenne": 0.66, "elevee": 1.0}
