"""Approximate locations for West Bengal pincodes.

Used only when a typed address cannot be found by the geocoder but contains a
pincode. The point is the middle of the pincode area (a 4-digit prefix is
checked first, then the 3-digit district prefix), so it is good enough to
choose the right Mother Hub but not to navigate to a door.
"""

import re

# 4-digit prefixes first: finer than the district centre.
PINCODE_PREFIX_POINTS: dict[str, tuple[float, float]] = {
    "7211": (22.66, 87.74),  # Ghatal / Daspur / Chandrakona side of Paschim Medinipur
    "7212": (22.66, 87.74),
    "7213": (22.35, 87.32),  # Medinipur town side
    "7214": (22.35, 87.32),
    # 3-digit district prefixes
    "700": (22.57, 88.36),  # Kolkata
    "701": (22.57, 88.36),
    "711": (22.59, 88.31),  # Howrah
    "712": (22.90, 88.40),  # Hooghly
    "713": (23.40, 87.60),  # Bardhaman / Durgapur / Asansol
    "721": (22.40, 87.50),  # Paschim Medinipur
    "722": (23.23, 87.07),  # Bankura
    "723": (23.33, 86.36),  # Purulia
    "731": (23.90, 87.60),  # Birbhum
    "732": (25.01, 88.14),  # Malda
    "733": (25.60, 88.60),  # Dinajpur
    "734": (26.72, 88.40),  # Siliguri / Darjeeling
    "735": (26.52, 88.72),  # Jalpaiguri
    "736": (26.32, 89.45),  # Cooch Behar
    "741": (23.40, 88.50),  # Nadia
    "742": (24.18, 88.25),  # Murshidabad
    "743": (22.70, 88.60),  # North 24 Parganas
    "744": (22.20, 88.40),  # South 24 Parganas
}

_PINCODE = re.compile(r"(?<!\d)([1-9]\d{5})(?!\d)")


def extract_pincode(text: str) -> str | None:
    match = _PINCODE.search(text)
    return match.group(1) if match else None


def pincode_point(pincode: str) -> tuple[float, float] | None:
    for length in (4, 3):
        point = PINCODE_PREFIX_POINTS.get(pincode[:length])
        if point is not None:
            return point
    return None
