set -eu
cd /out
export PYTHONPATH="/opt/chipleap/src:${PYTHONPATH:-}" PDK_ROOT=/foss/pdks
export CHIPLEAP_IHP_PDK="$PDK_ROOT/ihp-sg13g2"
export CHIPLEAP_LIBRELANE_PDK_ROOT="$PDK_ROOT" CHIPLEAP_LIBERTY=/tmp/typ.lib
gzip -dc "$PDK_ROOT/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_typ_1p20V_25C.lib.gz" > "$CHIPLEAP_LIBERTY"
# Run the proof independently so SBY can find the complete Yosys installation.
sby -f contract.sby
python3 -m chipleap verify . --steps lint,synth,pnr
