from enum import StrEnum


class CaseStatus(StrEnum):
    CONFIRMED = "CONFIRMED"
    PENDING = "PENDING"


class Partition(StrEnum):
    TUNING = "TUNING"
    VALIDATION = "VALIDATION"


class ScorerType(StrEnum):
    RULE = "RULE"
    LLM_JUDGE = "LLM_JUDGE"
    TRAJECTORY = "TRAJECTORY"
    HUMAN = "HUMAN"
