#!/bin/sh
# Test the native verifier with an ephemeral signing key and detached signatures.
set -eu
test "$#" -gt 0 || { echo "usage: test_openpgp.sh TEST_COMMAND [ARGS...]" >&2; exit 2; }
umask 077
fixture=$(mktemp -d)
export GNUPGHOME="$fixture/gnupg"
export TOMORI_TEST_SIGNED_DIR="$fixture"
export TOMORI_TEST_GPGV
TOMORI_TEST_GPGV=$(command -v gpgv)
mkdir "$GNUPGHOME"
cleanup() {
    gpgconf --homedir "$GNUPGHOME" --kill gpg-agent || :
    rm -rf -- "$fixture"
}
trap cleanup EXIT
key=ci-signing-fixture@example.invalid
gpg_ci() {
    gpg --no-options --batch --no-tty --pinentry-mode loopback --passphrase '' \
        --agent-program "$(command -v gpg-agent)" "$@"
}
gpg_ci --quick-generate-key "$key" ed25519 sign 1d
gpg_ci --export "$key" > "$fixture/trust.gpg"
printf '%s\n' '{"lot":"test bench"}' > "$fixture/document"
gpg_ci --local-user "$key" --output "$fixture/document.sig" --detach-sign "$fixture/document"
gpg_ci --local-user "$key" --textmode --output "$fixture/text.sig" --detach-sign "$fixture/document"
test_name=qualification::tests::real_openpgp_fixture
if ! "$@" --ignored --exact "$test_name" > "$fixture/result"; then
    cat "$fixture/result" >&2
    exit 1
fi
cat "$fixture/result"
grep -Fqx "test $test_name ... ok" "$fixture/result"
