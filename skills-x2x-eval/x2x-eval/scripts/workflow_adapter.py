"""Independent stdlib entry for required migration planning and measured comparisons."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow_contract as contract


def unique(items):
    obj = dict(items)
    contract.require(len(items) == len(obj))
    return obj


if __name__ == "__main__":
    if sys.argv[1:] == ["--describe"]:
        print(json.dumps(dict(protocol=contract.PROTOCOL, actions=["plan", "evaluate"])))
    else:
        try:
            request = json.loads(sys.stdin.buffer.read(), object_pairs_hook=unique)
            print(json.dumps(contract.respond(request), allow_nan=False))
        except (ValueError, TypeError, KeyError, AttributeError):
            sys.exit("Invalid workflow assessment request")
