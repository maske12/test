"""Regroupement des annonces en double.

Une même chose est souvent postée sur plusieurs plateformes (et republiée
plusieurs fois sur la même). Sans regroupement, le classement final est noyé
sous dix fois la même annonce.

Deux annonces sont considérées identiques si leurs titres se recoupent
largement, que leurs prix sont quasi identiques, et qu'elles ne sont pas à
l'autre bout du pays l'une de l'autre.
"""

from __future__ import annotations

from collections import defaultdict

from .models import Offer, significant_tokens

TITLE_SIMILARITY = 0.62
PRICE_TOLERANCE = 0.05  # 5 %
DISTANCE_TOLERANCE_KM = 8.0


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """Recouvrement de deux ensembles de mots, 0 (rien) à 1 (identiques)."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def same_item(left: Offer, right: Offer) -> bool:
    """Les deux annonces portent-elles vraisemblablement sur le même objet ?"""
    if left.uid == right.uid:
        return True
    if jaccard(significant_tokens(left.title), significant_tokens(right.title)) < TITLE_SIMILARITY:
        return False

    # Sur une même plateforme, deux vendeurs distincts sont deux offres
    # concurrentes, pas un doublon — même produit, même prix, mais on ne doit
    # surtout pas les fusionner: ce sont elles qui font le prix du marché.
    if left.source == right.source and left.seller_name and right.seller_name:
        if left.seller_name != right.seller_name:
            return False

    lp, rp = left.price, right.price
    if lp is None or rp is None:
        if lp is not rp:  # l'un a un prix, l'autre non
            return False
    else:
        reference = max(lp, rp, 1.0)
        if abs(lp - rp) / reference > PRICE_TOLERANCE:
            return False

    if left.distance_km is not None and right.distance_km is not None:
        if abs(left.distance_km - right.distance_km) > DISTANCE_TOLERANCE_KM:
            return False
    return True


def deduplicate(offers: list[Offer]) -> list[Offer]:
    """Renvoie un représentant par objet, ses doublons rangés dans `duplicates`.

    Le représentant est l'annonce la moins chère livraison comprise; à prix
    égal, la mieux renseignée (photos, description).

    Chaque annonce est comparée au *représentant* d'un groupe, jamais à un de
    ses membres: sans cela, deux annonces trop différentes pour se ressembler
    finissent réunies par une troisième qui ressemble aux deux, et le
    regroupement s'emballe de proche en proche.
    """
    index: dict[str, list[int]] = defaultdict(list)
    representatives: list[Offer] = []
    members: list[list[Offer]] = []

    # Les moins chères et les mieux renseignées mènent leur groupe.
    for offer in sorted(offers, key=_representative_rank):
        tokens = significant_tokens(offer.title)
        candidates: set[int] = set()
        for token in tokens:
            candidates.update(index[token])

        joined = next(
            (i for i in sorted(candidates) if same_item(representatives[i], offer)), None
        )
        if joined is None:
            joined = len(representatives)
            representatives.append(offer)
            members.append([])
            for token in tokens:
                index[token].append(joined)
        else:
            members[joined].append(offer)

    for representative, duplicates in zip(representatives, members):
        representative.duplicates = duplicates
        if duplicates:
            representative.flags.append(f"{len(duplicates) + 1} annonces identiques regroupées")
    return representatives


def _representative_rank(offer: Offer) -> tuple:
    """Moins cher d'abord, puis le plus détaillé, puis le plus récent."""
    price = offer.total_price if offer.total_price is not None else float("inf")
    age = offer.age_days if offer.age_days is not None else 9_999.0
    return (price, -offer.images_count, -len(offer.description), age)
