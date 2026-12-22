#!/bin/sh
# Run the capability's checks inside its own image: the same Python, the
# same Firefox and the same text recognition it runs with.  Nothing here
# talks to a real site: the pages are stand-ins served inside the test
# process (tests/site.py).
#
#   scripts/test.sh                      build the image, check format and lint, run every test
#   scripts/test.sh tests.test_actions   run one module (arguments go to unittest)
set -eu

root="$(cd "$(dirname "$0")/.." && pwd)"
image="${WEB_TEST_IMAGE:-selu-cap-web-browser:test}"

docker build -q -t "$image" "$root/capabilities/web-browser/container" >/dev/null

if [ "$#" -eq 0 ]; then
    checks='python -m ruff format --check --no-cache . && python -m ruff check --no-cache . &&'
    set -- discover -s tests -t .
else
    checks=''
fi

# The repository is mounted read-only; the generated gRPC stubs come from
# the image (/app), the code under test from the checkout.
docker run --rm \
    -v "$root:/repo:ro" \
    -w /repo/capabilities/web-browser/container \
    -e PYTHONPATH=/app:/tmp/dev \
    -e PYTHONDONTWRITEBYTECODE=1 \
    --entrypoint sh \
    "$image" \
    -c "pip install -q --disable-pip-version-check --target /tmp/dev -r requirements-dev.txt && $checks"' python -m unittest "$@"' sh "$@"
