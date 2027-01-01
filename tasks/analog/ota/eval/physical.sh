set -eu
export PDK_ROOT=/foss/pdks PDK=sky130A
T=$PDK_ROOT/$PDK/libs.tech
cp /task/design/ota.spice .
python3 /task/eval/layout.py
magic -dnull -noconsole -rcfile "$T/magic/sky130A.magicrc" /task/eval/extract.tcl >magic.log 2>&1
netgen -batch lvs "layout.spice ota" "ota.spice ota" "$T/netgen/sky130A_setup.tcl" lvs.log -json >netgen.log 2>&1
