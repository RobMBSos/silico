# run.sh width space inner_diameter turns stopGHz carrierGHz, inside the design image.
# One coil of the kit, solved with the recipe that the kit compares with a measured coil.
set -eu -o pipefail
w=$1 s=$2 d=$3 n=$4 stop=$5 carrier=$6
base=/foss/pdks/ihp-sg13g2/libs.tech/openems
study=$base/more_examples/measured_vs_simulated/more_accurate_models_L6n2
export MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1
mkdir -p /tmp/work && cd /tmp/work
python3 /recipes/shape.py "$w" "$s" "$d" "$n" L6n2_with_ports.gds /out/shapes.json
cp L6n2_with_ports.gds /out/coil.gds
metal=$(python3 -c 'import json; print(json.load(open("/out/shapes.json"))["metal"])')
cp $study/openEMS_SG13G2_200um_passicut.xml .
ln -sfn $base/workflow/modules modules
sed -e "s/from gds2openEMS import/from modules import/" \
    -e "s/for cellsize in .*:/for cellsize in [1]:/" \
    -e "s/for energylimit in .*:/for energylimit in [-60]:/" \
    -e "s/= 14e9/= ${stop}e9/" \
    -e "s/to_layername='TopMetal1'/to_layername='$metal'/" \
    -e "s/= 250 /= 150 /" $study/run_L6n2_mergecorrection_passicut_sweep.py > solve.py
# A kit whose script changed must stop here, not give another coil's numbers.
[ "$(grep -c "for cellsize in \[1\]:\|for energylimit in \[-60\]:\|= ${stop}e9\|from modules import" solve.py)" = 4 ]
grep -q "to_layername='$metal'" solve.py
# The container's own copy of the log: the one outside may still miss the last lines.
python3 -u solve.py 2>&1 | tee /tmp/solve.log
[ "$(grep -c "end-criteria of" /tmp/solve.log)" = 2 ]
find . -name "*.s2p" -exec cp {} /out/coil.s2p \;
python3 /recipes/fit.py /out/coil.s2p "$carrier" "$stop" /out/coil.json
