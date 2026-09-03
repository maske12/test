"""Ce qui fait qu'une offre est « une bonne affaire ».

Le prix seul ne suffit pas: le moins cher est souvent un lot de pièces à
300 km. Le score combine cinq composantes, toutes ramenées entre 0 et 1, et
conserve leur détail pour que le rapport puisse justifier chaque classement.

Le prix de référence n'est pas une valeur absolue: il est recalculé pour
*cette* recherche à partir des annonces comparables trouvées, ce qui rend le
score valable sur n'importe quel type de produit sans base de données.
"""

from __future__ import annotations

import math
import statistics

from .dedupe import jaccard
from .models import Condition, Offer, significant_tokens

WEIGHTS = {
    "prix": 0.45,
    "distance": 0.20,
    "état": 0.12,
    "fraîcheur": 0.13,
    "fiabilité": 0.10,
}

#: au-delà de cette remise, la composante prix est au maximum
MAX_DISCOUNT = 0.60
#: recoupement de titres minimal pour entrer dans le groupe de comparaison
PEER_SIMILARITY = 0.42
MIN_PEERS = 4
#: en dessous de cette fraction du prix de référence, l'annonce est suspecte
SUSPICIOUS_RATIO = 0.30
#: composante prix imposée aux annonces suspectes, et coefficient appliqué au total
SUSPICIOUS_PRICE_COMPONENT = 0.30
SUSPICIOUS_PENALTY = 0.70
#: coefficient appliqué quand la référence vient de toute la recherche
WEAK_REFERENCE_DAMPING = 0.55


def reference_price(offer: Offer, population: list[Offer]) -> tuple[float | None, int, bool]:
    """Prix médian des annonces comparables, avec sa solidité.

    Renvoie `(référence, nombre d'observations, référence spécifique)`. Une
    référence est dite spécifique quand elle vient d'annonces au titre proche,
    donc du même produit. Sinon c'est la médiane de toute la recherche: encore
    utile pour repérer une aberration, mais pas pour affirmer une remise, car
    la recherche mélange des produits de gammes différentes.
    """
    tokens = significant_tokens(offer.title)
    peers = [
        other.total_price
        for other in population
        if other.uid != offer.uid
        and other.total_price is not None
        and jaccard(tokens, significant_tokens(other.title)) >= PEER_SIMILARITY
    ]
    if len(peers) >= MIN_PEERS:
        return statistics.median(peers), len(peers), True

    everything = [
        o.total_price for o in population if o.total_price is not None and o.uid != offer.uid
    ]
    if len(everything) >= MIN_PEERS:
        return statistics.median(everything), len(everything), False
    return None, 0, False


def price_component(offer: Offer, reference: float | None, specific: bool = True) -> float:
    """Position du prix face à la référence, sur une échelle symétrique.

    0.5 au prix du marché, 1 à −60 %, 0 à +60 %. L'échelle doit descendre sous
    la neutralité: sans cela une annonce au prix du marché et une autre à
    +80 % obtiennent la même note de prix, et c'est la fraîcheur ou la
    proximité qui décide — un outil de bonnes affaires finit alors par mettre
    en tête l'annonce la plus chère de la liste.
    """
    price = offer.total_price
    if price is None or reference is None or reference <= 0:
        return 0.5  # sans point de comparaison, on reste neutre
    discount = (reference - price) / reference
    value = max(0.0, min(1.0, 0.5 + discount / (2 * MAX_DISCOUNT)))
    if not specific:
        # Comparé à toute la recherche plutôt qu'au même produit: le signal
        # existe, mais il ne mérite ni de propulser ni d'enterrer une annonce.
        value = 0.5 + (value - 0.5) * WEAK_REFERENCE_DAMPING
    return value


def distance_component(offer: Offer, radius_km: float | None) -> float:
    """1 sur place, 0 à la limite du rayon accepté."""
    distance = offer.distance_km
    if distance is None:
        # Objet expédié: pas de trajet, mais pas d'essai avant achat non plus.
        return 0.55 if offer.shipping_available else 0.4
    if radius_km:
        return max(0.0, 1.0 - distance / radius_km)
    return 1.0 / (1.0 + distance / 25.0)


def freshness_component(offer: Offer) -> float:
    """Une annonce récente est encore disponible; une vieille, rarement."""
    age = offer.age_days
    if age is None:
        return 0.5
    return math.exp(-age / 14.0)


def trust_component(offer: Offer) -> float:
    """Signaux de sérieux: photos, description, vendeur identifié."""
    score = 0.0
    score += 0.4 if offer.images_count >= 3 else 0.25 if offer.images_count >= 1 else 0.0
    score += 0.3 if len(offer.description) >= 120 else 0.15 if offer.description else 0.0
    score += 0.15 if offer.seller_name else 0.0
    score += 0.15 if offer.price is not None else 0.0
    return min(1.0, score)


def score_offer(offer: Offer, population: list[Offer], radius_km: float | None = None) -> Offer:
    """Calcule le score de l'annonce et l'annote sur place."""
    reference, observations, specific = reference_price(offer, population)
    offer.reference_price = round(reference, 2) if reference else None

    price = offer.total_price
    # Le même seuil sert à récompenser une remise et à dénoncer une aberration:
    # une référence assez solide pour l'un l'est aussi pour l'autre.
    suspicious = (
        reference is not None
        and observations >= MIN_PEERS
        and price is not None
        and price < reference * SUSPICIOUS_RATIO
    )

    components = {
        # Un prix invraisemblable n'est pas une bonne affaire, c'est un signal
        # d'alerte: on cesse de le récompenser plutôt que de le porter en tête.
        "prix": (
            SUSPICIOUS_PRICE_COMPONENT
            if suspicious
            else price_component(offer, reference, specific)
        ),
        "distance": distance_component(offer, radius_km),
        "état": offer.condition.quality,
        "fraîcheur": freshness_component(offer),
        "fiabilité": trust_component(offer),
    }
    total = sum(components[k] * w for k, w in WEIGHTS.items())

    if suspicious:
        # Trop beau pour être vrai: lot de pièces, arnaque, ou mauvais modèle.
        offer.suspicious = True
        offer.flags.append("prix anormalement bas — à vérifier avant de se déplacer")
        total *= SUSPICIOUS_PENALTY
    if offer.condition is Condition.FOR_PARTS:
        offer.flags.append("vendu pour pièces")

    offer.score_breakdown = {k: round(v, 3) for k, v in components.items()}
    offer.score = round(total * 100, 1)
    return offer


def rank(
    offers: list[Offer],
    radius_km: float | None = None,
    population: list[Offer] | None = None,
) -> list[Offer]:
    """Score toutes les annonces puis les classe, meilleure affaire en tête.

    `population` est l'échantillon sur lequel se lit le prix du marché. Il doit
    être fourni *avant* regroupement des doublons: le regroupement réduit la
    liste affichée, mais chaque annonce retirée reste une observation de prix
    utile, et s'en priver fausse la référence sur les petites recherches.
    """
    reference_set = population if population is not None else offers
    for offer in offers:
        score_offer(offer, reference_set, radius_km)
    return sorted(offers, key=lambda o: (-o.score, o.total_price or float("inf")))
