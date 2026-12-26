#!/usr/bin/env bash
# shellcheck disable=SC2034,SC2154  # variables/helpers come from community-scripts build.func
_cs_boot="${COMMUNITY_SCRIPTS_CORE_DIR:-$(dirname "${BASH_SOURCE[0]}")/../../core}/core/build.func"
# shellcheck disable=SC1090
source "$_cs_boot" 2>/dev/null || source <(curl -fsSL "${COMMUNITY_SCRIPTS_CORE_URL:-https://raw.githubusercontent.com/community-scripts/core/main}/core/build.func")
# Copyright (c) 2021-2026 community-scripts ORG
# Author: Lucky12348
# License: MIT | https://github.com/community-scripts/ProxmoxVE/raw/main/LICENSE
# Source: https://github.com/Lucky12348/Backup-Orchestrator-for-Proxmox
#
# DRAFT for community-scripts (DevScripts first, per their CONTRIBUTING.md).
# Not tested against the community-scripts helpers: see scripts/community/README.md.

APP="Proxmox Backup Orchestrator"
var_tags="${var_tags:-backup;proxmox}"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-2048}"
var_disk="${var_disk:-8}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_unprivileged="${var_unprivileged:-1}"

header_info "$APP"
variables
color
catch_errors

function update_script() {
  header_info
  check_container_storage
  check_container_resources
  if [[ ! -d /opt/pbo ]]; then
    msg_error "No ${APP} Installation Found!"
    exit
  fi

  # The updater shipped with PBO, the same as the one of the reference install and
  # of the web UI: checksum, room, one update at a time, never during a backup,
  # automatic rollback. An older install does not have the command yet.
  UPDATER=/usr/local/bin/pbo-update
  [[ -x "$UPDATER" ]] || UPDATER=/opt/pbo/scripts/install/pbo-update.sh
  if ! bash "$UPDATER"; then
    msg_error "The update did not go through, see the reason above."
    exit 1
  fi
  msg_ok "Updated successfully!"
  exit
}

start
build_container
description

msg_ok "Completed successfully!\n"
echo -e "${CREATING}${GN}${APP} setup has been successfully initialized!${CL}"
echo -e "${INFO}${YW} Open it to start the setup wizard:${CL}"
echo -e "${TAB}${GATEWAY}${BGN}https://${IP}${CL}"
