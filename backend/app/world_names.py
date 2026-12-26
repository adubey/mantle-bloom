"""Default world names in exoplanet style: a planet-free star name plus a lowercase
discovery letter (#597), or a confirmed exoplanet within RFC 0025's parameter bounds."""

import random
from collections.abc import Collection

# Sun-like stars with no known (confirmed) planets, kept separate from EXOPLANET_NAMES
# so this pool stays planet-free (#640). Every entry below was checked against
# the NASA Exoplanet Archive's confirmed-planets table (`pscomppars`, distinct
# hostnames, October 2026) two ways: directly, and by cross-identifying all SIMBAD
# aliases for each entry against the same hostname list -- hostnames use discovery
# catalogs (TOI, K2), so a bare HD-number check misses hosts like TOI-5789. That
# alias-aware check ruled out lookalikes carrying planets despite twin status
# (16 Cygni B, HD 42618, HD 141004, HD 45184, HD 168009 and HD 191785 itself),
# a duplicate (HIP 79672 is 18 Scorpii), debated cases (59 Virginis) and
# unconfirmed candidates (Alpha Centauri A), all left out. Solar-twin/analog
# status follows the usual literature lists. The claim can go stale with new
# discoveries; re-run both checks before extending this list.
STAR_NAMES: tuple[str, ...] = (
    "18 Scorpii",
    "HD 98618",
    "HIP 56948",
    "HIP 100963",
    "HIP 73815",
    "HD 143436",
    "HD 44594",
    "HD 162826",
    "HD 10307",
    "HD 34411",
    "HD 138573",
    "HD 135101",
    "HD 150248",
    "HD 197027",
    "HD 76151",
    "Sigma Draconis",
    "HD 142373",
    "HD 110897",
    "HD 207129",
    "HD 30495",
    "HD 158633",
    "61 Ursae Majoris",
    "36 Ursae Majoris",
    "HD 72905",
    "Kappa Ceti",
    "HD 39587",
    "HD 56124",
    "HD 76440",
    "HD 9986",
    "HD 73350",
    "HD 187237",
    "HD 19632",
    "37 Geminorum",
    "Beta Canum Venaticorum",
)

# Confirmed exoplanets checked against the NASA Exoplanet Archive (2026-12-25) whose
# radius (0.4-2.5 R_Earth), host star temperature (2500-15000 K), and orbital period
# (0.1-20 Earth years, ~36.5-7305 d) sit within RFC 0025's bounds. Surface gravity is
# omitted as a hard filter because many transit planets only have mass upper limits.
# Several entries >= 1.8 R_Earth (e.g. Kepler-22 b, Kepler-443 b, Kepler-155 c,
# Kepler-174 d, Kepler-1653 b) are likely sub-Neptunes rather than rocky worlds, and
# Kepler-186 f / Kepler-452 b carry controversial archive flags. Removed after archive
# review: HD 40307 g (2.56 R_Earth estimated, > 2.5 limit), Tau Ceti e (false positive),
# and Tau Ceti f (controversial, unmeasured radius). Short-period M-dwarf worlds like
# TRAPPIST-1 e (6.1 d) and Proxima Centauri b (11.2 d) are omitted because they sit
# below the 0.1-year floor.
EXOPLANET_NAMES: tuple[str, ...] = (
    "Kepler-186 f",
    "Kepler-442 b",
    "Kepler-62 e",
    "Kepler-62 f",
    "Kepler-452 b",
    "Kepler-22 b",
    "Kepler-296 f",
    "Kepler-283 c",
    "Kepler-1229 b",
    "Kepler-1544 b",
    "Kepler-1606 b",
    "Kepler-1638 b",
    "Kepler-1652 b",
    "Kepler-174 d",
    "Kepler-69 c",
    "Kepler-443 b",
    "Kepler-1410 b",
    "Kepler-1653 b",
    "Kepler-155 c",
    "TOI-700 d",
    "K2-3 d",
)

# Chance that a fresh default world draws from the real habitable-range exoplanets pool
# rather than pairing a planet-free Sun-like star with a discovery letter.
EXOPLANET_PICK_PROBABILITY = 0.35

# Discovery letters start at "b" ("a" is the star itself); c/d/e come up more
# often so a fresh world sounds like a mid-system planet (#597).
LETTER_WEIGHTS: tuple[tuple[str, int], ...] = (
    ("b", 1),
    ("c", 3),
    ("d", 3),
    ("e", 3),
    ("f", 1),
    ("g", 1),
)


def _draw_candidate(draw: random.Random, letters: list[str], weights: list[int]) -> str:
    if draw.random() < EXOPLANET_PICK_PROBABILITY:
        return draw.choice(EXOPLANET_NAMES)
    return f"{draw.choice(STAR_NAMES)} {draw.choices(letters, weights=weights)[0]}"


def default_world_name(used: Collection[str] = (), rng: random.Random | None = None) -> str:
    """A name like "18 Scorpii d" or "Kepler-442 b", avoiding every name in `used` (#597)."""
    draw = rng if rng is not None else random.Random()
    letters = [letter for letter, _ in LETTER_WEIGHTS]
    weights = [weight for _, weight in LETTER_WEIGHTS]
    for _ in range(100):
        name = _draw_candidate(draw, letters, weights)
        if name not in used:
            return name
    # Deterministically check the remaining unused names before adding a numeral suffix.
    for exoplanet in EXOPLANET_NAMES:
        if exoplanet not in used:
            return exoplanet
    for star in STAR_NAMES:
        for letter in letters:
            candidate = f"{star} {letter}"
            if candidate not in used:
                return candidate
    # Unreachable in practice (hundreds of combinations): suffix a numeral
    # rather than looping forever once every combination is taken.
    n = 2
    while True:
        name = f"{draw.choice(STAR_NAMES)} {draw.choices(letters, weights=weights)[0]} {n}"
        if name not in used:
            return name
        n += 1
