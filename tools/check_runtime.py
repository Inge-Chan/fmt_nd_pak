"""Check that the Noesis files in the repository are the pinned ones; nothing is changed."""

import argparse
import json
import sys

from noesis_runtime import REPOSITORY_ROOT, RuntimeCheckError, check_runtime


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    arguments = parser.parse_args(argv)
    try:
        result = check_runtime(REPOSITORY_ROOT)
    except (RuntimeCheckError, OSError, ValueError) as error:
        print("ERROR:", error, file=sys.stderr)
        return 1
    if arguments.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("Noesis %s: %s" % (result["version"], result["runtime"]))
        print("PASS: %d files, %d bytes match runtime.lock.json; %d plugin files are present"
              % (result["distribution"]["files"], result["distribution"]["bytes"], len(result["plugin"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
