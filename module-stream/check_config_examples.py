#!/usr/bin/env python3
"""check_config_examples.py -- every key=value in module-stream/
config-examples/*.txt must be a key main.c's config parser accepts.
Exit 0 = PASS."""
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    with open(os.path.join(HERE, "source", "main.c")) as f:
        src = f.read()
    known = set(re.findall(r'strcasecmp\(key, "(\w+)"\)', src))
    bad, n = [], 0
    for path in sorted(glob.glob(os.path.join(HERE, "config-examples", "*.txt"))):
        with open(path) as f:
            for i, raw in enumerate(f, 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                key = line.split("=", 1)[0].strip()
                n += 1
                if "=" not in line or key not in known:
                    bad.append("%s:%d: %s" % (os.path.basename(path), i, raw.strip()))
    if bad or not n:
        print("FAIL config-examples:", *bad, sep="\n  ")
        return 1
    print("PASS config-examples: %d settings, all keys known to main.c (%d keys)"
          % (n, len(known)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
