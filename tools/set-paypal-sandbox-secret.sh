#!/usr/bin/env bash
set +x
set -euo pipefail

destination=${1:?Usage: set-paypal-sandbox-secret.sh /private/path/paypal-sandbox.env}
case "$destination" in
  /*/paypal-sandbox.env) ;;
  *) printf '%s\n' 'Use an absolute path ending in /paypal-sandbox.env.' >&2; exit 2 ;;
esac
umask 077
read -r -s -p 'Black Metal Buddha Sandbox client secret: ' secret </dev/tty
printf '\n' >&2
if [[ ! "$secret" =~ ^[[:alnum:]_-]+$ ]]; then
  printf '%s\n' 'The secret is empty or contains unexpected characters.' >&2
  exit 2
fi
temp=$(mktemp -- "${destination}.XXXXXX")
trap 'rm -f -- "$temp"' EXIT
{
  printf '%s\n' 'PAYPAL_ENVIRONMENT=sandbox'
  printf '%s\n' 'PAYPAL_CLIENT_ID=BAAX9bMsJIOMTGlX5CLG5KVRQvXRCAhdO2rrtqDUnvC39rMa3Q6vRwDYeC7qQtbDGnF5iHonrZh2Q5TLFA'
  printf '%s\n' 'PAYPAL_MERCHANT_ID=9WQXDE3VX4L52'
  printf 'PAYPAL_CLIENT_SECRET=%s\n' "$secret"
} > "$temp"
unset secret
mv -T -- "$temp" "$destination"
printf 'Saved sandbox settings to %s with mode 0600.\n' "$destination"
