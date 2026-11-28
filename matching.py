"""Rank fixed-price quotes with prices in 0.001 CNY and times in UTC milliseconds."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Intent:
    id: int
    side: str
    quantity: int
    limit_mills: int
    expires_ms: int
    allow_partial: bool = False
    status: str = "PUBLISHED"
    filled_quantity: int = 0
    reserved_quantity: int = 0


@dataclass(frozen=True)
class Quote:
    id: int
    intent_id: int
    price_mills: int
    quantity: int
    submitted_ms: int
    expires_ms: int
    status: str = "ACTIVE"
    allow_partial: bool = True


@dataclass(frozen=True)
class RankedQuote:
    quote: Quote
    recommended_quantity: int


@dataclass(frozen=True)
class MatchResult:
    available_quantity: int
    matches: list[RankedQuote]
    uncovered_quantity: int


def rank_quotes(intent: Intent, quotes: list[Quote], now_ms: int) -> MatchResult:
    if (
        intent.side not in ("BUY", "SELL")
        or intent.quantity <= 0
        or intent.limit_mills <= 0
        or min(intent.filled_quantity, intent.reserved_quantity) < 0
    ):
        raise ValueError("Invalid intent")
    available = intent.quantity - intent.filled_quantity - intent.reserved_quantity
    if available < 0:
        raise ValueError("Filled and reserved quantities exceed intent quantity")
    if intent.status not in ("PUBLISHED", "MATCHING") or now_ms >= intent.expires_ms or not available:
        return MatchResult(available, [], available)

    price_direction = 1 if intent.side == "BUY" else -1
    eligible = [
        quote for quote in quotes
        if quote.intent_id == intent.id
        and quote.status == "ACTIVE"
        and quote.submitted_ms <= now_ms < quote.expires_ms
        and 0 < quote.price_mills
        and price_direction * quote.price_mills <= price_direction * intent.limit_mills
        and quote.quantity > 0
        and (intent.allow_partial or quote.quantity == available)
        and (quote.allow_partial or quote.quantity <= available)
    ]
    eligible.sort(key=lambda quote: (price_direction * quote.price_mills, quote.submitted_ms, quote.id))

    remaining = available
    ranked = []
    for quote in eligible:
        recommended = min(remaining, quote.quantity)
        if not quote.allow_partial and recommended < quote.quantity:
            recommended = 0
        ranked.append(RankedQuote(quote, recommended))
        remaining -= recommended
    return MatchResult(available, ranked, remaining)
