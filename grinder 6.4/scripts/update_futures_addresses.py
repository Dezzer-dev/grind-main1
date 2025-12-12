import json
from copy import deepcopy
from pathlib import Path


PREFIXES = ['1000000', '100000', '10000', '1000', '000']


def normalize_name(name: str | None) -> str:
    if not name:
        return ''
    result = name.strip().upper()
    for prefix in PREFIXES:
        if result.startswith(prefix):
            return result[len(prefix):]
    return result


def main() -> None:
    root = Path('all_futures_new_format.json')
    data = json.loads(root.read_text(encoding='utf-8'))
    tokens = data.get('tokens', [])

    # Reset defaults
    for token in tokens:
        token['address'] = 'FUTURES'
        token['chain'] = 'FUTURES'

    extra_path = Path('tokens.json')
    if extra_path.exists():
        extra_tokens = json.loads(extra_path.read_text(encoding='utf-8')).get('tokens', [])
    else:
        extra_tokens = []

    metadata_map = {}
    for override in extra_tokens:
        name = override.get('name')
        address = (override.get('address') or '').strip()
        if not name or not address or address.upper() == 'FUTURES':
            continue
        normalized = normalize_name(name)
        metadata_map[normalized] = override

    token_map = {normalize_name(token.get('name')): token for token in tokens if token.get('name')}

    for normalized, override in metadata_map.items():
        target = token_map.get(normalized)
        if target is None:
            tokens.append(deepcopy(override))
            continue

        address = override.get('address')
        if address:
            target['address'] = address

        chain = override.get('chain')
        if chain:
            target['chain'] = chain

        description = override.get('description')
        if description:
            target['description'] = description

    root.write_text(json.dumps({'tokens': tokens}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()

