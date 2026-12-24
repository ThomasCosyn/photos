# photos-site — « Mémoire vive » en statique sur Scaleway

Migration de l'ancienne application **Photo-Viewer** (Gradio sur Cloud Run, photos
sur Google Drive) vers une architecture **100 % statique et quasi gratuite** :

- les photos restent dans ton **Nextcloud** (`Photos/YYYY/MM`, rangées par `triphotos`) ;
- le site est un **bucket Scaleway Object Storage** en hébergement de site statique :
  `index.html` + `style.css` + `app.js` + `manifest.json` (quelques dizaines de ko) ;
- un **petit builder Python** (`photos-site-build`) tourne **une fois par jour**
  (cron sur Scaleway Serverless Function — couvert par le tier gratuit), tire les
  photos du jour, et publie le manifeste dans le bucket.

**Coût : ~0 €** — pas de VM, pas de conteneur permanent : stockage de quelques
images WebP + quelques ko de fichiers statiques, et une invocation de fonction
par jour. Le trafic est servi directement par le bucket (CDN inclus chez Scaleway).

```
┌────────────┐   cron 1×/jour   ┌─────────────────────────┐   WebDAV/OCS   ┌─────────────┐
│  Scaleway  │ ───────────────► │ photos-site-build       │ ─────────────► │  Nextcloud  │
│  Function  │  (tier gratuit)  │  - liste Photos/YYYY/MM │  (lecture)    │  (tes photos)│
│            │                  │  - tire 12 photos (seed │                └─────────────┘
└────────────┘                  │    = date du jour)      │
       │                        │  - WebP ≤1600px + LQIP   │
       │ upload S3 (put_object) │  - upload bucket +      │
       ▼                        │    manifest chiffré     │
┌─────────────────────────┐     └─────────────────────────┘
│ Bucket Object Storage   │◄──── tout le trafic lecture
│  index.html/app.js/     │      (GetObject public, ListBucket interdit)
│  style.css/manifest.json│
│  p/<date>-<uuid>/*.webp │
└─────────────────────────┘
        ▲
        │ HTTPS, mot de passe demandé par la page (WebCrypto déchiffre le manifeste)
   navigateur (mobile & desktop)
```

## Les deux modes

| Mode (`MODE`) | Comportement | Images servies depuis |
|---|---|---|
| `daily` (défaut) | `DAILY_COUNT` photos (12) tirées au sort, **les mêmes toute la journée** (seed = date, fuseau `TZ`) | copiées dans le bucket en WebP sous des clés aléatoires `p/<date>-<uuid>/…`, nettoyées au build suivant |
| `feed` | **toutes** les photos, chargées au fur et à mesure (scroll infini) | lien public Nextcloud en lecture seule (`/s/<token>/download?path=…`), token révélé uniquement dans le manifeste chiffré |

Le feed infini ne change **rien à la page** : c'est le même `index.html`/`app.js` ;
seul le manifeste diffère (beaucoup d'entrées, `src` pointant vers Nextcloud, et la
galerie rend par morceaux de 24 avec `loading="lazy"` + `IntersectionObserver`).
En mode `daily`, les 12 photos sont simplement toutes rendues tout de suite.

⚠️ En mode `feed`, quiconque a le mot de passe peut consulter **toutes** les photos
via le lien public (c'est le but), alors qu'en mode `daily` seules les 12 du jour
sont copiées dans le bucket. Choisis selon ce que tu veux partager.

## Dépannage : le mot de passe marche sur PC mais pas sur mobile

- **Ouvre la page en HTTPS** (`https://…`) : en HTTP, `crypto.subtle` n'existe pas
  et toute saisie échoue — la page affiche alors un message explicite.
- **Autocapitalisation du clavier mobile** : le champ mot de passe a
  `autocapitalize="off" autocorrect="off" spellcheck="false"` ; si le mot de passe
  commence par une minuscule et que ton clavier met une majuscule, ça échoue.
- **Espace invisible copié depuis KeePass** : la page réessaie automatiquement
  avec la valeur trimée.

## Look & PWA

- Page minimaliste : titre « Photos », aucun texte d'intro (les seuls textes
  restants sont les libellés « Juillet 2024 » des photos et le formulaire de
  déverrouillage), thème **pastel clair** (crème `#f6f1e7`, lavande `#c4b5fd`).
  Surchargeables via `SITE_TITLE` / `SITE_INTRO`.
- **PWA installable** : `manifest.webmanifest` + icônes (`icon.svg` statique,
  `icon-192.png` / `icon-512.png` générées à chaque build avec Pillow — petit
  appareil photo lavande) + `sw.js` (service worker : assets en cache-first,
  `manifest.json` en network-first, images en clés UUID immutables). Le site est
  donc installable sur mobile (icône sur l'écran d'accueil) et fonctionne
  hors-ligne.
- **Connexion persistante** : « Rester connecté 30 jours » est coché par défaut.
  La clé AES (pas le mot de passe) est alors conservée dans `localStorage` avec
  une expiration de 30 jours ; sans la case, elle reste dans `sessionStorage`
  pour la session du navigateur. Les anciennes clés sans expiration sont
  supprimées et demandent une dernière ressaisie.
- **Détails, téléchargement et partage** : la pastille **↓** en haut à droite
  télécharge la photo. La pastille **N** en bas à droite ouvre ses détails :
  chemin Nextcloud copiable, téléchargement et bouton **Partager**. L'appui long
  ou le clic droit sur l'image utilise le menu natif du navigateur, qui peut
  proposer « Partager » selon l'appareil. Dans la fiche, **Partager** utilise
  l'API Web Share pour envoyer le fichier vers WhatsApp ou une autre application ;
  si le fichier ne peut pas être partagé, le lien de la photo est partagé à la
  place. Le bouton est masqué si le navigateur ne supporte pas cette API.

## Sécurité (barrière simple, adaptée à l'hébergement 100 % statique)

Un bucket S3 statique ne peut pas faire de basic-auth serveur. La barrière est donc :

1. **`manifest.json` chiffré AES-256-GCM** — clé = `PBKDF2-SHA256(mot de passe, sel, 210 000 itérations)`.
   La page dérive la clé en WebCrypto après saisie du mot de passe et déchiffre le
   manifeste. Sans le mot de passe, le manifeste est illisible. Le mot de passe n'est
   **jamais** dans les fichiers du site : il n'existe que côté builder (variable
   d'environnement de la fonction cron).
2. **Clés d'objets introuvables** — en mode `daily`, les images sont sous
   `p/<date>-<uuid>/<uuid>.webp` ; la bucket policy n'accorde au public que
   `s3:GetObject` (pas `ListBucket`), donc sans le manifeste on ne peut pas
   deviner les URLs.
3. **CSP stricte** dans `index.html` (scripts/style/connect/img limités), aucun
   script externe, aucune dépendance CDN.

Modèle de menace honnête : c'est une **barrière contre les curieux**, pas une sécurité
forte — quelqu'un qui a le mot de passe a accès aux photos (c'est voulu), et une
personne ayant les clés d'API du bucket (IAM) contourne tout. Pour aller plus loin,
il faudrait un vrai frontal (Load Balancer + basic-auth, ou proxy authentifié) :
deliberément hors scope ici pour rester à ~0 €.

## Déploiement sur Scaleway

### 1. Bucket Object Storage

```bash
pip install boto3 requests
export SCW_ACCESS_KEY=... SCW_SECRET_KEY=...   # clé d'API IAM avec le jeu de permissions ObjectStorageFullAccess
python deploy/setup_bucket.py --region fr-par \
    --access-key "$SCW_ACCESS_KEY" --secret-key "$SCW_SECRET_KEY"
```

⚠️ La clé d'API doit avoir le jeu de permissions **ObjectStorageFullAccess**,
sinon `CreateBucket` échoue en `403 Forbidden`. **Chez Scaleway IAM, les droits
ne se mettent pas sur la clé elle-même mais sur son propriétaire** (l'application
IAM à laquelle la clé est rattachée), via une policy scopée sur le projet :

- **Console** : IAM → API keys → ta clé (note l'application liée) → IAM →
  Applications → cette application → onglet **Policies** → attacher une policy
  avec le permission set **ObjectStorageFullAccess** sur le projet (ou IAM →
  Policies → Create policy → principal = l'application, règle : ObjectStorageFullAccess,
  scope = le projet). Propagation : jusqu'à ~1 minute.
- **CLI** :
  ```bash
  scw iam api-key get "$SCW_ACCESS_KEY"     # application_id + default_project_id
  scw iam policy create name=os-full application-id=<APP_ID> \
      rules.0.permission-set-names.0=ObjectStorageFullAccess \
      rules.0.project-ids.0=<PROJECT_ID>
  ```
- **Alternative sans changer les droits** : crée le bucket à la main dans la
  console (Object Storage), puis relance avec `--bucket <nom-du-bucket>` — le
  script ne fera alors que website + policy.

Les noms de bucket S3 sont **globalement uniques** : créer « photos-site »
échoue avec `BucketNameAlreadyExists` si un autre compte l'a déjà pris. Le
script dérive donc par défaut un nom déterministe **`photos-site-<hash8>`**
(hash SHA-256 du projet Scaleway) : idempotent à la relance (même projet → même
bucket), et si ce nom est malgré tout pris, un sel est ajouté et on réessaie.
`--bucket <nom>` force un nom explicite. Le script imprime le nom retenu.

Le script crée le bucket, active l'hébergement de site statique et applique
`deploy/bucket-policy.json` (GetObject public uniquement, pas de ListBucket).

⚠️ Spécificités Scaleway :
- dans une bucket policy, `Resource` est un **chemin relatif au bucket**
  (`"<bucket>/*"`), pas un ARN AWS (`arn:aws:s3:::...` est rejeté avec
  `MalformedPolicy: invalid resource`). Voir la
  [grammaire JSON des policies Scaleway](https://www.scaleway.com/en/docs/s3-json-policy-grammar) ;
- **piège** : dès qu'une bucket policy existe, chaque principal — y compris la
  clé d'API du propriétaire — doit y être **explicitement autorisé**, sinon
  `AccessDenied` même en `ObjectStorageFullAccess`. C'est pourquoi
  `deploy/bucket-policy.json` contient **deux statements** : `GetObject` public
  (`Principal: "*"`) + accès complet pour le **principal IAM de la clé d'API**
  (`Principal: {"SCW": "user_id:…" / "application_id:…"}`, détecté
  automatiquement par `setup_bucket.py` via l'API IAM ; `--principal` pour
  forcer). Ne supprime pas ce second statement si tu édites la policy à la main ;
- visibilité des objets : pas de « Block Public Access » comme sur AWS ; les
  objets restent privés par défaut, le builder les upload donc avec l'ACL
  `public-read` (`ACL="public-read"` dans `put_object`).

URL du site : `https://<bucket>.s3-website.fr-par.scw.cloud` — mets le **nom exact
du bucket** (avec son hash, ex. `photos-site-a1b2c3d4`) dans `S3_BUCKET`, et
l'URL dans `SITE_BASE_URL` si elle diffère de la valeur dérivée.

### 1 bis. Nom de domaine perso (Cloudflare) — ex. photos.goossaertcosyn.fr

**Oui : pour un domaine perso, le bucket doit s'appeler comme le domaine.**
C'est la méthode CNAME documentée par Scaleway : l'endpoint website route selon
le header `Host`, donc `photos.goossaertcosyn.fr` → bucket nommé
`photos.goossaertcosyn.fr`. **Un site = un bucket = un domaine** (plusieurs
sites → un bucket par domaine, chacun avec son propre build : `S3_BUCKET` +
`SITE_BASE_URL=https://<domaine>` dans les env vars de sa fonction/cron).

```bash
# le bucket s'appelle comme le domaine ; SITE_BASE_URL devient https://<domaine> tout seul
python3 deploy/setup_bucket.py --domain photos.goossaertcosyn.fr --region fr-par \
    --access-key "$SCW_ACCESS_KEY" --secret-key "$SCW_SECRET_KEY" \
    --principal application_id:<UUID>
# → met aussi à jour S3_BUCKET=... et SITE_BASE_URL=... dans ~/.config/photos-site.env
#   (pour ne pas builder dans le mauvais bucket ; --env-file pour un autre chemin)
```

Le builder affiche toujours sa cible au démarrage :
`INFO - Bucket cible : photos.goossaertcosyn.fr — site servi sur : https://photos.goossaertcosyn.fr`.

Puis dans Cloudflare (DNS de ta zone `goossaertcosyn.fr`) :

1. **DNS → Add record** : type `CNAME`, name `photos`, target
   `photos.goossaertcosyn.fr` (le nom du bucket = l'endpoint website implicite),
   **Proxy status = Proxied (nuage orange)** — jamais « DNS only » : en direct
   (gris), Scaleway ne fournit pas de certificat SSL pour ton domaine (doc
   Scaleway « Customizing URLs with CNAME » : « SSL is not available when
   connecting to a bucket this way »).
2. **SSL/TLS** : mode « Full » (ou « Full (strict) »), **Universal SSL** activé
   → Cloudflare émet le certificat pour `photos.goossaertcosyn.fr`.
3. Teste `https://photos.goossaertcosyn.fr`.

Sans domaine perso, le nom hashé `photos-site-<hash8>` suffit (voir étape 1) et
l'URL est `https://<bucket>.s3-website.fr-par.scw.cloud`.

### 2. Variables d'environnement de la fonction

Le builder ne lit que des **variables d'environnement** — Secret Manager n'est
**pas nécessaire** (optionnel, utile seulement pour la rotation/l'audit). Règle-les
directement sur la fonction dans la console Scaleway :
**Functions → ta fonction → « Variables d'environnement »**.

🔐 **Mets les valeurs sensibles en variables secrètes** : dans la console, coche
l'option **« Secret »** (section « Secret environment variables ») pour
`SITE_PASSWORD`, `NC_TOKEN`, `SCW_SECRET_KEY` (et `SCW_ACCESS_KEY`). Une
variable secrète est chiffrée et **jamais renvoyée par l'API** (`scw function
function get` ne montre qu'un hash) — elle est injectée à l'exécution comme une
variable normale, donc le code ne change pas (lecture via `os.environ`).
En CLI ce serait `secret-environment-variables.{index}.key/.value` sur
`function create`/`update`, mais la console évite de taper les secrets dans
l'historique shell. Les variables non sensibles (`NC_URL`, `S3_BUCKET`,
`MODE`, `TZ`…) peuvent rester en clair.

| Variable | Rôle |
|---|---|
| `NC_URL` | `https://cloud.example.org/remote.php/dav/files/<user>` |
| `NC_USER` | ton utilisateur Nextcloud |
| `NC_TOKEN` | mot de passe d'application Nextcloud (Réglages → Sécurité → Nom de l'appareil) |

**Quel compte Nextcloud utiliser ?** Ton **compte principal** suffit : Nextcloud n'a pas
de « comptes d'application » comme Scaleway IAM — l'équivalent est le **mot de passe
d'application** (Réglages → Sécurité → Nom de l'appareil), généré pour ce client
« photos-site » et révocable indépendamment, sans exposer ton mot de passe principal
(il ne permet pas de se connecter à l'interface web, seulement WebDAV/OCS).
Option avancée si tu veux limiter strictement à `Photos` : crée un utilisateur dédié
(ex. `photos-site`), partage-lui le dossier `Photos` en **lecture seule**, et mets
`NC_USER=photos-site` — le builder n'aura alors accès qu'à ce dossier partagé.
En mode `feed`, un lien public lecture seule est créé sur `Photos` ; son token reste
uniquement dans le manifeste chiffré.
| `SITE_PASSWORD` | mot de passe de la galerie |
| `S3_BUCKET` | nom exact du bucket imprimé par `setup_bucket.py` (ex. `photos-site-a1b2c3d4`) |
| `S3_REGION` | `fr-par` (défaut) |
| `SCW_ACCESS_KEY` / `SCW_SECRET_KEY` | clés IAM Object Storage |
| `MODE` | `daily` (défaut) ou `feed` |
| `DAILY_COUNT` | 12 (défaut) |
| `TZ` | `Europe/Paris` (défaut) — le tirage « du jour » suit ton fuseau |
| `SITE_BASE_URL` | URL website du bucket (dérivée du bucket/région par défaut) |
| `SITE_TITLE` / `SITE_INTRO` | textes d'en-tête (défaut = texte de l'ancienne app) |

⚠️ Ne passe **pas** les secrets en ligne de commande (`--env SITE_PASSWORD=...`) :
ils finiraient dans l'historique shell. La console est préférable. Ces variables
ne sont jamais écrites dans le bucket.

### 3. La fonction cron (build quotidien)

#### Pré-requis : le CLI `scw` a besoin de tes IDs par défaut

Si une commande `scw ...` répond « Organization ID is required », le CLI n'a pas
été initialisé avec ton organisation/projet (c'est `scw init` qui le fait
d'habitude). Le plus simple : des variables d'environnement, à mettre dans
`~/.bashrc` pour qu'elles persistent :

```bash
export SCW_DEFAULT_ORGANIZATION_ID=<ORG_ID>   # console → IAM → API keys → ta clé
                                                   # (ou Settings de l'organisation)
export SCW_DEFAULT_PROJECT_ID=<PROJET_ID>      # même endroit, « Default project »
export SCW_DEFAULT_REGION=fr-par
export SCW_DEFAULT_ZONE=fr-par-1
```

Pour trouver les IDs en ligne de commande (ta secret key suffit) :

```bash
curl -s -H "X-Auth-Token: $SCW_SECRET_KEY" \
  "https://api.scaleway.com/account/v3/projects" \
  | jq '.projects[] | {id, name, organization_id}'
```

Vérification : `scw config get default-organization-id` (ou `scw init` en
interactif). Alternative sans toucher au fichier de config du snap :
`scw config set default-organization-id=<ORG_ID> default-project-id=<PROJET_ID>`.

⚠️ Si `scw function ...` répond **« Not authorized »** : la clé d'API n'a pour
l'instant que le permission set `ObjectStorageFullAccess` (créé à l'étape 1 pour
le bucket). L'API Serverless Functions exige son propre permission set —
attache **`FunctionsFullAccess`** à la même application IAM, scopé sur le projet
(les policies s'additionnent, pas besoin de modifier l'existante) :

```bash
scw iam api-key get "$SCW_ACCESS_KEY"     # application_id + default_project_id
scw iam policy create name=photos-functions application-id=<APP_ID> \
    rules.0.permission-set-names.0=FunctionsFullAccess \
    rules.0.project-ids.0=<PROJECT_ID>
```

⚠️ Si ce `scw iam policy create` répond **« insufficient permissions: create
policy »** : la clé de l'application n'a pas `IAMManager` (œuf-et-poule). Dans ce
cas, crée la policy **dans la console en tant que toi (Owner)** — les droits
Owner passent au-dessus des policies : IAM → Policies → Create policy →
principal = l'application, règle = FunctionsFullAccess, scope = le projet
(ou IAM → Applications → ton application → onglet Policies → attacher/créer).
Autre option : utiliser pour cette commande une **clé API de ton user principal**
(Owner), pas celle de l'application.

Console : IAM → Applications → ton application → Policies → attacher une
policy avec **FunctionsFullAccess** sur le projet. Vérifie aussi que
`SCW_DEFAULT_PROJECT_ID` = le même projet que celui couvert par la policy
(sinon « Not authorized » aussi). Propagation : jusqu'à ~1 minute.

#### Déploiement

```bash
# 1. Le zip déployable (package + dépendances + site/)
# ⚠️ le runtime Functions est Alpine (musl) : le script build les dépendances DANS
#    une image Alpine via Docker (python:3.12-alpine par défaut, surchargeable
#    avec RUNTIME_IMAGE=..., ex. l'image publique Scaleway
#    rg.fr-par.scw.cloud/scwfunctionsruntimes-public/python-dep:<version>)
#    → roues musllinux de Pillow/cryptography. Sans Docker il refuse (build
#    local glibc → 500 à l'exécution ; on peut forcer avec --local)
bash deploy/build_function_zip.sh      # produit deploy/photos-site-function.zip

# 2. Namespace, puis FONCTION (c'est là que va le handler), puis upload du zip
scw function namespace create name=photos region=fr-par
# ⚠ le namespace démarre "pending" : attendre "ready" avant la suite
# ⚠ namespace list affiche DEUX UUID : « ID » = le namespace (celui qu'il faut),
#    « REGISTRY NAMESPACE ID » = le registre Docker privé (inutile ici)
scw function namespace list region=fr-par -o json \
    | jq -r '.namespaces[] | "\(.id)\t\(.name)\t\(.status)"'   # NS_ID = 1re colonne
# si « Namespace was not found » : c'est souvent qu'on a pris la colonne
# REGISTRY NAMESPACE ID ; vérifier aussi Status=ready et le ProjectID :
scw function namespace get namespace-id=<NS_ID> region=fr-par   # Status, ProjectID
# recréer proprement dans le bon projet si besoin (note bien l'ID affiché) :
#   scw function namespace create name=photos region=fr-par project-id=$SCW_DEFAULT_PROJECT_ID
scw function function create name=photos-site-build namespace-id=<NS_ID> region=fr-par \
    runtime=python312 handler=photos_site/handler.handler \
    privacy=private timeout=600s memory-limit=512
# `scw function deploy` n'accepte PAS handler= (args: namespace-id, name, runtime,
# zip-file, region) : il récupère la fonction et upload le zip dessus
scw function deploy name=photos-site-build namespace-id=<NS_ID> region=fr-par \
    runtime=python312 zip-file=deploy/photos-site-function.zip
scw function function list region=fr-par        # note <FUNCTION_ID>
# si la fonction existait déjà sans le bon handler :
#   scw function function update <FUNCTION_ID> region=fr-par handler=photos_site/handler.handler
# ⚠ format Scaleway pour Python : CHEMIN du fichier .py (séparateurs /, sans .py)
#    + "." + nom de la fonction — ex. src/handler.handle. Ici le zip contient
#    photos_site/handler.py avec def handler(...) → handler = photos_site/handler.handler
```

- `privacy=private` : **important** — par défaut une fonction est `public` et
  obtient une URL HTTP invoquable par n'importe qui (chaque visite déclencherait
  un build). En `private`, seuls le cron et la console (bouton Test) peuvent
  l'appeler.
- `timeout=600s` : le listing WebDAV + les 12 téléchargements peuvent dépasser
  les 300 s par défaut. `memory-limit=512` : marge pour Pillow sur de grosses
  photos (512 Mo × ~60 s = ~30 Go-s par run, largement dans le tier gratuit).
- Redéploiement après un `git pull` : regénère le zip et relance **seulement**
  `scw function deploy ...` (mêmes `name`/`namespace-id`).

```bash
# 3. Variables d'environnement dans la CONSOLE (étape 2 ci-dessus) :
#    Functions → photos-site-build → « Variables d'environnement »
#    NC_URL, NC_USER, NC_TOKEN, SITE_PASSWORD,
#    S3_BUCKET, S3_REGION=fr-par, SCW_ACCESS_KEY, SCW_SECRET_KEY,
#    MODE=daily, DAILY_COUNT=12, TZ=Europe/Paris
#    + dans la console, timeout de la fonction ≥ 600 s si le listing est long

# 4. Trigger cron : toutes les nuits à 4 h UTC (≈ 5–6 h heure de Paris)
scw function cron create region=fr-par name=quotidien \
    function-id=<FUNCTION_ID> schedule="0 4 * * *" args='{}'
scw function cron list region=fr-par             # vérifier
```

- Les crons Scaleway sont en **UTC** uniquement (pas de fuseau horaire) :
  `0 4 * * *` = 4 h UTC = 5 h (été) / 6 h (hiver) à Paris. Pour un build à
  **minuit heure de Paris** : `0 22 * * *` en hiver, `0 23 * * *` en été
  (à changer aux changements d'heure). Le tirage des 12 photos est seedé sur la
  date à Paris (`TZ=Europe/Paris`), donc elles suivent bien le jour local.
- ⚠ la fonction déployée **ne tourne pas toute seule** : sans trigger cron elle
  ne s'exécute jamais. Ordre : (1) env vars dans la console, (2) test manuel
  (bouton « Test » → logs = résumé JSON), (3) créer le cron.
- Alternative console pour le cron : Functions → ta fonction → Triggers →
  « Create trigger » → type **CRON** → schedule `0 4 * * *` (UTC) → args `{}`.
- `args` est passé en JSON au handler : `{}` = build réel, et
  `args='{"overrides":{"dry_run":true}}'` = run de test sans rien publier.
- Test manuel avant le cron : console → la fonction → onglet **Test** → payload
  `{}` → bouton **Run** → la réponse s'affiche dans **Output** (pas besoin de
  Grafana) ; les logs arrivent ensuite dans l'onglet **Logs** (Cockpit).
  (Pas de commande CLI `invoke` pour une fonction `private` : l'invocation API
  demande le permission set `FunctionsPrivateAccess`.)
- Un seul run par jour est couvert par le **tier gratuit** (1 M requêtes/mois,
  400 000 Go-s/mois).

#### CI/CD GitHub Actions

Le workflow `.github/workflows/ci-cd.yml` exécute les tests, Ruff, les contrôles
JavaScript et la construction du zip sur chaque PR. Après un push sur `main`, il
rejoue ces vérifications puis déploie le zip sur la fonction existante. Il ne
l'invoque **pas** : le build photo reste manuel ou déclenché par le cron. Une
exécution manuelle est possible via **Actions → CI/CD → Run workflow** ; seule
la branche `main` déploie.

Avant le premier merge, configure **GitHub → Settings → Secrets and variables →
Actions** :

| Nom | Type | Valeur |
|---|---|---|
| `SCW_ACCESS_KEY` | secret | access key d'une application IAM dédiée au déploiement |
| `SCW_SECRET_KEY` | secret | secret key de cette application |
| `SCW_DEFAULT_PROJECT_ID` | secret | projet contenant le namespace de la fonction |
| `SCW_DEFAULT_ORGANIZATION_ID` | secret | organisation Scaleway contenant ce projet |
| `SCW_FUNCTION_NAMESPACE_ID` | variable | ID du namespace, pas son *Registry Namespace ID* |

L'application IAM doit avoir uniquement **`FunctionsFullAccess` sur ce projet**
pour le déploiement. Les secrets Nextcloud et Object Storage restent dans les
variables de la fonction Scaleway : ne les copie pas dans GitHub. Retrouve l'ID
du namespace avec :

```bash
scw function namespace list region=fr-par -o json \
  | jq -r '.namespaces[] | select(.name == "photos") | .id'
```

Le job utilise l'environnement GitHub `production`. Les secrets peuvent rester
au niveau du repository ou être définis dans cet environnement ; ajoute des
**Required reviewers** dans `production` si tu veux approuver chaque déploiement.
Après un déploiement, utilise **Test → `{}` → Run** dans la console Scaleway pour
publier immédiatement les nouveaux fichiers, sinon ils seront publiés au prochain
cron.

#### Dépannage : « aucun log » = la fonction n'a jamais été invoquée

- **Logs** : console → Functions → `photos-site-build` → onglet **Logs** (données
  Cockpit/Grafana). L'ancienne commande `scw function logs` n'existe plus.
  **Test manuel** : onglet **Test** de la fonction, payload `{}` → bouton **Run**
  → la réponse JSON s'affiche dans « Output ». (Pas de commande CLI `invoke`
  pour une fonction `private` ; l'invocation API demande `FunctionsPrivateAccess`.)
- **Grafana/Cockpit vide** = aucun log collecté : soit la fonction n'a jamais
  tourné, soit il n'existe **pas de Cockpit dans le projet** (console → menu
  **Cockpit** ; création gratuite — sans Cockpit, les logs des fonctions ne vont
  nulle part). Le test via l'onglet **Test** (Output inline) ne dépend pas de
  Cockpit : c'est le moyen le plus rapide de voir si la fonction répond.
- **Vérifier le cron** :
  `scw function cron list region=fr-par -o json | jq '.crons[] | {id,name,function_id,schedule,status}'`
  → il doit exister, `status` = `enabled`, et son `function_id` doit être la
  colonne **`id`** de :
  `scw function function list region=fr-par -o json | jq '.functions[] | {id,name,status,error_message,build_message}'`
  (piège fréquent : prendre un autre UUID que le vrai `id` de la fonction).
- Si la fonction est en statut `error` : lire `error_message`/`build_message`
  (souvent handler introuvable ou zip mal formé), puis re-déployer le zip.
- **Env vars présentes ?** :
  `scw function function get <FUNCTION_ID> region=fr-par -o json | jq '{env: (.environment_variables|keys), secrets: [.secret_environment_variables[].key]}'`
- **Après un run OK**, vérifier que le site a changé :
  `curl -sI https://<domaine>/manifest.json | grep -i last-modified`
- **HTTP 500 + « cannot import name '_imaging' from 'PIL' » (ou erreur musl)** :
  roues binaires manylinux (glibc) sur runtime Alpine (musl). Corrigé côté build
  (`build_function_zip.sh` compile les deps dans l'image Docker du runtime) et
  côté code (`images.py` retombe sur l'original si Pillow manque). Si tu vois ça :
  re-builder le zip **avec Docker présent**, puis re-déployer.
- **HTTP 500 + « attempted relative import with no known parent package »** :
  le runtime Scaleway charge `handler.py` par son chemin, hors du package — les
  imports relatifs (`from .build import ...`) y plantent. Corrigé : `handler.py`
  remet la racine du zip sur `sys.path` et importe en absolu
  (`from photos_site.build import ...`), avec un test de régression
  (`tests/test_handler_runtime.py`). Si tu vois cette erreur : re-déployer le
  zip à jour (`./deploy/build_function_zip.sh` puis `scw function deploy ...`).
- **Décalage horaire dans les logs** : Grafana affiche l'heure locale (Paris),
  les logs internes gunicorn sont en UTC (`[23/Dec/2026:04:00:24 +0000]`) —
  1 h de décalage en hiver, 2 h en été, c'est normal. Un `POST / 200` à
  `04:00:xx +0000` = le cron a bien tiré à 4 h UTC.

> Le builder est un simple CLI (`photos-site-build`) : tu peux aussi le lancer
> depuis n'importe quel cron (GitHub Actions `schedule`, cron local…), pourvu que
> les variables d'environnement soient renseignées.

### 3 bis. Alternative : cron directement sur la VM Nextcloud (colocation)

Puisque ta VM Nextcloud tourne déjà 24/7 (et est même chez Scaleway, comme le
bucket), tu peux faire tourner le build **sur la VM** : le listing WebDAV et les
téléchargements passent alors en **localhost** au lieu du WAN — c'est l'option
la plus rapide. Le builder reste **strictement lecture seule** côté Nextcloud
(mot de passe d'application, PROPFIND/GET uniquement) et n'écrit que vers le
bucket S3.

Secrets sur la VM : un seul fichier, root-only (`chmod 600`), ex.
`/home/thomas/.config/photos-site.env` (déjà supporté par le CLI). Utilise un
**mot de passe d'application Nextcloud dédié** (révocable) et une **clé IAM
Scaleway dédiée** avec uniquement `ObjectStorageFullAccess`.

Unité systemd (exemple) :

```ini
# /etc/systemd/system/photos-site-build.service
[Unit]
Description=Build quotidien du site photos
After=network-online.target

[Service]
Type=oneshot
User=thomas
WorkingDirectory=/home/thomas/Projets/photos
EnvironmentFile=/home/thomas/.config/photos-site.env   # chmod 600
ExecStart=/home/thomas/Projets/photos/.venv/bin/photos-site-build
```

```ini
# /etc/systemd/system/photos-site-build.timer
[Unit]
Description=Build photos-site chaque jour à 6 h (heure de Paris)

[Timer]
OnCalendar=*-*-* 06:00:00 Europe/Paris
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now photos-site-build.timer
journalctl -u photos-site-build.service -f    # logs de progression (phase 1/3, etc.)
```

Séparation des concerns : la colocation couple le « batch » au serveur de
stockage, mais c'est défendable ici — le job est read-only sur Nextcloud, le site
servi reste 100 % statique dans le bucket, et la VM est de toute façon déjà
payée. L'autre option (fonction cron Scaleway, section 3) garde le compute
séparé au prix d'une latence WAN ; comme ta VM est aussi sur Scaleway (fr-par),
l'écart est faible. Choisis selon ce que tu préfères opérer.

### 3 ter. Performance avec beaucoup de photos (100 Go, dizaines de milliers de fichiers)

Le temps de listing dépend du **nombre de dossiers/fichiers**, pas des Go. Le
listing WebDAV est fait **en parallèle** (8 dossiers à la fois, PROPFIND
`Depth: 1`), et le résultat est **mis en cache dans le bucket** à une clé dérivée
du mot de passe du site (`state/<hash>/photos-index.json` — inguessable, donc
non lisible publiquement malgré la policy GetObject) pendant `INDEX_TTL_HOURS`
(6 h par défaut) : seuls le premier build et les builds après expiration du
cache refont le listing complet ; les builds quotidiens sont alors instantanés.
Forcer un re-listing : `photos-site-build --refresh-index` (ou `INDEX_TTL_HOURS=0`).
Le parallélisme du listing se règle avec `LIST_WORKERS` (8 par défaut — reste
raisonnable pour un Nextcloud auto-hébergé ; si ton serveur peine, baisse à 4).

**Progression visible** : le listing loggue tous les 25 dossiers
(`Listing WebDAV : 150 dossiers explorés, 8320 images trouvées…`) et chaque
PROPFIND en `DEBUG` (`-v`) ; le build loggue ses 3 phases et chaque photo
téléchargée/convertie. Les requêtes ont des **timeouts** (10 s connexion,
180 s lecture pour un PROPFIND) : une requête bloquée ne fige plus le build.
Le résumé JSON contient `index_source` et `duration_s`.

Estimation pour 27 ans × 12 mois (≈ 352 dossiers) : un PROPFIND par dossier,
8 en parallèle → ~44 vagues. En LAN (build local, Nextcloud à la maison) :
quelques secondes. En WAN (fonction Scaleway → Nextcloud distant), avec
~0,2–0,5 s par requête : **environ 30 s à 2 min** pour le listing complet,
plus quelques secondes de parsing XML (~25 000 entrées ≈ 8 Mo). Le cache rend
ensuite les builds instantanés. Pense à vérifier le **timeout de la fonction**
(300 s par défaut, réglable dans la console) au cas où ton Nextcloud serait lent.

### 4. Premier build manuel (optionnel, pour voir tout de suite)

```bash
# 0. Une seule fois : installer le package (rend la commande photos-site-build dispo)
source .venv/bin/activate        # ou: python3 -m venv .venv && source .venv/bin/activate
pip install -e .

cat > ~/.config/photos-site.env <<'EOF'   # chmod 600 !
NC_URL=https://cloud.example.org/remote.php/dav/files/<user>
NC_USER=<user>
NC_TOKEN=<mot-de-passe-app>
SITE_PASSWORD=<mot-de-passe-du-site>
S3_BUCKET=<nom-exact-du-bucket-imprimé-par-setup_bucket.py>
S3_REGION=fr-par
SCW_ACCESS_KEY=...
SCW_SECRET_KEY=...
EOF
chmod 600 ~/.config/photos-site.env
photos-site-build --dry-run      # voir le plan sans rien uploader
photos-site-build                # build réel du jour
```

Le fichier env est cherché dans cet ordre : `--env-file` > `~/.config/photos-site.env`
> `.env` à la racine du repo. Lance avec `-v` pour voir quel fichier est chargé :
`Fichier env chargé : /home/.../.config/photos-site.env (7 variables)`.
Les variables exportées dans le shell (ex. `SCW_ACCESS_KEY`) prennent le dessus
sur le fichier. Lignes `export KEY=VALUE` acceptées. Sans installation du package,
équivalent : `PYTHONPATH=src python3 -m photos_site --dry-run`.

## Développement local

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest          # tests unitaires (aucun serveur requis ; test crypto croisé Node si node est présent)
ruff check .    # lint
```

Servir le dossier `site/` en local pour voir la page (le manifeste viendra du bucket,
ou d'un build local avec un petit serveur S3 mocké — voir `tests/test_build.py`) :

```bash
python3 -m http.server -d site 8000   # http://localhost:8000 (WebCrypto exige du HTTPS ou localhost)
```

## Structure

```
site/                  page statique (index.html, style.css, app.js) — uploadée telle quelle dans le bucket
src/photos_site/
  config.py            variables d'environnement
  months.py            mois en français (« 07 » -> « Juillet »)
  nextcloud.py         WebDAV (listing récursif, GET) + OCS (lien public lecture seule)
  manifest.py          tirage du jour (seed = date) + chiffrement AES-GCM (PBKDF2)
  images.py            WebP ≤ 1600 px + LQIP (Pillow), repli sur l'original
  s3.py                client S3 (boto3, endpoint Scaleway)
  build.py             orchestration : daily (copie dans le bucket) / feed (liens Nextcloud)
  cli.py               `photos-site-build`
  handler.py           handler Scaleway Serverless Function (cron)
deploy/
  bucket-policy.json   GetObject public, pas de ListBucket
  setup_bucket.py      création/config du bucket (boto3)
  build_function_zip.sh zip déployable sur Serverless Functions
tests/                 tests unitaires + build avec fakes + test crypto croisé Python/Node
```

## Changements par rapport à l'ancienne app

- **Gradio/Cloud Run supprimés** : plus de runtime permanent, plus de téléchargement
  de 12 photos à chaque démarrage — le tirage est seedé par la date, donc stable
  toute la journée (l'ancienne app re-tirait au hasard à chaque redémarrage).
- **Auth basique Gradio remplacée** par le déverrouillage par mot de passe côté page
  (manifeste chiffré), adapté à l'hébergement statique.
- **Lecture des dossiers `YYYY/MM`** directement depuis Nextcloud (même arborescence
  que `triphotos`), libellés « Juillet 2024 » comme avant.
- **Images optimisées** (WebP ≤ 1600 px + placeholder flou) : la page charge vite,
  y compris en 4G mobile ; la page est responsive (une colonne, `viewport`, images
  en `width: 100%`, `aspect-ratio` quand connu pour éviter les sauts de mise en page).
- **Feed infini optionnel** (`MODE=feed`) : plus de limite de 12, chargement
  paresseux au scroll.
