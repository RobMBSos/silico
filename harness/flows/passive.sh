# Configure the examples already shipped in the PDK, entirely inside Docker.
set -eu
base=/foss/pdks/ihp-sg13g2/libs.tech/$1
mkdir /tmp/workflow
ln -s "$base/XML_stackup" /tmp/XML_stackup
cd /tmp/workflow
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MPLBACKEND=Agg
case "$1" in
openems)
    mesh=${2:-2.0}
    case "$mesh" in 2.0|1.5|1.0) ;; *) exit 2 ;; esac
    ln -s "$base/workflow/modules" .
    cp "$base/workflow/L_2n0_simplified.gds" .
    sed -e 's/from gds2openEMS import/from modules import/' \
        -e "s/^settings\['preview_only'\] = True/settings.update(preview_only=False, no_gui=True, numThreads=4, force_simulation=True)/" \
        -e 's|legacy/SG13G2.xml|latest/IHP/SG13G2_FDTD_300um.xml|' \
        -e 's/= 401/= 601/' -e 's/targetfreq = 10e9/targetfreq = 5.8e9/' \
        -e "s/refined_cellsize'\] = 1.0/refined_cellsize'] = $mesh/" \
        "$base/workflow/run_inductor_diffport.py" > spiral.py
    python3 -u spiral.py
    cp output/spiral_data/spiral.s1p /out/
    cp L_2n0_simplified.gds /out/spiral.gds
    ;;
palace)
    mesh=${2:-5}
    case "$mesh" in 5|3|2) ;; *) exit 2 ;; esac
    ln -s "$base/workflow/gds2palace" .
    cp "$base/workflow/L_2n0_twoport.gds" .
    sed -e "/^settings.*'fstart'\|^settings.*'fstop'\|^settings.*'fstep'/d" \
        -e 's/^settings\["fdump"\].*/settings["fpoint"]=[5.8e9]; settings["order"]=1/' \
        -e 's/^settings.*no_gui.*=.*/settings["no_gui"]=True/' \
        -e "s/^settings\['refined_cellsize'\] = 5/settings['refined_cellsize'] = $mesh/" \
        "$base/workflow/palace_L2n0.py" > probe.py
    python3 -u probe.py
    cd palace_model/probe_data
    palace config.json
    cp output/probe/port-S.csv /out/
    ;;
*) exit 2 ;;
esac
