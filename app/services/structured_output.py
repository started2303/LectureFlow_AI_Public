"""Lossless transport cleanup only; never complete truncated or ambiguous JSON."""
import json
import re


def parse_model_json(content):
    if not isinstance(content, str):
        raise ValueError('Qwen message content must be a JSON string')
    text = content.lstrip('\ufeff').strip()
    fence = re.fullmatch(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.S | re.I)
    if fence:
        text = fence[1].strip()

    def distinct(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON object key: ' + key)
            result[key] = value
        return result

    def invalid(value):
        raise ValueError('Non-finite JSON number: ' + value)

    return json.loads(text, object_pairs_hook=distinct, parse_constant=invalid)
