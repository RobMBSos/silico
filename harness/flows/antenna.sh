set -eu
cd /out
python3 /foss/pdks/ihp-sg13g2/libs.tech/klayout/tech/drc/run_drc.py \
    --path=/out/build/pnr/runs/chipleap/final/gds/mul16.gds \
    --topcell=mul16 --antenna_only --run_dir=/out/antenna
