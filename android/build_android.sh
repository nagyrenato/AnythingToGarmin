#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -z "${JAVA_HOME:-}" && -d "$HOME/.local/jdk-17" ]]; then
  export JAVA_HOME="$HOME/.local/jdk-17"
  export PATH="$JAVA_HOME/bin:$PATH"
fi
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"

PROXY_FLAGS=()
parse_proxy_flags() {
  local proto="$1"
  local url="$2"
  [[ -z "$url" ]] && return 0
  url="${url#http://}"
  url="${url#https://}"
  url="${url%%/*}"
  local creds=""
  if [[ "$url" == *@* ]]; then
    creds="${url%@*}"
    url="${url#*@}"
  fi
  local host="${url%:*}"
  local port="${url##*:}"
  if [[ -n "$host" && -n "$port" && "$host" != "$port" ]]; then
    PROXY_FLAGS+=("-D${proto}.proxyHost=${host}" "-D${proto}.proxyPort=${port}")
    if [[ -n "$creds" ]]; then
      PROXY_FLAGS+=("-D${proto}.proxyUser=${creds%%:*}" "-D${proto}.proxyPassword=${creds#*:}")
    fi
  fi
}

parse_proxy_flags "http" "${HTTP_PROXY:-${http_proxy:-}}"
parse_proxy_flags "https" "${HTTPS_PROXY:-${https_proxy:-}}"
NO_PROXY_VAL="${NO_PROXY:-${no_proxy:-}}"
if [[ -n "$NO_PROXY_VAL" ]]; then
  NON_PROXY_HOSTS="${NO_PROXY_VAL//,/|}"
  PROXY_FLAGS+=("-Dhttp.nonProxyHosts=${NON_PROXY_HOSTS}" "-Dhttps.nonProxyHosts=${NON_PROXY_HOSTS}")
fi

EXTRA_CA="${SSL_CERT_FILE:-${NODE_EXTRA_CA_CERTS:-}}"
if [[ -n "$EXTRA_CA" && -r "$EXTRA_CA" && -f "${JAVA_HOME:-}/lib/security/cacerts" ]]; then
  CA_HASH="$(sha256sum "$EXTRA_CA" | cut -c1-12)"
  CUSTOM_TRUSTSTORE="/tmp/atg_cacerts_${CA_HASH}.jks"
  if [[ ! -f "$CUSTOM_TRUSTSTORE" ]]; then
    cp "$JAVA_HOME/lib/security/cacerts" "${CUSTOM_TRUSTSTORE}.tmp"
    chmod u+w "${CUSTOM_TRUSTSTORE}.tmp"
    "$JAVA_HOME/bin/keytool" -importcert -noprompt -trustcacerts \
      -alias "env-extra-ca-${CA_HASH}" \
      -file "$EXTRA_CA" \
      -keystore "${CUSTOM_TRUSTSTORE}.tmp" \
      -storepass changeit >/dev/null 2>&1 || true
    mv "${CUSTOM_TRUSTSTORE}.tmp" "$CUSTOM_TRUSTSTORE"
  fi
  PROXY_FLAGS+=(
    "-Djavax.net.ssl.trustStore=${CUSTOM_TRUSTSTORE}"
    "-Djavax.net.ssl.trustStorePassword=changeit"
  )
fi

export GRADLE_OPTS="${GRADLE_OPTS:-} -Djava.net.preferIPv4Stack=true ${PROXY_FLAGS[*]:-}"
cd "$SCRIPT_DIR"
exec ./gradlew ${PROXY_FLAGS[@]+"${PROXY_FLAGS[@]}"} "$@"
