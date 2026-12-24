# Architecture

```mermaid
flowchart LR
  subgraph Utilisateurs
    RM[RM / Head / DG]:::u
    OPS[Opérations maker-checker]:::u
    CI[Contrôle interne / Audit]:::u
  end
  RM -->|mémos, PDF, renouvellements| WEB
  OPS -->|saisie / vérification| WEB
  CI -->|import extraction, exports| WEB
  WEB[Interface web FastAPI + Jinja2] --> SVC
  API[API REST /api] --> SVC
  subgraph SVC[Services métier]
    REF[Référentiel]
    WF[Workflow renouvellement]
    AL[Alertes J-90/60/30, escalade J-15]
    RC[Rapprochement Flexcube]
    KPI[Tableau de bord]
  end
  SCH[(Planificateur quotidien)] --> AL
  SVC --> DB[(PostgreSQL / SQLite)]
  SVC --> FS[(PDF signés)]
  AL --> SMTP[[SMTP + boîte d'envoi]]
  FX[(Extraction maintenances Flexcube CSV/XLSX)] --> RC
  RC --> XLS[[Exports Excel : exceptions, retour CG]]
  classDef u fill:#eef5f7,stroke:#0a4f73
```

## Modèle de données

| Table | Contenu |
|---|---|
| `clients`, `accounts` | Client par CUST et l'ensemble de ses comptes (une condition sans compte précis vaut pour tous les comptes du CUST) |
| `memos` | Support approuvé : référence, type, dates d'approbation, d'effet et d'échéance, approbateurs, statut, PDF, engagement de domiciliation, lien vers le mémo précédent |
| `conditions` | Rubrique, valeur accordée, compte éventuel, assiette annuelle (pour chiffrer le manque à gagner) |
| `products` | Catalogue des rubriques, conditions générales et codes Flexcube (UDE ou règle de transfert) |
| `alerts`, `notifications` | Alertes émises (une par palier et par mémo), boîte d'envoi |
| `renewals` | Demandes de renouvellement et leur statut ; les conditions proposées sont stockées en JSON |
| `maintenance_imports`, `maintenance_lines` | Résultats de chaque rapprochement |
| `domiciliation_checks` | Mesures du taux de domiciliation (CA, encaissements confiés) |
| `audit_log` | Piste d'audit |

## Cycle de vie d'un mémo

```mermaid
stateDiagram-v2
  [*] --> EN_VIGUEUR: enregistrement + PDF
  EN_VIGUEUR --> RENOUVELE: renouvellement clôturé (checker)
  EN_VIGUEUR --> ECHU: échéance dépassée sans renouvellement
  ECHU --> RENOUVELE: renouvellement tardif clôturé
  EN_VIGUEUR --> ANNULE: annulation (Head / Contrôle)
  BROUILLON --> EN_VIGUEUR: maintenance vérifiée
```

## Règles de rapprochement

1. Ne garder, par compte et par code, que la maintenance la plus récente (date d'effet).
2. Associer le code Flexcube à une rubrique du catalogue (`LBOS_FRSYS` et `RTGS_COMM` selon la devise et le format de la valeur).
3. Si la valeur est égale à la condition générale, le statut est `CONDITIONS_GENERALES`.
4. S'il existe un mémo en vigueur pour la rubrique : `CONFORME` si la valeur est identique, `NON_CONFORME` sinon.
5. Si un mémo existe mais qu'il est échu ou annulé : `MEMO_EXPIRE`.
6. Si aucun mémo n'existe : `SANS_SUPPORT`.
7. Manque à gagner annuel : (valeur attendue − valeur maintenue) × assiette (÷ 100 pour un taux).
