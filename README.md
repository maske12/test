# offers — l'agent qui trouve les bonnes affaires près de chez toi

Un agent en ligne de commande qui interroge **Leboncoin, Vinted, eBay et
Facebook Marketplace** en parallèle, filtre par **distance autour du point de
ton choix**, regroupe les annonces republiées sur plusieurs plateformes, et
classe le tout par « c'est vraiment une bonne affaire ».

```
offers search "vélo électrique" --near Lyon --radius 30 --max-price 900 --html reports/velo.html
```

```
vélo électrique — 34 offre(s) autour de Lyon · rayon 30 km (6.2s)

  #  Score      Prix   Écart    Dist.  État           Source       Annonce
  1     78     520 €    -36%     2 km  très bon état  leboncoin    Moustache Samedi 27 (+facebook)
  2     71     610 €    -25%    11 km  bon état       leboncoin    Decathlon Elops 920 batterie neuve
  3     64     680 €    -16%    envoi  comme neuf     ebay         VTC électrique Nakamura E-City
  4     41      95 €    -88%     4 km  non précisé    facebook     Vélo électrique
  ! Vélo électrique: prix anormalement bas — à vérifier avant de se déplacer

  ✓ leboncoin: 60 récupérée(s), 22 retenue(s) (2.1s)
  ✓ vinted: 41 récupérée(s), 5 retenue(s) (1.4s)
  ✓ ebay: 60 récupérée(s), 9 retenue(s) (0.9s)
  ✗ facebook: désactivée par défaut — …
```

---

## Ce que fait l'agent

1. **Géocode ton point de départ** — une ville, un code postal ou une adresse
   complète (API Adresse du gouvernement français, Nominatim en secours).
2. **Interroge les plateformes en parallèle**, chacune isolée : une source
   bloquée ou en panne dégrade le résultat, elle ne l'annule jamais.
3. **Mesure la distance réelle** de chaque annonce, en géocodant à la demande
   celles qui ne donnent qu'une ville.
4. **Regroupe les doublons** entre plateformes (le même vélo posté sur
   Leboncoin *et* Marketplace n'apparaît qu'une fois, au meilleur prix).
5. **Calcule un prix de référence** propre à *ta* recherche : la médiane des
   annonces comparables trouvées. Pas de base de données à maintenir, ça
   marche sur n'importe quel produit.
6. **Classe et explique** : chaque annonce a un score sur 100 et son détail.

### Comment le score est calculé

| Composante | Poids | Ce qu'elle mesure |
|---|---|---|
| Prix | 45 % | Écart au prix médian des annonces comparables (−60 % = maximum) |
| Distance | 20 % | 1 sur place, 0 à la limite de ton rayon |
| Fraîcheur | 13 % | Décroissance sur ~2 semaines : une vieille annonce est souvent déjà vendue |
| État | 12 % | Neuf → pour pièces |
| Fiabilité | 10 % | Photos, description, vendeur identifié |

Une annonce à moins de 30 % du prix de référence n'est **pas** propulsée en
tête : c'est presque toujours un lot de pièces, un mauvais modèle ou une
arnaque. Elle est signalée et rétrogradée, pas cachée.

---

## Installation

```bash
git clone https://github.com/maske12/test.git && cd test
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# optionnel, pour les sources qui exigent un vrai navigateur
pip install -e '.[browser]' && playwright install chromium
```

Puis, si tu veux enregistrer tes réglages et tes recherches habituelles :

```bash
cp config.example.toml config.toml
```

---

## Les quatre plateformes, sans enrobage

| Source | Filtre par rayon | Ce qu'il faut savoir |
|---|---|---|
| **Leboncoin** | ✅ natif (lat/lng + rayon) | La meilleure source locale. Protégée par DataDome : l'appel direct passe parfois, souvent non. Utilise `--browser`. |
| **Vinted** | ❌ | API JSON non officielle mais stable. Tout part en colis : pas de notion de distance, les annonces sont marquées « expédition ». Le prix affiché inclut la protection acheteur. |
| **eBay** | ✅ retrait en main propre | La seule source pleinement officielle. Demande une clé d'application gratuite (`EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET`). La plus fiable dans la durée. |
| **Facebook Marketplace** | ✅ natif | **Désactivée par défaut.** Voir ci-dessous. |

### Leboncoin : quand ça bloque

```bash
offers search "vélo" --near Lyon --radius 25 --browser
```

`--browser` charge le site dans Chromium puis émet la requête depuis la page,
avec les cookies anti-bot valides. C'est plus lent, mais ça passe. Si même le
navigateur est refusé, l'agent te le dit explicitement au lieu de rendre une
liste vide silencieuse.

### Facebook Marketplace : ce que ça implique

Il n'existe aucune API publique. La seule voie possible est un navigateur
connecté avec **ton** compte, ce qui :

- contrevient aux conditions d'utilisation de Facebook ;
- peut faire limiter ou suspendre ton compte ;
- casse dès que Facebook change son interface.

La source est donc inactive tant que tu ne passes pas `--enable-facebook`, et
exige une session enregistrée au préalable :

```bash
offers fb-login              # ouvre un navigateur, tu te connectes toi-même
offers search "vélo" --near Lyon --radius 20 --enable-facebook
```

Aucun mot de passe ne transite par l'outil : seule la session du navigateur
est écrite dans `fb-auth.json` (fichier local, ignoré par git). À toi de
décider si le jeu en vaut la chandelle — les trois autres sources fonctionnent
très bien sans.

---

## Utilisation

### Une recherche ponctuelle

```bash
offers search "perceuse Bosch 18V" \
  --near 69003 --radius 15 \
  --min-price 40 --max-price 150 \
  --condition neuf --condition comme-neuf \
  --exclude batterie --exclude "sans chargeur" \
  --no-pro \
  --sources leboncoin,ebay \
  --html reports/perceuse.html --open
```

| Option | Effet |
|---|---|
| `--near` | Ville, code postal ou adresse de référence |
| `--radius` | Rayon maximal en km |
| `--min-price` / `--max-price` | Bornes de prix |
| `--condition` | `neuf`, `comme-neuf`, `tres-bon`, `bon`, `correct`, `pieces` (répétable) |
| `--exclude` | Mot rédhibitoire (répétable) |
| `--no-pro` | Particuliers uniquement |
| `--no-shipping` | Ignorer ce qui n'est qu'expédiable |
| `--sources` | Liste séparée par des virgules |
| `--limit` | Annonces récupérées par source (défaut 60) |
| `--html` / `--json` | Écrire un rapport / un export |
| `--top` | Lignes affichées en console (défaut 20) |
| `--config` | Autre fichier de configuration (accepté avant ou après la sous-commande) |

### Des recherches enregistrées

Dans `config.toml` :

```toml
[defaults]
near = "Lyon"
radius_km = 30

[[searches]]
name = "velo"
keywords = "vélo électrique"
exclude = ["pièces", "cassé", "trottinette"]
max_price = 900
radius_km = 20
```

```bash
offers searches            # ce qui est enregistré
offers run velo            # rejoue la recherche
offers run velo --new-only # uniquement ce qui est apparu depuis le dernier passage
```

La ligne de commande a priorité sur la recherche enregistrée, qui a priorité
sur `[defaults]`.

### Surveillance continue

```bash
offers watch velo --interval 30m
```

Chaque passage ne signale que les **nouveautés** et les **baisses de prix** ;
le reste est silencieux. L'historique vit dans `offers.db` (SQLite), une ligne
par annonce et par recherche. `offers forget velo` remet le compteur à zéro.

Pour un vrai suivi en tâche de fond, une entrée cron suffit :

```cron
*/30 * * * * cd ~/offers && .venv/bin/offers run velo --new-only --json reports/velo.json
```

### Le rapport HTML

`--html reports/velo.html` produit une page autonome : photo, prix, écart au
prix de référence, distance, état, plateformes où l'annonce a été retrouvée,
et la décomposition du score en barres. Elle s'adapte au thème clair/sombre et
au mobile. `--open` l'ouvre directement.

`examples/demo_report.py` en génère un exemplaire à partir de données fictives,
sans aucun appel réseau — pratique pour voir le rendu avant de configurer quoi
que ce soit.

---

## Ajouter une plateforme

Une plateforme = une sous-classe de `Source` qui renvoie des `Offer`. Tout le
reste (distance, doublons, score, rapport) est déjà en place.

```python
# src/offers/sources/ma_plateforme.py
from ..models import Offer
from .base import Source

class MaPlateformeSource(Source):
    name = "ma-plateforme"
    label = "Ma Plateforme"
    supports_radius = True

    def availability(self):
        return bool(self.settings.get("api_key")), "clé d'API manquante"

    def search(self, query):
        ...
        yield Offer(source=self.name, source_id=..., title=..., price=..., url=...)
```

Puis ajoute la classe au tuple de `src/offers/sources/registry.py`. Les
réglages viennent de `[sources.ma-plateforme]` dans `config.toml`.

---

## Architecture

```
src/offers/
  models.py     Offer, SearchQuery, Condition, GeoPoint — le vocabulaire commun
  net.py        client HTTP: retries, débit limité, détection des murs anti-bot
  geo.py        géocodage (avec cache disque) et calcul des distances
  sources/      un adaptateur par plateforme, tous derrière la même interface
  dedupe.py     regroupement des annonces identiques
  scoring.py    prix de référence et score en cinq composantes
  pipeline.py   orchestration parallèle, isolation des pannes
  storage.py    SQLite: ce qui a déjà été vu, pour n'alerter que sur du neuf
  report.py     console (rich), HTML (jinja2), JSON
  cli.py        interface en ligne de commande
```

## Tests

```bash
pip install -e '.[dev]' && pytest
```

113 tests, entièrement hors ligne : les réponses des plateformes sont des
fixtures, le géocodage et le réseau sont simulés.

---

## Limites connues, dites franchement

- **Rien n'est garanti dans la durée.** Trois des quatre sources reposent sur
  des points d'entrée non contractuels. eBay est la seule à ne pas pouvoir
  disparaître du jour au lendemain.
- **Le prix de référence est relatif à la recherche**, pas une cote. Sur une
  recherche à moins de 4 annonces comparables, il n'est pas calculé du tout et
  la composante prix reste neutre.
- **Vinted n'a pas de distance.** C'est du colis, point.
- **Le regroupement des doublons est heuristique.** Deux annonces au titre
  proche et au prix proche sont fusionnées ; deux vendeurs distincts sur une
  même plateforme ne le sont jamais.
- **Facebook Marketplace ne donne ni l'état ni la date** sur ses cartes de
  résultat : ces composantes du score y restent neutres.
- **Un refus de proxy et un blocage de plateforme se présentent tous deux
  comme un `403`.** L'agent les distingue : un tunnel refusé indique une
  politique réseau locale, pas une protection anti-bot à contourner.
- **Le géocodage passe par des services externes** (API Adresse, Nominatim).
  S'ils sont injoignables, l'agent le dit clairement au lieu de prétendre que
  ton adresse n'existe pas, et ne met jamais l'échec en cache.
- Sois raisonnable sur les fréquences. `--interval 30m` est largement
  suffisant pour ne rien rater ; toutes les minutes, tu te feras bloquer.
