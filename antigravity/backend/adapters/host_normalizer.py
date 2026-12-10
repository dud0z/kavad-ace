"""
숙주(host) 원문 → 17개 표준 카테고리 정규화 (FR-1-03, CNF-03).

- 단어 경계 매칭: 'pigeon'이 'pig'(Swine)로, 'laboratory'가 'rat'(Rodent)로 오분류되지 않는다.
- 긴 구(phrase) 우선: 'cattle egret'(조류)이 'cattle'(Bovine)보다 먼저 매칭된다.
- 우선순위: Run 수동 보정(manual) > 프로파일 규칙(profile) > 기본 규칙(default) > 표준명 일치(standard)
- 매칭되지 않으면 Other/Unknown + rule='unmapped' 로 표시해 연구자 보정 대상으로 보고한다.
"""
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Optional, Tuple

from config import STANDARD_HOST_CATEGORIES, UNKNOWN_HOST_CATEGORY

DEFAULT_RULES: Dict[str, str] = {
    # Human
    "human": "Human", "homo sapiens": "Human", "patient": "Human",
    # Avian-Domestic
    "chicken": "Avian-Domestic", "gallus": "Avian-Domestic", "gallus gallus": "Avian-Domestic",
    "poultry": "Avian-Domestic", "turkey": "Avian-Domestic", "meleagris gallopavo": "Avian-Domestic",
    "domestic duck": "Avian-Domestic", "domestic goose": "Avian-Domestic", "quail": "Avian-Domestic",
    "guinea fowl": "Avian-Domestic", "backyard poultry": "Avian-Domestic",
    # Avian-Wild
    "wild duck": "Avian-Wild", "wild bird": "Avian-Wild", "wild goose": "Avian-Wild",
    "mallard": "Avian-Wild", "anas platyrhynchos": "Avian-Wild", "swan": "Avian-Wild", "cygnus": "Avian-Wild",
    "gull": "Avian-Wild", "larus": "Avian-Wild", "teal": "Avian-Wild", "goose": "Avian-Wild",
    "avian": "Avian-Wild", "bird": "Avian-Wild", "eagle": "Avian-Wild", "falcon": "Avian-Wild",
    "hawk": "Avian-Wild", "owl": "Avian-Wild", "crow": "Avian-Wild", "heron": "Avian-Wild",
    "egret": "Avian-Wild", "cattle egret": "Avian-Wild", "pelican": "Avian-Wild", "shorebird": "Avian-Wild",
    # Swine
    "swine": "Swine", "pig": "Swine", "hog": "Swine", "porcine": "Swine", "sus scrofa": "Swine", "boar": "Swine",
    # Bovine
    "bovine": "Bovine", "cow": "Bovine", "cattle": "Bovine", "dairy cattle": "Bovine", "dairy cow": "Bovine",
    "bos taurus": "Bovine", "calf": "Bovine",
    # Equine
    "horse": "Equine", "equine": "Equine", "donkey": "Equine", "equus caballus": "Equine",
    # Camelid
    "camel": "Camelid", "camelid": "Camelid", "camelus": "Camelid",
    "camelus dromedarius": "Camelid", "camelus bactrianus": "Camelid",
    "dromedary": "Camelid", "bactrian": "Camelid", "alpaca": "Camelid",
    "llama": "Camelid", "vicugna": "Camelid", "guanaco": "Camelid",
    # Canine & Feline
    "canine": "Canine", "dog": "Canine", "canis lupus familiaris": "Canine", "canis familiaris": "Canine",
    "feline": "Feline", "cat": "Feline", "domestic cat": "Feline", "felis catus": "Feline",
    "tiger": "Feline", "leopard": "Feline", "lion": "Feline", "panthera": "Feline",
    # Bat
    "bat": "Bat", "chiroptera": "Bat",
    # Rodent
    "mouse": "Rodent", "mice": "Rodent", "rat": "Rodent", "rodent": "Rodent",
    "mus musculus": "Rodent", "rattus": "Rodent",
    # Mustelid
    "ferret": "Mustelid", "mink": "Mustelid", "otter": "Mustelid", "mustela": "Mustelid",
    "mustelid": "Mustelid", "neovison vison": "Mustelid",
    # Marine Mammal
    "seal": "Marine Mammal", "harbor seal": "Marine Mammal", "phoca": "Marine Mammal",
    "sea lion": "Marine Mammal", "whale": "Marine Mammal", "dolphin": "Marine Mammal", "walrus": "Marine Mammal",
    # Primate
    "primate": "Primate-NonHuman", "monkey": "Primate-NonHuman", "macaque": "Primate-NonHuman",
    "macaca": "Primate-NonHuman", "chimpanzee": "Primate-NonHuman",
    # Environment & Lab
    "environment": "Environment", "environmental": "Environment", "water": "Environment",
    "air": "Environment", "feces": "Environment", "soil": "Environment", "surface": "Environment",
    "egg": "Lab/Recombinant", "cell culture": "Lab/Recombinant", "vero": "Lab/Recombinant",
    "mdck": "Lab/Recombinant", "laboratory": "Lab/Recombinant", "recombinant": "Lab/Recombinant",
    "synthetic construct": "Lab/Recombinant",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def host_key(raw: Optional[str]) -> str:
    """비교/그룹핑용 정규화 키: 소문자 영숫자 토큰을 공백으로 연결 ('Dairy-Cattle ' → 'dairy cattle')."""
    return " ".join(_TOKEN_RE.findall((raw or "").lower()))


@dataclass(frozen=True)
class HostMatch:
    category: str
    rule: str                 # manual | profile | default | standard | unmapped | empty
    matched: Optional[str] = None


@lru_cache(maxsize=64)
def _compile(rules: Tuple[Tuple[str, str], ...]) -> Tuple[Tuple[str, str], ...]:
    compiled = [(host_key(phrase), category) for phrase, category in rules if host_key(phrase)]
    # 토큰 수가 많은(더 구체적인) 구부터, 같으면 긴 문자열부터
    compiled.sort(key=lambda pc: (-len(pc[0].split()), -len(pc[0])))
    return tuple(compiled)


def _as_tuple(rules: Optional[Dict[str, str]]) -> Tuple[Tuple[str, str], ...]:
    if not rules:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in rules.items() if v in STANDARD_HOST_CATEGORIES))


def normalize_host(
    raw_host: Optional[str],
    profile_rules: Optional[Dict[str, str]] = None,
    overrides: Optional[Dict[str, str]] = None,
) -> HostMatch:
    key = host_key(raw_host)
    if not key:
        return HostMatch(UNKNOWN_HOST_CATEGORY, "empty")

    if overrides and key in overrides and overrides[key] in STANDARD_HOST_CATEGORIES:
        return HostMatch(overrides[key], "manual", key)

    padded = f" {key} "
    for rule_name, rules in (("profile", _as_tuple(profile_rules)), ("default", _as_tuple(DEFAULT_RULES))):
        for phrase, category in _compile(rules):
            if f" {phrase} " in padded:
                return HostMatch(category, rule_name, phrase)

    for std in STANDARD_HOST_CATEGORIES:
        if host_key(std) == key:
            return HostMatch(std, "standard", key)

    return HostMatch(UNKNOWN_HOST_CATEGORY, "unmapped")
