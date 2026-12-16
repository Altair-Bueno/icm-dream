from decimal import ROUND_HALF_UP, Decimal

RETRY_ATTEMPTS = 3


def format_weight(kilograms):
    return str(Decimal(kilograms).quantize(Decimal("0.01"), ROUND_HALF_UP))
