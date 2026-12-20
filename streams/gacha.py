import random
from .models import GachaChannel

RARITIES = [
    ("X", 300_000, 0.5),
    ("S+", 150_000, 1.5),
    ("S", 50_000, 6),
    ("A", 20_000, 12),
    ("B", 10_000, 30),
    ("C", 0, 50),
]


def rarity_of(subscriber_count):
    for name, border, _ in RARITIES:
        if subscriber_count >= border:
            return name
    return "C"


def rank_totals():
    totals = {name: 0 for name, _, _ in RARITIES}
    for count in GachaChannel.objects.values_list("subscriber_count", flat=True):
        totals[rarity_of(count)] += 1
    return totals


def draw():
    pools = {name: [] for name, _, _ in RARITIES}
    for channel in GachaChannel.objects.all():
        pools[rarity_of(channel.subscriber_count)].append(channel)

    candidates = [(name, weight) for name, _, weight in RARITIES if pools[name]]
    if not candidates:
        return None

    names = [name for name, _ in candidates]
    weights = [weight for _, weight in candidates]
    rarity = random.choices(names, weights=weights)[0]
    return random.choice(pools[rarity]), rarity
