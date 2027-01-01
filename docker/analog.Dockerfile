FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b AS base
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    python3 xvfb fonts-dejavu-core tk8.6 libxpm4 libcairo2 libjpeg-turbo8 \
    libfftw3-double3 libgomp1 libreadline8t64 && rm -rf /var/lib/apt/lists/*

FROM base AS build
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    ca-certificates curl git build-essential autoconf automake libtool bison flex \
    libreadline-dev libfftw3-dev tk-dev libxpm-dev libcairo2-dev \
    libjpeg-dev zstd clang-18 llvm-18-dev pkg-config
COPY --from=rust:1.90-slim-bookworm@sha256:64232e656c058f4468e8d024e990acff04f0fd5a5c0a88a574dc37773d7325c9 /usr/local/rustup/toolchains/ /rust/
RUN ln -s /rust/*-linux-gnu /compiler
ENV PATH=/compiler/bin:/usr/lib/llvm-18/bin:$PATH
RUN curl -fsSL --retry 4 https://codeload.github.com/arpadbuermen/OpenVAF/tar.gz/aec936732691cd9e5e2cbe371547f6ab718b933f | tar xz && \
    cd OpenVAF-* && CARGO_PROFILE_RELEASE_DEBUG=0 cargo build --locked --release --features llvm18 --bin openvaf-r -j4 && \
    install target/release/openvaf-r /usr/local/bin/

RUN <<'EOF'
mkdir -p /foss/tools/bin /foss/licenses /foss/pdks
curl -fsSL --retry 4 https://codeload.github.com/ngspice/ngspice/tar.gz/a80f6e3e95d51534905b1f23410a951802666656 | tar xz
cd ngspice-*
./autogen.sh
./autogen.sh
./configure --prefix=/foss/tools/ngspice --disable-debug --enable-openmp --without-x \
    --with-readline=yes --enable-pss --enable-xspice --with-fftw3=yes --enable-osdi --enable-klu
make -j4
make install
cp COPYING /foss/licenses/ngspice
ln -s ../ngspice/bin/ngspice /foss/tools/bin/
EOF

RUN <<'EOF'
curl -fsSL --retry 4 https://codeload.github.com/StefanSchippers/xschem/tar.gz/f36d748b25c2892bd2ad7629c016984a08441e1f | tar xz
cd xschem-*
./configure --prefix=/foss/tools/xschem
make -j4
make install
cp LICENSE /foss/licenses/xschem
ln -s ../xschem/bin/xschem /foss/tools/bin/
EOF

WORKDIR /foss/pdks
ARG OPEN_PDKS=1689ac3f2dc763876eaf967227c7dfe831b031ae
RUN <<'EOF'
fetch_kit() {
    curl -fsSL --retry 4 "https://github.com/fossi-foundation/ciel-releases/releases/download/$1-$OPEN_PDKS/$2.tar.zst" -o /tmp/kit.zst
    echo "$3  /tmp/kit.zst" | sha256sum -c -
    shift 3
    tar --zstd -xf /tmp/kit.zst --wildcards "$@"
}
for kit in sky130A gf180mcuD; do
    if [[ $kit == sky130A ]]; then
        fetch_kit sky130 common 92e3deed352b9a1aa53d47bc8f3de75e40dec013809c109d36ed4e8d13f74036 \
            "$kit/libs.tech/ngspice/*" "$kit/libs.tech/xschem/*"
        fetch_kit sky130 sky130_fd_pr 79ac105aa2710acf358572aa3762b065bcdd9ed408dc64f3c32d9fb71cdd287e \
            "$kit/libs.ref/sky130_fd_pr/spice/*"
    else
        fetch_kit gf180mcu common 256586ecaea68886ce57942d83a86f82e6e1bc081badf6c9c9b70755f3456a41 \
            "$kit/libs.tech/ngspice/*" "$kit/libs.tech/xschem/*"
        touch "$kit/libs.tech/ngspice/.spiceinit"
        sed -i 's/^\([[:space:]]*\)mkdir -p \$netlist_dir[[:space:]]*$/\1file mkdir $netlist_dir/' "$kit/libs.tech/xschem/xschem-menu"
    fi
    echo "$OPEN_PDKS" > "$kit/COMMIT"
done
curl -fsSL --retry 4 "https://raw.githubusercontent.com/RTimothyEdwards/open_pdks/$OPEN_PDKS/LICENSE" -o /foss/licenses/open_pdks
EOF

ARG IHP=63b8b4c493f8822b3fd3c1797a21e2768e7a1ad5
RUN <<'EOF'
curl -fsSL --retry 4 "https://codeload.github.com/iic-jku/IHP-Open-PDK/tar.gz/$IHP" | \
    tar xz --strip-components=1 --wildcards "IHP-Open-PDK-$IHP/LICENSE" "IHP-Open-PDK-$IHP/versions.txt" \
    '*/ihp-sg13g2/libs.tech/ngspice/*' '*/ihp-sg13g2/libs.tech/xschem/*' \
    '*/ihp-sg13g2/libs.tech/verilog-a/*'
mv LICENSE /foss/licenses/IHP
echo "$IHP" > ihp-sg13g2/COMMIT
cd ihp-sg13g2/libs.tech/verilog-a
bash -e openvaf-compile-va.sh --compile-model-generic
cp r3_cmc/{LICENSE,NOTICE}.txt /foss/licenses/
cd ..
rm -rf verilog-a
for model in psp103 psp103_nqs r3_cmc mosvar cap_cmomi cap_cmomf; do
    test -s "ngspice/osdi/$model.osdi"
done
EOF

RUN <<'EOF'
curl -fsSL --retry 4 https://raw.githubusercontent.com/fossi-foundation/skywater-pdk-libs-sky130_fd_pr/403964dc7f9cca5ec1a8cc7b4f2a6f532b781676/LICENSE -o /foss/licenses/sky130_fd_pr
curl -fsSL --retry 4 https://raw.githubusercontent.com/fossi-foundation/globalfoundries-pdk-libs-gf180mcu_fd_pr/4d0b4cef59c7686fac5fd3f4c6fb41d251d1f90c/LICENSE -o /foss/licenses/gf180mcu_fd_pr
find */libs.tech/xschem -type f ! -name '*.sym' ! -name '*.tcl' ! -name 'xschem*' ! -iname 'license*' ! -iname 'notice*' -delete
rm -f ihp-sg13g2/libs.tech/ngspice/install.py
strip /foss/tools/{ngspice/bin/ngspice,xschem/bin/xschem}
EOF

# Match the Spectre fields added by the reference image's VACASK converter.
# Only the symbol and configuration edits are needed here.
RUN <<'EOF'
cd ihp-sg13g2/libs.tech/xschem
sed -i '/^format=/ {
    h
    s/^format=/spectre_format=/
    s/@pinlist\( @body\)\?/( & )/
    s/\([A-Za-z_][A-Za-z0-9_]*\)=/\L\1=/g
    H
    x
}' sg13g2_pr/*.sym
curl -fsSL --retry 4 https://codeberg.org/arpadbuermen/VACASK/raw/commit/2a432c7ce8f1ace6a709c6090dcd3efa7e9a9491/python/src/vacask/sg13g2tovc.py \
    | sed -n '/^# VACASK support$/,/^""")$/ { /^""")$/!p; }' > /tmp/rc
grep -q XSCHEM_NETLIST_TYPE /tmp/rc
echo >> xschemrc
cat /tmp/rc >> xschemrc
rm -rf /foss/tools/xschem/share/doc

# Register these two models before reading the workbench .spiceinit.
# Their order affects rounding in RF simulations.
for model in psp103_nqs r3_cmc; do
    file=/foss/tools/ngspice/lib/ngspice/$model.osdi
    ln -s "/foss/pdks/ihp-sg13g2/libs.tech/ngspice/osdi/$model.osdi" "$file"
    echo "osdi $file" >> /foss/tools/ngspice/share/ngspice/scripts/spinit
done
EOF

FROM base
COPY --from=build /foss/ /foss/
ENV PDK_ROOT=/foss/pdks PDK=ihp-sg13g2 PDKPATH=/foss/pdks/ihp-sg13g2 \
    PATH=/foss/tools/bin:$PATH HOME=/tmp USER=designer
RUN echo 'export PATH=/foss/tools/bin:$PATH' > /etc/profile.d/analog.sh
USER 1000:1000
RUN bash -lc 'ngspice -v && xschem -v && python3 -V && command -v Xvfb'
