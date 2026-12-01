#!/bin/sh
set -eu
printf 'Remove GameCode and its local credentials and hand-offs? [y/N] '
read -r answer
case "$answer" in
  y|Y) ;;
  *) exit 0 ;;
esac
sudo /bin/rm -rf '/Applications/GameCode'
sudo /usr/sbin/pkgutil --forget com.gamecode.assessment
/bin/rm -rf "$HOME/Library/Application Support/GameCode"
