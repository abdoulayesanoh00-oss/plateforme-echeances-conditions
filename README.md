# Plateforme de suivi des échéances des conditions particulières

Application web de bout en bout pour piloter les **conditions particulières de banque** (mémos, offres, ADI) :
le référentiel unique, les alertes d'échéance, le workflow de renouvellement, le rapprochement avec les maintenances Flexcube et le retour automatique aux conditions générales.

Elle répond aux constats de la revue *Revenue & Fees Assurance 2026* :
- des mémos échus sans renouvellement, alors que les conditions préférentielles restent appliquées ;
- des maintenances sans support approuvé ;
- des écarts de saisie entre le taux approuvé et le taux paramétré ;
- des engagements de domiciliation jamais mesurés.

| Objectif GTR | Mise en œuvre dans la plateforme |
|---|---|
| Zéro maintenance sans mémo | Rapprochement Flexcube : statut `SANS_SUPPORT`, PDF signé exigé pour chaque mémo |
| 100 % des mémos renouvelés avant échéance | Alertes J-90 / J-60 / J-30, escalade au Contrôle interne à J-15, taux de renouvellement au tableau de bord |
| Écarts régularisés sous 30 jours | Liste « Retour aux conditions générales » exportée pour les Opérations, piste d'audit des corrections |

## Fonctionnalités

1. **Référentiel unique.** On y enregistre les clients (par CUST), tous leurs comptes, et pour chaque mémo :
   - les rubriques accordées, leur valeur et la condition générale correspondante ;
   - les dates d'approbation, d'effet et d'échéance, et les approbateurs ;
   - le PDF signé ;
   - l'éventuel engagement de domiciliation (seuil en % et ce sur quoi il porte).
2. **Alertes automatiques.** Un traitement quotidien, sans doublon, envoie :
   - des alertes à J-90, J-60 et J-30 au chargé de relation et au Head du segment ;
   - une escalade au Contrôle interne à J-15 ;
   - à l'échéance, le passage du mémo au statut `ECHU` et une notification aux Opérations.

   Les e-mails partent par SMTP. Tous les messages sont aussi gardés dans une boîte d'envoi consultable.
3. **Workflow de renouvellement.** Chaque étape est réservée à un rôle :
   - proposition par le RM ;
   - analyse de rentabilité par la Finance ;
   - validation par le Head ;
   - approbation par la DG ;
   - saisie Flexcube par l'Ops *maker*, puis vérification par un Ops *checker* différent ;
   - clôture.

   Un seul renouvellement peut être ouvert à la fois par mémo. Un rejet exige un motif.

   Quand le mémo comporte un engagement de domiciliation, la validation par le Head exige d'abord une mesure du taux réel, calculée sur les encaissements commerciaux rapportés au chiffre d'affaires. Si le taux est sous le seuil, le Head doit écrire une justification de dérogation.
4. **Rapprochement Flexcube.** On importe l'extraction des maintenances (CSV ou XLSX). La plateforme ne garde que la maintenance la plus récente par compte et par code, puis donne à chaque ligne un statut parmi : `CONFORME`, `NON_CONFORME`, `MEMO_EXPIRE`, `SANS_SUPPORT`, `CONDITIONS_GENERALES` ou `PRODUIT_INCONNU`. Elle chiffre aussi le manque à gagner annuel, et le résultat s'exporte en Excel.
   - `LBOS_FRSYS` ou `RTGS_COMM` exprimé en % sur un compte en devises = virement local USD/EUR.
   - Exprimé en montant, `LBOS_FRSYS` = frais SYSTAC et `RTGS_COMM` = frais RTGS.
5. **Retour aux conditions générales.** La liste, par compte, de ce que les Opérations doivent remettre aux conditions générales pour chaque mémo échu, exportable en Excel.
6. **Tableau de bord.**
   - Conditions en vigueur, échéances à 90 jours réparties par tranche, mémos échus.
   - Manque à gagner estimé.
   - Renouvellements en cours, alertes ouvertes, exceptions du dernier rapprochement.
7. **Traçabilité.** La piste d'audit enregistre les connexions, créations, transitions, imports et modifications du barème des conditions générales.
8. **API REST** documentée sur `/docs`. Elle accepte la session web ou l'en-tête `X-API-Key` pour les échanges automatisés.

## Démarrage rapide

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
# http://localhost:8000 – comptes de démonstration : admin, rm.cib, rm.ccb, head.cib, head.ccb,
# finance, dg, ops.maker, ops.checker, controle, audit – mot de passe : Demo2026!
```

Avec Docker (PostgreSQL inclus) :

```bash
cp .env.example .env   # renseigner SECRET_KEY, DEFAULT_PASSWORD, SMTP…
docker compose up -d --build
```

Tests : `pytest -q`. Le fichier `samples/extraction_flexcube_exemple.csv` illustre le format d'import et couvre chaque statut de rapprochement.

## Rôles

| Rôle | Droits principaux |
|---|---|
| `RM` | Crée clients et mémos, joint les PDF, propose les renouvellements |
| `FINANCE` | Analyse de rentabilité, mesure de domiciliation |
| `HEAD` | Valide ou rejette, annule un mémo, lance les alertes |
| `DG` | Approuve (crée le nouveau mémo) |
| `OPS_MAKER` / `OPS_CHECKER` | Saisie puis vérification Flexcube (principe des quatre yeux) |
| `CONTROLE` | Rapprochement Flexcube, escalades, annulation |
| `AUDIT` | Lecture seule |
| `ADMIN` | Utilisateurs, barème des conditions générales, codes Flexcube |

## Configuration (variables d'environnement)

| Variable | Rôle | Défaut |
|---|---|---|
| `DATABASE_URL` | SQLite ou PostgreSQL (`postgresql+psycopg://…`) | `sqlite:///data/pec.db` |
| `SECRET_KEY` | Signature des sessions | **à changer** |
| `DEFAULT_PASSWORD` | Mot de passe initial des comptes créés au premier démarrage | `Demo2026!` |
| `SEED_DEMO` | `1` = charge 5 clients fictifs de démonstration | `1` |
| `ALERT_DAYS` / `ESCALATION_DAY` | Paliers d'alerte | `90,60,30` / `15` |
| `DAILY_JOB_HOUR` | Heure (UTC) du traitement quotidien | `6` |
| `SMTP_*`, `CONTROL_EMAIL` | Envoi des e-mails | journalisation seule |
| `API_KEY` | Clé pour l'API | désactivée |

## Mise en production : points d'attention

- Changer `SECRET_KEY` et `DEFAULT_PASSWORD`, mettre `SEED_DEMO=0`, puis créer les utilisateurs réels depuis *Administration*. Désactiver ensuite les comptes de démonstration.
- Mettre le barème des conditions générales (*Administration › Catalogue*) à jour avec le barème en vigueur. Le barème fourni est indicatif.
- Placer l'application derrière le reverse proxy HTTPS de la banque. Le dépôt ne contient aucune donnée réelle de client : la base de production et les PDF restent sur l'infrastructure interne.
- Phase 3 de la feuille de route :
  - automatiser l'extraction des maintenances par une vue Flexcube ou un appel planifié de l'API `POST /api/rapprochement` ;
  - brancher l'authentification sur l'annuaire de la banque (SSO/AD).

Architecture détaillée : [docs/architecture.md](docs/architecture.md).
