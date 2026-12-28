# Beállítás röviden

A rendszer kétóránként fut a GitHubon: naponta egyszer minden forrást
lekérdez, közben csak a látogatásszámokat frissíti (a GitHub az ütemezett
futásokat késleltetheti). A műszerfal:
`https://complexsystemsintelligence.github.io/metrics/`.
Titkos kulcs nélkül is működik a GitHub-csillag, a kiadási letöltés, a PyPI,
a conda és a Zenodo. A többi forrás egy-egy kulccsal kapcsolható be.

## A) Tároló és weboldal

1. Hozz létre nyilvános `metrics` tárolót a `ComplexSystemsIntelligence` fiókban, és töltsd fel ezt a kódot a `main` ágra.
2. Settings → Pages: *Deploy from a branch*, ág `main`, mappa `/docs`.
3. Settings → Actions → General → Workflow permissions: *Read and write permissions*.
4. Actions → *Collect metrics* → *Run workflow*: elindul az első gyűjtés.

## B) GitHub-forgalom (`GH_TRAFFIC_TOKEN`)

1. Lépj be `ComplexSystemsIntelligence`-ként: Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → *Generate new token*.
2. Név: `metrics-traffic`; lejárat: a leghosszabb engedélyezett (tegyél naptári emlékeztetőt a megújításra).
3. Resource owner: **ComplexSystemsIntelligence**.
4. Repository access: **All repositories**.
5. Repository permissions → **Administration: Read-only**. Mást ne adj.
6. Másold ki a tokent.
7. A `metrics` tárolóban: Settings → Secrets and variables → Actions → *New repository secret*, név `GH_TRAFFIC_TOKEN`, érték a token.

## C) Könyvolvasók (GoatCounter)

1. Regisztrálj: <https://www.goatcounter.com/signup>, kód például `abonyilab`.
2. Tedd be a számlálót a könyvekbe: `python tools/add_goatcounter.py <könyv-mappa> --site abonyilab`, majd commit és push a könyv tárolójában (részletek: `snippets/goatcounter.md`).
3. GoatCounterben: menü → *API* → *New API token*, pipáld be: **Read statistics**, mentsd, másold ki.
4. Két titok a `metrics` tárolóba: `GOATCOUNTER_SITE` = `abonyilab`, `GOATCOUNTER_TOKEN` = a token.

## D) abonyilab.com (Google Analytics és Search Console)

1. <https://console.cloud.google.com/> → új projekt, például `abonyilab-metrics`.
2. APIs & Services → Library: kapcsold be a **Google Analytics Data API**-t és a **Google Search Console API**-t.
3. IAM & Admin → Service accounts → *Create service account*, név `metrics-reader`, szerepkör nem kell.
4. A fióknál: Keys → *Add key* → *Create new key* → JSON. Letöltődik egy fájl.
5. Másold ki a fiók e-mail-címét (`metrics-reader@...iam.gserviceaccount.com`).
6. Google Analytics → Admin → *Property access management* (439259975) → *Add users*: ez az e-mail, szerep **Viewer**.
7. Search Console → abonyilab.com → Settings → *Users and permissions* → *Add user*: ez az e-mail, **Restricted**.
8. A `metrics` tárolóba új titok: `GOOGLE_SA_JSON`, értéke a JSON-fájl **teljes tartalma**. Utána a letöltött fájlt töröld a gépedről.
9. Ha kell, változók (Variables fül): `GA4_PROPERTY_ID` = `439259975`, `GSC_SITE_URL` = `sc-domain:abonyilab.com`.
10. GA4-ben: Admin → Data streams → webes stream → *Enhanced measurement*: legyen bekapcsolva az *Outbound clicks* és a *File downloads*.

## E) YouTube (`YOUTUBE_API_KEY`)

1. Google Cloud, ugyanaz a projekt: APIs & Services → Library → **YouTube Data API v3** → *Enable*.
2. APIs & Services → Credentials → *Create credentials* → *API key*.
3. *API restrictions*: csak a **YouTube Data API v3**. *Application restrictions*: *None*.
4. A `metrics` tárolóba új titok: `YOUTUBE_API_KEY`, értéke a kulcs.

## F) Ellenőrzés

1. Actions → *Collect metrics* → *Run workflow*.
2. A futás naplójában forrásonként látszik: `ok`, `skipped` (nincs kulcs) vagy `failed`.
3. Néhány perc múlva frissül a műszerfal.

## Jó tudni

- A GitHub csak 14 napnyi forgalmat őriz: az előzmény az első futástól épül.
- A PyPI-számokban benne vannak a gépi letöltések is (CI), ezért felső becslés.
- A conda-számláló késve, ugrásszerűen frissül; csak az összeg megbízható.
