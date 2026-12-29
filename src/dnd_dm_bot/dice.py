"""Deterministic D&D dice roller supporting standard RPG notation.

Supported syntax examples:
- 1d20, d20, 2d6+3, 1d8-1
- 2d20kh1 (advantage / keep highest 1)
- 2d20kl1 (disadvantage / keep lowest 1)
- 4d6dl1 (drop lowest 1, e.g., stat rolling)
- 4d6dh1 (drop highest 1)
- Compound expressions: 1d20+1d4+5, 2d6+1d8+4
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

_TOKEN_RE = re.compile(
    r"(?P<sign>[+-]?)\s*(?:(?P<count>\d*)d(?P<sides>\d+)(?:(?P<mod_op>kh|kl|dh|dl)(?P<mod_val>\d+))?|(?P<const>\d+))",
    re.IGNORECASE,
)

MAX_DICE_COUNT = 100
MAX_DICE_SIDES = 1000


@dataclass(frozen=True)
class DiceTermResult:
    sign: int
    raw_token: str
    rolls: tuple[int, ...]
    kept: tuple[int, ...]
    dropped: tuple[int, ...]
    sides: int | None  # None for flat constant
    subtotal: int


@dataclass(frozen=True)
class DiceRollResult:
    expression: str
    total: int
    terms: tuple[DiceTermResult, ...]
    is_crit: bool = False
    is_fumble: bool = False

    def format_short(self) -> str:
        """Return a concise human-readable breakdown."""
        parts: list[str] = []
        for idx, term in enumerate(self.terms):
            prefix = ""
            if idx == 0:
                prefix = "-" if term.sign < 0 else ""
            else:
                prefix = " - " if term.sign < 0 else " + "

            if term.sides is None:
                parts.append(f"{prefix}{abs(term.subtotal)}")
            else:
                if term.dropped:
                    kept_str = ", ".join(str(v) for v in term.kept)
                    dropped_str = ", ".join(f"~~{v}~~" for v in term.dropped)
                    parts.append(f"{prefix}[{kept_str}, {dropped_str}]")
                else:
                    rolls_str = ", ".join(str(v) for v in term.rolls)
                    parts.append(f"{prefix}[{rolls_str}]")

        tag = ""
        if self.is_crit:
            tag = " 🌟 **NAT 20!**"
        elif self.is_fumble:
            tag = " 💀 **NAT 1!**"
        return f"`{self.expression}` → {''.join(parts)} = **{self.total}**{tag}"

    def to_dict(self) -> dict:
        return {
            "expression": self.expression,
            "total": self.total,
            "is_crit": self.is_crit,
            "is_fumble": self.is_fumble,
            "summary": self.format_short(),
            "terms": [
                {
                    "token": t.raw_token,
                    "sign": t.sign,
                    "rolls": list(t.rolls),
                    "kept": list(t.kept),
                    "dropped": list(t.dropped),
                    "subtotal": t.subtotal,
                }
                for t in self.terms
            ],
        }


def roll_dice(expression: str, rng: random.Random | None = None) -> DiceRollResult:
    """Parse and roll a D&D dice expression."""
    cleaned = expression.strip().lower()
    if not cleaned:
        raise ValueError("กรุณาระบุสูตรลูกเต๋า เช่น 1d20+5 หรือ 2d20kh1")

    # Shorthand aliases for advantage/disadvantage
    if cleaned in ("adv", "advantage"):
        cleaned = "2d20kh1"
    elif cleaned in ("dis", "disadv", "disadvantage"):
        cleaned = "2d20kl1"

    compact = re.sub(r"\s*([+-])\s*", r"\1", cleaned)
    if re.search(r"\s", compact):
        raise ValueError(f"รูปแบบสูตรลูกเต๋าไม่ถูกต้อง (มีช่องว่างคั่นโดยไม่มีเครื่องหมาย + หรือ -): '{expression}'")
    pos = 0
    terms: list[DiceTermResult] = []
    rand = rng or random.SystemRandom()

    while pos < len(compact):
        match = _TOKEN_RE.match(compact, pos)
        if not match or match.end() == pos:
            raise ValueError(f"รูปแบบสูตรลูกเต๋าไม่ถูกต้อง: '{expression}' (ตำแหน่ง '{compact[pos:]}')")

        sign_str = match.group("sign")
        if pos > 0 and not sign_str:
            raise ValueError(f"รูปแบบสูตรลูกเต๋าไม่ถูกต้อง (ขาดเครื่องหมาย + หรือ -): '{expression}'")
        sign = -1 if sign_str == "-" else 1

        const_str = match.group("const")
        if const_str is not None:
            val = int(const_str)
            terms.append(
                DiceTermResult(
                    sign=sign,
                    raw_token=match.group(0),
                    rolls=(),
                    kept=(),
                    dropped=(),
                    sides=None,
                    subtotal=sign * val,
                )
            )
        else:
            count = int(match.group("count")) if match.group("count") else 1
            sides = int(match.group("sides"))
            if count < 1 or count > MAX_DICE_COUNT:
                raise ValueError(f"จำนวนลูกเต๋าต้องอยู่ระหว่าง 1 ถึง {MAX_DICE_COUNT}")
            if sides < 2 or sides > MAX_DICE_SIDES:
                raise ValueError(f"จำนวนหน้าลูกเต๋าต้องอยู่ระหว่าง 2 ถึง {MAX_DICE_SIDES}")

            rolls = [rand.randint(1, sides) for _ in range(count)]
            mod_op = (match.group("mod_op") or "").lower()
            mod_val = int(match.group("mod_val")) if match.group("mod_val") else 0

            kept = list(rolls)
            dropped: list[int] = []

            if mod_op:
                if mod_val < 0 or mod_val > count:
                    raise ValueError(f"ค่าตัวคัดลูกเต๋า ({mod_op}{mod_val}) เกินจำนวนลูกเต๋า ({count})")
                indexed = list(enumerate(rolls))
                if mod_op == "kh":
                    keep_idx = {i for i, _ in sorted(indexed, key=lambda x: x[1], reverse=True)[:mod_val]}
                elif mod_op == "kl":
                    keep_idx = {i for i, _ in sorted(indexed, key=lambda x: x[1])[:mod_val]}
                elif mod_op == "dh":
                    drop_idx = {i for i, _ in sorted(indexed, key=lambda x: x[1], reverse=True)[:mod_val]}
                    keep_idx = {i for i, _ in indexed if i not in drop_idx}
                else:  # dl
                    drop_idx = {i for i, _ in sorted(indexed, key=lambda x: x[1])[:mod_val]}
                    keep_idx = {i for i, _ in indexed if i not in drop_idx}

                kept = [v for i, v in indexed if i in keep_idx]
                dropped = [v for i, v in indexed if i not in keep_idx]

            subtotal = sign * sum(kept)
            terms.append(
                DiceTermResult(
                    sign=sign,
                    raw_token=match.group(0),
                    rolls=tuple(rolls),
                    kept=tuple(kept),
                    dropped=tuple(dropped),
                    sides=sides,
                    subtotal=subtotal,
                )
            )

        pos = match.end()

    total = sum(t.subtotal for t in terms)

    # Detect natural 20 / natural 1 on single kept d20 checks
    d20_terms = [t for t in terms if t.sides == 20 and len(t.kept) == 1 and t.sign > 0]
    is_crit = len(d20_terms) == 1 and d20_terms[0].kept[0] == 20
    is_fumble = len(d20_terms) == 1 and d20_terms[0].kept[0] == 1

    return DiceRollResult(
        expression=compact,
        total=total,
        terms=tuple(terms),
        is_crit=is_crit,
        is_fumble=is_fumble,
    )
