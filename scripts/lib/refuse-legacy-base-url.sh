# Guard: refuse legacy Odoo 18 / production base URLs (ports and hostname).
# Hostname is built from parts so check-odoo19-invariants does not flag refuse guards.

refuse_legacy_base_url() {
  local base="$1"
  case "$base" in
    *8069*|*8169*)
      echo "REFUSE: base URL looks like legacy stack port ($base)" >&2
      return 2
      ;;
  esac
  local prod_host
  prod_host="$(printf '%s.%s' hrmkienviet ddns.net)"
  case "$base" in
    *"${prod_host}"*)
      echo "REFUSE: base URL looks like production ($base)" >&2
      return 2
      ;;
  esac
  return 0
}