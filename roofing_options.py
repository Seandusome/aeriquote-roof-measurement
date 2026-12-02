"""Independent validation of alternatives against ONE saved roof snapshot."""
from decimal import InvalidOperation
from pricing_integrity import pricing_error, number


def options_error(payload):
    quote = payload.get('quote') or {}
    if 'roofingOptions' not in quote:
        return ''  # Historical records keep the original single-price path.
    options = quote['roofingOptions']
    if quote.get('businessType') != 'roofing':
        return 'Roofing options are only available for roofing estimates.'
    if not isinstance(options, list) or not 1 <= len(options) <= 3:
        return 'Use one to three roofing options.'
    ids = set()
    for option in options:
        if not isinstance(option, dict):
            return 'Invalid roofing option.'
        identifier = option.get('id')
        if not isinstance(identifier, str) or not identifier or len(identifier) > 128 or identifier in ids:
            return 'Every roofing option needs a unique identifier.'
        ids.add(identifier)
        for key, limit in [('name', 120), ('description', 4000)]:
            value = option.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                return 'Complete the name and description for every roofing option.'
        pricing = option.get('pricing')
        if not isinstance(pricing, dict):
            return 'Every roofing option needs complete pricing.'
        if 'rate' in option:
            try:
                if number(option['rate']) != number(pricing.get('price')):
                    return 'Roofing option rate does not match its pricing.'
            except (ValueError, TypeError, InvalidOperation):
                return 'Complete the price for every roofing option.'
        # Only the rate varies. Shared extras, taxes and promotion cannot drift.
        for key in ('mode', 'disc', 'gst', 'pst', 'extraAmount', 'extraDescription', 'estimatePeriod'):
            if pricing.get(key) != payload['pricing'].get(key):
                return 'Roofing options must use the same tax, promotion and additional-service settings.'
        candidate = dict(payload, pricing=pricing, total_price=pricing.get('total'))
        error = pricing_error(candidate)
        if error:
            return 'Roofing option: ' + error
    if options[0]['id'] != 'default' or options[0]['pricing'] != payload['pricing']:
        return 'The default option must match the estimate reference price, never a sum of alternatives.'
    return ''


def contains_alternatives(value):
    """Compatibility check only; does not authorize access or change records."""
    if isinstance(value, dict):
        options = value.get('roofingOptions')
        return (isinstance(options, list) and len(options) > 1) or any(contains_alternatives(v) for v in value.values())
    return isinstance(value, list) and any(contains_alternatives(v) for v in value)
