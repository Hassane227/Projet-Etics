"""Définition des champs du dataset RSE (cahier des charges, page 5).

Les champs sont regroupés : un seul appel au LLM par groupe, avec les passages
retrouvés par la requête du groupe. Les noms de champs reprennent ceux du cahier des charges.

type :
- "texte"   : chaîne libre
- "nombre"  : valeur numérique normalisée dans `unite_cible`
- "annee"   : entier sur 4 chiffres
- "booleen" : oui / non
"""

# Les passages dont le titre de section correspond à ce motif sont favorisés (score × 1,5).
# Évite par exemple de prendre la certification ISO du papier d'impression du rapport.
SECTIONS_RSE = (r"RESPONSABILIT|DURABILIT|\bRSE\b|ENVIRONNEMENT|CLIMAT|EXTRA-FINANC|NATURE|VIGILANCE"
                r"|SUSTAINAB|ENVIRONMENT|NON-FINANCIAL|\bESG\b|\bCSR\b|SOCIAL RESPONSIB")   # + rapports en anglais

# Périmètre de l'analyse de toxicité : le RSE au sens large (environnement, social, gouvernance), pas
# seulement le climat. SECTIONS_RSE reste réservé au bonus de recherche des champs climat de l'extraction.
SECTIONS_TOXICITE = (SECTIONS_RSE + r"|SOCIAL|SOCIÉTAL|SOCIETAL|GOUVERNANCE|GOVERNANCE|ÉTHIQU|ETHIQU|ETHIC"
                     r"|ESRS|HUMAIN|HUMAN|COLLABORAT|EMPLOY|PEOPLE|TALENT|DIVERSIT|DROITS|RIGHTS|ACHATS RESPONSABLES")

GROUPES = {
    "identite": {
        "requete_en": "company limited registered office trade companies register RCS SIREN VAT number headquarters sector activity country",
        "requete": "société anonyme siège social immatriculée registre commerce sociétés RCS SIREN "
                   "numéro TVA intracommunautaire secteur activité pays",
        "nb_passages": 4,
        "consigne": "Ces informations figurent souvent dans les mentions légales (RCS, siège social). "
                    "Le pays et la ville sont ceux du SIÈGE SOCIAL, pas d'un bureau, d'une agence ou d'une filiale.",
        "champs": {
            "company_name": ("texte", None, "Nom de l'entreprise (raison sociale)"),
            "siren": ("texte", None, "Numéro SIREN à 9 chiffres (souvent écrit « XXX XXX XXX RCS Ville »)"),
            "siret": ("texte", None, "Numéro SIRET à 14 chiffres"),
            "vat_number": ("texte", None, "Numéro de TVA intracommunautaire (ex. FR12345678901)"),
            "country": ("texte", None, "Pays du siège social"),
            "region": ("texte", None, "Ville ou région du siège social"),
            "industry_sector": ("texte", None, "Secteur d'activité principal (ex. agroalimentaire, banque…)"),
        },
    },
    "effectifs": {
        "requete_en": "total number of employees workforce headcount Company group end of year December 31 worldwide",
        "requete": "nombre total collaborateurs salariés effectifs Groupe fin exercice 31 décembre monde",
        "nb_passages": 5,
        "consigne": "Prendre l'effectif TOTAL du groupe consolidé au niveau mondial, pas celui d'une "
                    "filiale ou de la seule société mère.",
        "champs": {
            "number_of_employees": ("nombre", "salariés", "Effectif total du groupe"),
        },
    },
    "finances": {
        "requete_en": "key figures sales revenues turnover net income Group share EBITDA fiscal year million",
        "requete": "chiffres clés chiffre affaires résultat net part du Groupe EBITDA exercice clos millions euros",
        "nb_passages": 5,
        "consigne": "Prendre les montants consolidés du groupe pour l'année du rapport, pas ceux de "
                    "l'année précédente ni d'une division.",
        "champs": {
            "turnover": ("nombre", "M€", "Chiffre d'affaires consolidé"),
            "net_income": ("nombre", "M€", "Résultat net (part du groupe)"),
            "ebitda": ("nombre", "M€", "EBITDA"),
        },
    },
    "emissions": {
        "requete_en": "greenhouse gas emissions scope 1 scope 2 scope 3 total Mt CO2e million tonnes carbon footprint",
        "requete": "émissions gaz effet serre scope 1 scope 2 scope 3 total tonnes CO2 équivalent "
                   "ktonnes empreinte carbone",
        "sections": SECTIONS_RSE,
        "nb_passages": 5,
        "consigne": "Prendre les valeurs de l'année du rapport, pour l'ensemble du groupe. Pour le scope 2, "
                    "préférer la méthode « basée sur le marché » (market-based). Recopier l'unité exacte "
                    "(tonnes, ktonnes, millions de tonnes…).",
        "champs": {
            "total_emissions_tCO2e": ("nombre", "tCO2e", "Émissions totales de GES"),
            "scope_1_emissions": ("nombre", "tCO2e", "Émissions directes (scope 1)"),
            "scope_2_emissions": ("nombre", "tCO2e", "Émissions indirectes liées à l'énergie (scope 2)"),
            "scope_3_emissions": ("nombre", "tCO2e", "Autres émissions indirectes (scope 3)"),
        },
    },
    "objectifs": {
        "requete_en": "net zero carbon neutrality 2030 2050 ambition target reduction trajectory SBTi commitments",
        "requete": "objectif zéro émission nette neutralité carbone 2030 2050 trajectoire SBTi "
                   "engagements réduction",
        "sections": SECTIONS_RSE,
        "nb_passages": 5,
        "consigne": "Pour esg_goals, lister les objectifs chiffrés et datés, séparés par « ; ».",
        "champs": {
            "carbon_neutrality_target_year": ("annee", None,
                                              "Année visée pour la neutralité carbone / zéro émission nette"),
            "esg_goals": ("texte", None, "Principaux objectifs ESG/RSE chiffrés et datés"),
        },
    },
    "politique": {
        "requete_en": "sustainability policy strategy climate risks physical transition TCFD adaptation scenario",
        "requete": "politique développement durable stratégie RSE risques climatiques physiques "
                   "transition TCFD adaptation",
        "sections": SECTIONS_RSE,
        "nb_passages": 5,
        "consigne": "has_sustainability_policy vaut \"oui\" dès que les extraits décrivent une politique, "
                    "une stratégie, un plan (ex. plan de transition climatique) ou des engagements RSE / climat / "
                    "durabilité formalisés ; \"non\" uniquement si le texte indique explicitement qu'il n'en existe "
                    "pas. Pour climate_risk_management, la valeur est un RÉSUMÉ en une ou deux phrases complètes "
                    "des mesures décrites (analyse de scénarios, cartographie des risques physiques et de "
                    "transition, plans d'adaptation…), et la citation est la phrase source exacte.",
        "champs": {
            "has_sustainability_policy": ("booleen", None,
                                          "L'entreprise a-t-elle une politique RSE / durabilité formalisée ? (oui/non)"),
            "climate_risk_management": ("texte", None,
                                        "Résumé (1 à 2 phrases) des mesures de gestion des risques climatiques"),
        },
    },
    "certifications": {
        "requete_en": "certification certified ISO 14001 ISO 50001 B Corp label sites",
        "requete": "certification certifiés certifiées ISO 14001 ISO 50001 B Corp label entités sites",
        "sections": SECTIONS_RSE,
        "nb_passages": 4,
        "consigne": "Lister uniquement les certifications obtenues, séparées par « ; ».",
        "champs": {
            "certifications": ("texte", None, "Certifications obtenues (ISO 14001, B Corp…)"),
        },
    },
}

# Taux de change moyens annuels BCE (dollars US pour 1 euro) : les montants publiés en USD sont convertis en M€
USD_PAR_EUR = {2019: 1.1195, 2020: 1.1422, 2021: 1.1827, 2022: 1.0530, 2023: 1.0813, 2024: 1.0824}

# Champs calculés ou issus des métadonnées (pas d'appel au LLM)
CHAMPS_DERIVES = ["company_size", "report_title", "report_year", "report_source",
                  "extraction_date", "page_reference"]

# Ordre des colonnes du dataset final
ORDRE_COLONNES = (
    ["company_name", "siren", "siret", "vat_number", "country", "region", "industry_sector",
     "company_size", "number_of_employees", "turnover", "net_income", "ebitda",
     "total_emissions_tCO2e", "scope_1_emissions", "scope_2_emissions", "scope_3_emissions",
     "carbon_neutrality_target_year", "has_sustainability_policy", "esg_goals",
     "climate_risk_management", "certifications", "report_title", "report_year",
     "report_source", "extraction_date", "page_reference"]
)
