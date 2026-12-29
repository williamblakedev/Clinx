"""What a unit measures, and exact conversion between units that measure the same thing.

Only powers of ten are converted. Mass to molar (mg/dL to mmol/L) needs the molecule's weight and a different
code, so it is never done here. A unit that isn't recognised gives no verdict: it is neither a match nor a conflict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Unit:
    kind: str
    factor: Decimal  # multiply by this to reach the kind's base unit
    ucum: str


_PREFIX = {"": "1", "d": "1e-1", "c": "1e-2", "m": "1e-3", "u": "1e-6", "n": "1e-9", "p": "1e-12", "f": "1e-15"}
_VOLUME = {"l": "1", "dl": "1e-1", "ml": "1e-3", "ul": "1e-6", "mm3": "1e-6", "cmm": "1e-6", "nl": "1e-9", "pl": "1e-12",
           "fl": "1e-15"}
_FIXED = {
    "%": ("fraction", "1e-2", "%"), "percent": ("fraction", "1e-2", "%"),
    "l/l": ("fraction", "1", "L/L"), "mmol/mol": ("molar_fraction", "1", "mmol/mol"),
    "fl": ("cell_volume", "1", "fL"), "pg": ("cell_mass", "1", "pg"),
    "s": ("time", "1", "s"), "sec": ("time", "1", "s"), "secs": ("time", "1", "s"), "seconds": ("time", "1", "s"),
    "mm/h": ("sedimentation", "1", "mm/h"), "mm/hr": ("sedimentation", "1", "mm/h"),
    "mg/mmol": ("mass_molar_ratio", "1", "mg/mmol"), "g/mol": ("mass_molar_ratio", "1", "g/mol"),
    "mg/g": ("mass_ratio", "1e-3", "mg/g"), "ug/mg": ("mass_ratio", "1e-3", "ug/mg"),
    "mmol/mol{creat}": ("molar_ratio", "1e-3", "mmol/mol{creat}"),
    "ph": ("ph", "1", "[pH]"), "units": ("ph", "1", "[pH]"), "[ph]": ("ph", "1", "[pH]"),
    "mmhg": ("pressure", "1", "mm[Hg]"), "mm[hg]": ("pressure", "1", "mm[Hg]"), "kpa": ("pressure_si", "1", "kPa"),
    "mosm/kg": ("osmolality", "1", "mosm/kg"), "mmol/kg": ("osmolality", "1", "mosm/kg"),
    "/hpf": ("per_field", "1", "/[HPF]"), "#/hpf": ("per_field", "1", "/[HPF]"), "/[hpf]": ("per_field", "1", "/[HPF]"),
}
_ACTIVITY = {"u": "1", "iu": "1", "[iu]": "1", "mu": "1e-3", "miu": "1e-3", "m[iu]": "1e-3", "uu": "1e-6", "uiu": "1e-6",
             "u[iu]": "1e-6", "ku": "1e3", "kiu": "1e3", "k[iu]": "1e3"}


def _clean(unit: str) -> str:
    u = unit.strip().replace("µ", "u").replace("μ", "u").replace("²", "2").replace("³", "3").replace("⁹", "9")
    u = u.replace("×", "x").replace("¹²", "12").replace("₂", "2").replace("mcg", "ug").lower()
    u = re.sub(r"\s*/\s*", "/", u.strip("()[] ") if u.strip("()[] ") in ("ph",) else u)
    return re.sub(r"\s+", "", u).replace("litre", "l").replace("liter", "l")


def parse(unit: str | None) -> Unit | None:
    if not unit or not unit.strip():
        return None
    u = _clean(unit)
    if u in _FIXED:
        kind, factor, ucum = _FIXED[u]
        return Unit(kind, Decimal(factor), ucum)
    if re.fullmatch(r"ml/min(/\{?1[.,]73_?(m2|sqm|m\^2)\}?)?", u):
        return Unit("filtration_per_area", Decimal(1), "mL/min/{1.73_m2}") if "73" in u else Unit("filtration", Decimal(1), "mL/min")
    # Cell counts: 10*9/L, x10^9/L, 10e9/L, K/uL, 10*3/uL, #/uL, /uL
    # "109/L" is 10^9/L with the superscript lost. "1000/uL" is a plain thousand.
    u = re.sub(r"^x?1,?000/", "10*3/", u)
    m = re.fullmatch(r"(?:x?10(?:[*^e]([1-9]\d?)|(?=(?:3|6|9|12)/)(\d{1,2}))|(k|m|thou|mil|#)|)/(l|ul|ml|mm3|cmm)", u)
    if m:
        marked, bare, word, volume = m.groups()
        power = marked or bare
        count = Decimal(10) ** int(power) if power else Decimal({"k": "1e3", "thou": "1e3", "m": "1e6", "mil": "1e6"}.get(word, "1"))
        ucum_volume = {"l": "L", "ml": "mL"}.get(volume, "uL")
        return Unit("count_conc", count / Decimal(_VOLUME[volume]), f"10*{power}/{ucum_volume}" if power else
                    {"k": "10*3/uL", "thou": "10*3/uL", "m": "10*6/uL", "mil": "10*6/uL"}.get(word, f"/{ucum_volume}"))
    m = re.fullmatch(r"([a-z\[\]]+)/(l|dl|ml|ul|nl|pl)", u)
    if not m:
        return None
    top, volume = m.groups()
    per = Decimal(_VOLUME[volume])
    volume_ucum = volume[:-1] + "L"
    if top in _ACTIVITY:
        name = {"u": "U", "mu": "mU", "ku": "kU", "uu": "uU"}.get(top) or top.replace("[", "").replace("]", "").replace("iu", "[IU]")
        return Unit("activity_conc", Decimal(_ACTIVITY[top]) / per, f"{name}/{volume_ucum}")
    for base, kind in (("mol", "molar_conc"), ("eq", "charge_conc"), ("g", "mass_conc")):
        prefix = top.removesuffix(base)
        if top.endswith(base) and prefix in _PREFIX:
            return Unit(kind, Decimal(_PREFIX[prefix]) / per, f"{prefix}{base}/{volume_ucum}")
    return None


# The kinds of unit each LOINC property can be reported in. A property that isn't listed is not checked.
_PROPERTY_KINDS = {
    "MCnc": {"mass_conc"}, "SCnc": {"molar_conc", "charge_conc"}, "NCnc": {"count_conc"},
    "CCnc": {"activity_conc"}, "ACnc": {"activity_conc", "fraction"},
    "MFr": {"fraction"}, "NFr": {"fraction"}, "VFr": {"fraction"}, "SFr": {"fraction", "molar_fraction"}, "CFr": {"fraction"},
    "EntMeanVol": {"cell_volume"}, "EntMass": {"cell_mass"}, "EntMCnc": {"mass_conc", "fraction"},
    "Time": {"time"}, "ArVRat": {"filtration_per_area"}, "VRat": {"filtration", "filtration_per_area"}, "Sedimentation Rate": {"sedimentation"},
    "MRto": {"mass_ratio", "mass_molar_ratio", "fraction"}, "SRto": {"molar_ratio", "mass_molar_ratio", "fraction"},
    "PPres": {"pressure", "pressure_si"}, "LsCnc": {"ph"}, "Osmol": {"osmolality"}, "Naric": {"per_field"},
}


# Properties whose units are not interchangeable: HbA1c in mmol/mol and in % are different scales with different codes.
_ONLY_ITS_OWN = {"SFr", "VRat"}


def fits(unit: str | None, prop: str, usual: str = "") -> bool | None:
    """True or False when both are understood, otherwise None. `usual` is the code's own example units."""
    parsed, kinds = parse(unit), _PROPERTY_KINDS.get(prop)
    if prop in _ONLY_ITS_OWN and (own := {k.kind for u in usual.split(";") if (k := parse(u))}):
        kinds = own
    return None if parsed is None or kinds is None else parsed.kind in kinds


_NUMBER = re.compile(r"\s*([<>]=?|≤|≥)?\s*(-?\d+(?:\.\d+)?)\s*")


def convert(value: str | None, unit: str | None, target: str | None) -> tuple[str, str] | None:
    """(value, UCUM unit) in the target unit, or None if it can't be converted exactly. Keeps "<" and ">"."""
    source, wanted = parse(unit), parse(target)
    m = _NUMBER.fullmatch(value or "")
    if source is None or wanted is None or m is None or source.kind != wanted.kind:
        return None
    ratio = source.factor / wanted.factor
    places = ratio.adjusted()
    if ratio != Decimal(1).scaleb(places):
        return None
    # Moving the decimal point adds no precision: "13.20 g/dL" is "132.0 g/L".
    text = format(Decimal(m.group(2)).scaleb(places), "f")
    return f"{m.group(1) or ''}{text}", wanted.ucum
